"""Config flow for the Flipp integration."""
from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import homeassistant.helpers.config_validation as cv

from .api import FlippApiClient, FlippApiError, FlippConnectionError
from .const import (
    CONF_EXCLUDED_MERCHANTS,
    CONF_INCLUDED_MERCHANTS,
    CONF_POSTAL_CODE,
    CONF_SCAN_INTERVAL,
    CONF_WATCHED_ITEMS,
    DEFAULT_EXCLUDED_MERCHANTS,
    DEFAULT_INCLUDED_MERCHANTS,
    DEFAULT_POSTAL_CODE,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_WATCHED_ITEMS,
    DOMAIN,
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


class FlippConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Flipp."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial setup step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            raw_postal = user_input[CONF_POSTAL_CODE]
            postal_code = raw_postal.replace(" ", "").upper()
            watched_items = _parse_string_list(user_input[CONF_WATCHED_ITEMS])
            excluded_merchants = _parse_string_list(
                user_input.get(CONF_EXCLUDED_MERCHANTS, DEFAULT_EXCLUDED_MERCHANTS)
            )
            included_merchants = _parse_string_list(
                user_input.get(CONF_INCLUDED_MERCHANTS, DEFAULT_INCLUDED_MERCHANTS)
            )
            scan_interval = user_input.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)

            if not postal_code:
                errors[CONF_POSTAL_CODE] = "invalid_postal_code"
            elif not watched_items:
                errors[CONF_WATCHED_ITEMS] = "empty_watched_items"
            else:
                await self.async_set_unique_id(postal_code)
                self._abort_if_unique_id_configured()

                # Validate connectivity with Flipp API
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
                    return self.async_create_entry(
                        title=f"Flipp ({postal_code})",
                        data={
                            CONF_POSTAL_CODE: postal_code,
                            CONF_WATCHED_ITEMS: watched_items,
                            CONF_EXCLUDED_MERCHANTS: excluded_merchants,
                            CONF_INCLUDED_MERCHANTS: included_merchants,
                            CONF_SCAN_INTERVAL: scan_interval,
                        },
                    )

        schema = vol.Schema(
            {
                vol.Required(CONF_POSTAL_CODE, default=DEFAULT_POSTAL_CODE): cv.string,
                vol.Required(CONF_WATCHED_ITEMS, default=DEFAULT_WATCHED_ITEMS): cv.string,
                vol.Optional(
                    CONF_EXCLUDED_MERCHANTS, default=DEFAULT_EXCLUDED_MERCHANTS
                ): cv.string,
                vol.Optional(
                    CONF_INCLUDED_MERCHANTS, default=DEFAULT_INCLUDED_MERCHANTS
                ): cv.string,
                vol.Optional(
                    CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=48)),
            }
        )

        return self.async_show_form(
            step_id="user",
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

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        errors: dict[str, str] = {}

        entry = self.config_entry
        session = async_get_clientsession(self.hass)
        postal_code = entry.data.get(CONF_POSTAL_CODE, DEFAULT_POSTAL_CODE)
        client = FlippApiClient(session, postal_code)

        try:
            available_merchants = await client.async_get_available_merchants()
        except Exception as err:
            _LOGGER.warning("Could not fetch available merchants for options flow: %s", err)
            available_merchants = []

        # Read defaults from options or fallback to data
        curr_items = entry.options.get(
            CONF_WATCHED_ITEMS, entry.data.get(CONF_WATCHED_ITEMS, [])
        )
        curr_items_str = ", ".join(curr_items) if isinstance(curr_items, list) else str(curr_items)

        raw_excluded = entry.options.get(
            CONF_EXCLUDED_MERCHANTS, entry.data.get(CONF_EXCLUDED_MERCHANTS, [])
        )
        curr_excluded = _parse_string_list(raw_excluded)

        raw_included = entry.options.get(
            CONF_INCLUDED_MERCHANTS, entry.data.get(CONF_INCLUDED_MERCHANTS, [])
        )
        curr_included = _parse_string_list(raw_included)

        curr_interval = entry.options.get(
            CONF_SCAN_INTERVAL, entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        )

        # Build merchant options list, normalizing case against known merchants
        merchant_map = {m.lower(): m for m in available_merchants}
        normalized_excluded = [merchant_map.get(m.lower(), m) for m in curr_excluded]
        normalized_included = [merchant_map.get(m.lower(), m) for m in curr_included]

        options_set = set(available_merchants)
        options_set.update(normalized_excluded)
        options_set.update(normalized_included)
        merchant_options = sorted(list(options_set), key=lambda s: s.lower())

        if user_input is not None:
            watched_items = _parse_string_list(user_input[CONF_WATCHED_ITEMS])
            excluded_merchants = _parse_string_list(user_input.get(CONF_EXCLUDED_MERCHANTS, []))
            included_merchants = _parse_string_list(user_input.get(CONF_INCLUDED_MERCHANTS, []))
            scan_interval = user_input.get(CONF_SCAN_INTERVAL, curr_interval)

            if not watched_items:
                errors[CONF_WATCHED_ITEMS] = "empty_watched_items"
            else:
                return self.async_create_entry(
                    title="",
                    data={
                        CONF_WATCHED_ITEMS: watched_items,
                        CONF_EXCLUDED_MERCHANTS: excluded_merchants,
                        CONF_INCLUDED_MERCHANTS: included_merchants,
                        CONF_SCAN_INTERVAL: scan_interval,
                    },
                )

        merchant_selector = selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=merchant_options,
                multiple=True,
                custom_value=True,
                mode=selector.SelectSelectorMode.DROPDOWN,
            )
        )

        schema = vol.Schema(
            {
                vol.Required(CONF_WATCHED_ITEMS, default=curr_items_str): cv.string,
                vol.Optional(
                    CONF_EXCLUDED_MERCHANTS, default=normalized_excluded
                ): merchant_selector,
                vol.Optional(
                    CONF_INCLUDED_MERCHANTS, default=normalized_included
                ): merchant_selector,
                vol.Optional(
                    CONF_SCAN_INTERVAL, default=curr_interval
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=48)),
            }
        )

        return self.async_show_form(
            step_id="init",
            data_schema=schema,
            errors=errors,
        )
