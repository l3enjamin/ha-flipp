"""Config flow for the Flipp integration."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.components.file_upload import process_uploaded_file
from homeassistant.config_entries import ConfigEntry, ConfigFlowResult, OptionsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import homeassistant.helpers.config_validation as cv

from .api import FlippApiClient, FlippApiError, FlippConnectionError
from .const import (
    CONF_CLEANUP_UNUSED_LOGOS,
    CONF_CONFIG_MODE,
    CONF_EXCLUDED_MERCHANTS,
    CONF_INCLUDED_MERCHANTS,
    CONF_POSTAL_CODE,
    CONF_PREFERRED_STORES,
    CONF_SCAN_INTERVAL,
    CONF_SELECTED_STORES,
    CONF_WATCHED_ITEMS,
    DEFAULT_CLEANUP_UNUSED_LOGOS,
    DEFAULT_CONFIG_MODE,
    DEFAULT_EXCLUDED_MERCHANTS,
    DEFAULT_INCLUDED_MERCHANTS,
    DEFAULT_POSTAL_CODE,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_WATCHED_ITEMS,
    DOMAIN,
    MODE_KEYWORD,
    MODE_STORE,
    NEARBY_STORES_LIMIT,
    normalize_merchant_key,
)
from .image_proxy import async_notify_logo_updated
from .logo_manager import (
    LogoValidationError,
    async_cleanup_unused_store_logos,
    async_save_store_logo,
)

_LOGGER = logging.getLogger(__name__)


def _parse_string_list(raw_input: str | list[str] | None) -> list[str]:
    """Parse comma-separated string or list into cleaned string tokens."""
    if not raw_input:
        return []
    if isinstance(raw_input, list):
        items = raw_input
    else:
        items = raw_input.split(",")
    return [item.strip() for item in items if item.strip()]


def _build_mode_selector() -> selector.SelectSelector:
    """Build config mode dropdown selector."""
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=[
                selector.SelectOptionDict(
                    value=MODE_KEYWORD,
                    label="Keyword Watchlist Mode",
                ),
                selector.SelectOptionDict(
                    value=MODE_STORE,
                    label="Store Mode (always show selected stores)",
                ),
            ],
            mode=selector.SelectSelectorMode.DROPDOWN,
        )
    )


def _build_merchant_selector(options: list[str], multiple: bool = True) -> selector.SelectSelector:
    """Build merchant dropdown selector with custom values enabled."""
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=options,
            multiple=multiple,
            custom_value=True,
            mode=selector.SelectSelectorMode.DROPDOWN,
        )
    )


async def _fetch_available_merchants(hass: HomeAssistant, postal_code: str) -> list[str]:
    """Best-effort fetch of available nearby merchants for a postal code."""
    session = async_get_clientsession(hass)
    client = FlippApiClient(session, postal_code)
    try:
        return await client.async_get_available_merchants()
    except Exception as err:
        _LOGGER.warning("Could not fetch available merchants for %s: %s", postal_code, err)
        return []


def _read_uploaded_file_sync(file_path: Path) -> tuple[bytes, str]:
    """Read uploaded file bytes and filename synchronously in executor."""
    return file_path.read_bytes(), file_path.name


class FlippConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Flipp."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the config flow."""
        self._pending_data: dict[str, Any] = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial setup step (postal code & mode)."""
        errors: dict[str, str] = {}

        if user_input is not None:
            raw_postal = user_input[CONF_POSTAL_CODE]
            postal_code = raw_postal.replace(" ", "").upper()
            config_mode = user_input.get(CONF_CONFIG_MODE, DEFAULT_CONFIG_MODE)
            scan_interval = user_input.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            cleanup_unused_logos = bool(
                user_input.get(CONF_CLEANUP_UNUSED_LOGOS, DEFAULT_CLEANUP_UNUSED_LOGOS)
            )

            if not postal_code:
                errors[CONF_POSTAL_CODE] = "invalid_postal_code"
            else:
                await self.async_set_unique_id(postal_code)
                self._abort_if_unique_id_configured()

                session = async_get_clientsession(self.hass)
                client = FlippApiClient(session, postal_code)

                try:
                    await client.async_search_item("milk")
                except FlippConnectionError:
                    errors["base"] = "cannot_connect"
                except FlippApiError:
                    errors["base"] = "invalid_response"
                except Exception:  # pylint: disable=broad-except
                    _LOGGER.exception("Unexpected exception during Flipp validation")
                    errors["base"] = "unknown"
                else:
                    self._pending_data = {
                        CONF_POSTAL_CODE: postal_code,
                        CONF_CONFIG_MODE: config_mode,
                        CONF_SCAN_INTERVAL: scan_interval,
                        CONF_CLEANUP_UNUSED_LOGOS: cleanup_unused_logos,
                    }
                    if config_mode == MODE_STORE:
                        return await self.async_step_store()
                    return await self.async_step_keyword()

        schema = vol.Schema(
            {
                vol.Required(CONF_POSTAL_CODE, default=DEFAULT_POSTAL_CODE): cv.string,
                vol.Required(
                    CONF_CONFIG_MODE, default=DEFAULT_CONFIG_MODE
                ): _build_mode_selector(),
                vol.Optional(
                    CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=48)),
                vol.Optional(
                    CONF_CLEANUP_UNUSED_LOGOS, default=DEFAULT_CLEANUP_UNUSED_LOGOS
                ): selector.BooleanSelector(),
            }
        )

        return self.async_show_form(
            step_id="user",
            data_schema=schema,
            errors=errors,
        )

    async def async_step_keyword(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure keyword watchlist mode."""
        errors: dict[str, str] = {}
        postal_code = self._pending_data[CONF_POSTAL_CODE]
        available_merchants = await _fetch_available_merchants(self.hass, postal_code)

        if user_input is not None:
            watched_items = _parse_string_list(user_input.get(CONF_WATCHED_ITEMS))
            excluded_merchants = _parse_string_list(
                user_input.get(CONF_EXCLUDED_MERCHANTS, [])
            )
            included_merchants = _parse_string_list(
                user_input.get(CONF_INCLUDED_MERCHANTS, [])
            )

            if not watched_items:
                errors[CONF_WATCHED_ITEMS] = "empty_watched_items"
            else:
                return self.async_create_entry(
                    title=f"Flipp ({postal_code})",
                    data={
                        **self._pending_data,
                        CONF_WATCHED_ITEMS: watched_items,
                        CONF_SELECTED_STORES: [],
                        CONF_EXCLUDED_MERCHANTS: excluded_merchants,
                        CONF_INCLUDED_MERCHANTS: included_merchants,
                    },
                )

        default_excluded = [
            m for m in _parse_string_list(DEFAULT_EXCLUDED_MERCHANTS)
        ]
        options_set = set(available_merchants) | set(default_excluded)
        merchant_options = sorted(options_set, key=lambda s: s.lower())
        merchant_selector = _build_merchant_selector(merchant_options, multiple=True)

        schema = vol.Schema(
            {
                vol.Required(CONF_WATCHED_ITEMS, default=DEFAULT_WATCHED_ITEMS): cv.string,
                vol.Optional(
                    CONF_EXCLUDED_MERCHANTS, default=default_excluded
                ): merchant_selector,
                vol.Optional(CONF_INCLUDED_MERCHANTS, default=[]): merchant_selector,
            }
        )

        return self.async_show_form(
            step_id="keyword",
            data_schema=schema,
            errors=errors,
        )

    async def async_step_store(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure store mode (selected stores always exposed with structured deals)."""
        errors: dict[str, str] = {}
        postal_code = self._pending_data[CONF_POSTAL_CODE]
        available_merchants = await _fetch_available_merchants(self.hass, postal_code)

        if user_input is not None:
            selected_stores = _parse_string_list(user_input.get(CONF_SELECTED_STORES))
            watched_items = _parse_string_list(user_input.get(CONF_WATCHED_ITEMS))

            if not selected_stores:
                errors[CONF_SELECTED_STORES] = "empty_selected_stores"
            else:
                return self.async_create_entry(
                    title=f"Flipp Stores ({postal_code})",
                    data={
                        **self._pending_data,
                        CONF_SELECTED_STORES: selected_stores,
                        CONF_WATCHED_ITEMS: watched_items,
                        CONF_EXCLUDED_MERCHANTS: [],
                        CONF_INCLUDED_MERCHANTS: [],
                    },
                )

        merchant_options = sorted(set(available_merchants), key=lambda s: s.lower())
        schema = vol.Schema(
            {
                vol.Required(CONF_SELECTED_STORES, default=[]): _build_merchant_selector(
                    merchant_options, multiple=True
                ),
                vol.Optional(CONF_WATCHED_ITEMS, default=""): cv.string,
            }
        )

        return self.async_show_form(
            step_id="store",
            data_schema=schema,
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Get the options flow for this handler."""
        return FlippOptionsFlowHandler()


class FlippOptionsFlowHandler(OptionsFlow):
    """Handle options flow for Flipp."""

    def _get_opt(self, key: str, default: Any) -> Any:
        return self.config_entry.options.get(key, self.config_entry.data.get(key, default))

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show options menu for settings, store locations, logo upload, and cleanup."""
        return self.async_show_menu(
            step_id="init",
            menu_options=["settings", "store_locations", "upload_logo", "cleanup_logos"],
        )

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage mode, watched items, selected stores, filters, and scan interval."""
        errors: dict[str, str] = {}

        entry = self.config_entry
        postal_code = entry.data.get(CONF_POSTAL_CODE, DEFAULT_POSTAL_CODE)
        available_merchants = await _fetch_available_merchants(self.hass, postal_code)

        curr_mode = self._get_opt(CONF_CONFIG_MODE, DEFAULT_CONFIG_MODE)
        curr_items = _parse_string_list(self._get_opt(CONF_WATCHED_ITEMS, []))
        curr_items_str = ", ".join(curr_items)
        curr_selected = _parse_string_list(self._get_opt(CONF_SELECTED_STORES, []))
        curr_excluded = _parse_string_list(self._get_opt(CONF_EXCLUDED_MERCHANTS, []))
        curr_included = _parse_string_list(self._get_opt(CONF_INCLUDED_MERCHANTS, []))
        curr_interval = self._get_opt(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        curr_cleanup = bool(
            self._get_opt(CONF_CLEANUP_UNUSED_LOGOS, DEFAULT_CLEANUP_UNUSED_LOGOS)
        )

        merchant_map = {m.lower(): m for m in available_merchants}
        normalized_selected = [merchant_map.get(m.lower(), m) for m in curr_selected]
        normalized_excluded = [merchant_map.get(m.lower(), m) for m in curr_excluded]
        normalized_included = [merchant_map.get(m.lower(), m) for m in curr_included]

        options_set = (
            set(available_merchants)
            | set(normalized_selected)
            | set(normalized_excluded)
            | set(normalized_included)
        )
        merchant_options = sorted(options_set, key=lambda s: s.lower())

        if user_input is not None:
            config_mode = user_input.get(CONF_CONFIG_MODE, curr_mode)
            watched_items = _parse_string_list(user_input.get(CONF_WATCHED_ITEMS))
            selected_stores = _parse_string_list(user_input.get(CONF_SELECTED_STORES, []))
            excluded_merchants = _parse_string_list(user_input.get(CONF_EXCLUDED_MERCHANTS, []))
            included_merchants = _parse_string_list(user_input.get(CONF_INCLUDED_MERCHANTS, []))
            scan_interval = user_input.get(CONF_SCAN_INTERVAL, curr_interval)
            cleanup_unused_logos = bool(
                user_input.get(CONF_CLEANUP_UNUSED_LOGOS, curr_cleanup)
            )

            if config_mode == MODE_STORE and not selected_stores:
                errors[CONF_SELECTED_STORES] = "empty_selected_stores"
            elif config_mode == MODE_KEYWORD and not watched_items:
                errors[CONF_WATCHED_ITEMS] = "empty_watched_items"
            else:
                return self.async_create_entry(
                    title="",
                    data={
                        CONF_CONFIG_MODE: config_mode,
                        CONF_WATCHED_ITEMS: watched_items,
                        CONF_SELECTED_STORES: selected_stores,
                        CONF_PREFERRED_STORES: dict(
                            self._get_opt(CONF_PREFERRED_STORES, {}) or {}
                        ),
                        CONF_EXCLUDED_MERCHANTS: excluded_merchants,
                        CONF_INCLUDED_MERCHANTS: included_merchants,
                        CONF_SCAN_INTERVAL: scan_interval,
                        CONF_CLEANUP_UNUSED_LOGOS: cleanup_unused_logos,
                    },
                )

        merchant_selector = _build_merchant_selector(merchant_options, multiple=True)

        schema = vol.Schema(
            {
                vol.Required(CONF_CONFIG_MODE, default=curr_mode): _build_mode_selector(),
                vol.Optional(
                    CONF_SELECTED_STORES, default=normalized_selected
                ): merchant_selector,
                vol.Optional(CONF_WATCHED_ITEMS, default=curr_items_str): cv.string,
                vol.Optional(
                    CONF_EXCLUDED_MERCHANTS, default=normalized_excluded
                ): merchant_selector,
                vol.Optional(
                    CONF_INCLUDED_MERCHANTS, default=normalized_included
                ): merchant_selector,
                vol.Optional(
                    CONF_SCAN_INTERVAL, default=curr_interval
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=48)),
                vol.Optional(
                    CONF_CLEANUP_UNUSED_LOGOS, default=curr_cleanup
                ): selector.BooleanSelector(),
            }
        )

        return self.async_show_form(
            step_id="settings",
            data_schema=schema,
            errors=errors,
        )

    async def async_step_store_locations(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Select a store to pick its preferred branch from the closest 5 locations."""
        errors: dict[str, str] = {}
        entry = self.config_entry
        postal_code = entry.data.get(CONF_POSTAL_CODE, DEFAULT_POSTAL_CODE)
        available_merchants = await _fetch_available_merchants(self.hass, postal_code)
        selected_stores = _parse_string_list(self._get_opt(CONF_SELECTED_STORES, []))
        included_merchants = _parse_string_list(self._get_opt(CONF_INCLUDED_MERCHANTS, []))

        merchant_options = sorted(
            set(selected_stores) | set(included_merchants) | set(available_merchants),
            key=lambda s: s.lower(),
        )

        if user_input is not None:
            store_name = (user_input.get("store_name") or "").strip()
            if not store_name:
                errors["store_name"] = "invalid_store_name"
            else:
                self._location_store_name = store_name
                return await self.async_step_pick_store_location()

        schema = vol.Schema(
            {
                vol.Required("store_name"): _build_merchant_selector(
                    merchant_options, multiple=False
                ),
            }
        )
        return self.async_show_form(
            step_id="store_locations",
            data_schema=schema,
            errors=errors,
        )

    async def async_step_pick_store_location(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick preferred branch among the closest 5 locations for the selected store."""
        entry = self.config_entry
        postal_code = entry.data.get(CONF_POSTAL_CODE, DEFAULT_POSTAL_CODE)
        store_name = getattr(self, "_location_store_name", "")
        store_key = normalize_merchant_key(store_name)
        preferred_stores = dict(self._get_opt(CONF_PREFERRED_STORES, {}) or {})

        session = async_get_clientsession(self.hass)
        client = FlippApiClient(session, postal_code)

        # Find an active flyer ID matching this merchant
        flyer_id: int | None = None
        for flyer in await client.async_get_flyers_data():
            m = (flyer.get("merchant") or "").strip()
            if normalize_merchant_key(m) == store_key and flyer.get("id"):
                flyer_id = int(flyer["id"])
                break

        nearby = (
            await client.async_get_nearby_stores_for_flyer(
                flyer_id, limit=NEARBY_STORES_LIMIT
            )
            if flyer_id
            else []
        )

        if user_input is not None:
            choice = str(user_input.get("store_id") or "auto")
            if choice == "auto":
                preferred_stores.pop(store_key, None)
            else:
                preferred_stores[store_key] = int(choice)

            new_options = dict(entry.options)
            new_options[CONF_PREFERRED_STORES] = preferred_stores
            return self.async_create_entry(title="", data=new_options)

        if not nearby:
            return self.async_abort(
                reason="no_nearby_stores",
                description_placeholders={"store": store_name},
            )

        location_options: list[selector.SelectOptionDict] = [
            selector.SelectOptionDict(
                value="auto",
                label="Auto (closest straight-line store)",
            )
        ]
        for store in nearby:
            parts = [p for p in (store.address, store.city, store.postal_code) if p]
            label = f"{store.name} — {', '.join(parts)}" if parts else store.name
            location_options.append(
                selector.SelectOptionDict(value=str(store.id), label=label)
            )

        curr_preferred = str(preferred_stores[store_key]) if store_key in preferred_stores else "auto"
        valid_values = {opt["value"] for opt in location_options}
        if curr_preferred not in valid_values:
            curr_preferred = "auto"

        schema = vol.Schema(
            {
                vol.Required("store_id", default=curr_preferred): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=location_options,
                        mode=selector.SelectSelectorMode.LIST,
                    )
                ),
            }
        )
        return self.async_show_form(
            step_id="pick_store_location",
            data_schema=schema,
            description_placeholders={"store": store_name},
        )

    async def async_step_upload_logo(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Upload a custom PNG or SVG logo for a store."""
        errors: dict[str, str] = {}
        entry = self.config_entry
        postal_code = entry.data.get(CONF_POSTAL_CODE, DEFAULT_POSTAL_CODE)
        available_merchants = await _fetch_available_merchants(self.hass, postal_code)
        selected_stores = _parse_string_list(self._get_opt(CONF_SELECTED_STORES, []))
        included_merchants = _parse_string_list(self._get_opt(CONF_INCLUDED_MERCHANTS, []))

        merchant_options = sorted(
            set(available_merchants) | set(selected_stores) | set(included_merchants),
            key=lambda s: s.lower(),
        )

        if user_input is not None:
            store_name = (user_input.get("store_name") or "").strip()
            file_id = user_input.get("logo_file")

            if not store_name:
                errors["store_name"] = "invalid_store_name"
            elif not file_id:
                errors["logo_file"] = "missing_logo_file"
            else:
                try:
                    with process_uploaded_file(self.hass, file_id) as file_path:
                        data, filename = await self.hass.async_add_executor_job(
                            _read_uploaded_file_sync, file_path
                        )
                    _saved_path, normalized_key = await async_save_store_logo(
                        self.hass, store_name, data, filename=filename
                    )
                except LogoValidationError as err:
                    _LOGGER.warning("Rejected store logo upload for %s: %s", store_name, err)
                    errors["logo_file"] = "invalid_logo"
                except Exception as err:
                    _LOGGER.exception("Failed uploading store logo for %s: %s", store_name, err)
                    errors["base"] = "upload_failed"
                else:
                    await async_notify_logo_updated(self.hass, normalized_key)
                    return self.async_abort(reason="logo_uploaded")

        schema = vol.Schema(
            {
                vol.Required("store_name"): _build_merchant_selector(
                    merchant_options, multiple=False
                ),
                vol.Required("logo_file"): selector.FileSelector(
                    selector.FileSelectorConfig(
                        accept=".png,.svg,image/png,image/svg+xml"
                    )
                ),
            }
        )

        return self.async_show_form(
            step_id="upload_logo",
            data_schema=schema,
            errors=errors,
        )

    async def async_step_cleanup_logos(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manually prune unused store logos right away."""
        domain_data = self.hass.data.get(DOMAIN, {})
        active_keys: set[str] = set()
        valid_urls: set[str] = set()
        for value in domain_data.values():
            if hasattr(value, "get_active_logo_keys"):
                active_keys.update(value.get_active_logo_keys())
                valid_urls.update(getattr(value, "_deal_images", {}).values())
                valid_urls.update(getattr(value, "_store_logos", {}).values())

        removed = await async_cleanup_unused_store_logos(self.hass, active_keys)
        await async_notify_logo_updated(self.hass)
        proxy_view = domain_data.get("image_proxy_view")
        if proxy_view is not None and hasattr(proxy_view, "prune_cache"):
            proxy_view.prune_cache(valid_urls)

        _LOGGER.info("Manual Flipp logo cleanup removed %d file(s)", len(removed))
        return self.async_abort(
            reason="logos_cleaned",
            description_placeholders={"count": str(len(removed))},
        )
