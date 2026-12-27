"""DataUpdateCoordinator for the Flipp integration."""
from __future__ import annotations

from datetime import timedelta
import logging
import re
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
import homeassistant.util.dt as dt_util

from .api import FlippApiClient, FlippApiError, FlippDeal
from .const import (
    DEFAULT_CLEANUP_UNUSED_LOGOS,
    DEFAULT_CONFIG_MODE,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MODE_STORE,
    normalize_merchant_key,
)
from .logo_manager import (
    async_cleanup_unused_store_logos,
    async_resolve_local_store_logos,
)

_LOGGER = logging.getLogger(__name__)


def _match_selected_store(merchant_name: str, selected_map: dict[str, str]) -> str | None:
    """Return canonical selected store key using exact key match then whole-word match."""
    if not merchant_name:
        return None
    key = normalize_merchant_key(merchant_name)
    if key in selected_map:
        return key
    m_lower = merchant_name.lower().strip()
    for sel_key, sel_name in selected_map.items():
        sel_lower = sel_name.lower().strip()
        if not sel_lower:
            continue
        if re.search(rf"\b{re.escape(sel_lower)}\b", m_lower):
            return sel_key
    return None


class FlippDataUpdateCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Class to manage fetching Flipp flyer deals data."""

    def __init__(
        self,
        hass: HomeAssistant,
        api: FlippApiClient,
        watched_items: list[str],
        excluded_merchants: list[str] | None = None,
        included_merchants: list[str] | None = None,
        scan_interval_hours: int = DEFAULT_SCAN_INTERVAL,
        config_mode: str = DEFAULT_CONFIG_MODE,
        selected_stores: list[str] | None = None,
        preferred_stores: dict[str, int] | None = None,
        cleanup_unused_logos: bool = DEFAULT_CLEANUP_UNUSED_LOGOS,
    ) -> None:
        """Initialize the coordinator."""
        self.api = api
        self.config_mode = config_mode if config_mode == MODE_STORE else DEFAULT_CONFIG_MODE
        self.watched_items = [
            item.strip().lower() for item in watched_items if item.strip()
        ]
        self.selected_stores = [
            s.strip() for s in (selected_stores or []) if s.strip()
        ]
        self.preferred_stores: dict[str, int] = {
            normalize_merchant_key(k): int(v)
            for k, v in (preferred_stores or {}).items()
            if k and v
        }
        self.excluded_merchants = [
            m.strip().lower() for m in (excluded_merchants or []) if m.strip()
        ]
        self.included_merchants = [
            m.strip().lower() for m in (included_merchants or []) if m.strip()
        ]
        self.cleanup_unused_logos = bool(cleanup_unused_logos)
        self.postal_code = api.postal_code
        self._deal_images: dict[str, str] = {}
        self._store_logos: dict[str, str] = {}
        self._local_logos: dict[str, str] = {}
        self._active_logo_keys: set[str] = set()

        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{self.postal_code}",
            update_interval=timedelta(hours=scan_interval_hours),
        )

    def _is_merchant_allowed(self, merchant_name: str) -> bool:
        """Check if a merchant is allowed based on excluded/included lists."""
        m_lower = (merchant_name or "").lower().strip()

        for excluded in self.excluded_merchants:
            if excluded and excluded in m_lower:
                return False

        if self.included_merchants:
            return any(inc in m_lower for inc in self.included_merchants if inc)

        return True

    def get_active_logo_keys(self) -> set[str]:
        """Return normalized merchant keys whose logos are actively used by this entry."""
        if self.config_mode == MODE_STORE:
            return {normalize_merchant_key(s) for s in self.selected_stores if s}
        keys = set(self._active_logo_keys)
        for inc in self.included_merchants:
            if inc:
                keys.add(normalize_merchant_key(inc))
        return keys

    async def async_refresh_local_logos(self) -> None:
        """Scan www/stores once in an executor and cache resolved local logo URLs."""
        self._local_logos = await async_resolve_local_store_logos(self.hass)

    async def _run_routine_logo_cleanup(self) -> None:
        """Prune unused non-custom store logos once all enabled entries are loaded."""
        if not self.cleanup_unused_logos:
            await self.async_refresh_local_logos()
            return

        domain_data = self.hass.data.get(DOMAIN, {})
        # Avoid deleting logos belonging to sibling entries that have not loaded yet
        enabled_entries = [
            e
            for e in self.hass.config_entries.async_entries(DOMAIN)
            if not e.disabled_by
        ]
        if any(e.entry_id not in domain_data for e in enabled_entries):
            _LOGGER.debug(
                "Skipping routine Flipp logo cleanup until all %d entries are loaded",
                len(enabled_entries),
            )
            await self.async_refresh_local_logos()
            return

        all_active_keys: set[str] = set(self.get_active_logo_keys())
        valid_urls: set[str] = set(self._deal_images.values()) | set(self._store_logos.values())

        for value in domain_data.values():
            if isinstance(value, FlippDataUpdateCoordinator) and value is not self:
                all_active_keys.update(value.get_active_logo_keys())
                valid_urls.update(value._deal_images.values())
                valid_urls.update(value._store_logos.values())

        await async_cleanup_unused_store_logos(self.hass, all_active_keys, protect_custom=True)
        await self.async_refresh_local_logos()

        proxy_view = domain_data.get("image_proxy_view")
        if proxy_view is not None and hasattr(proxy_view, "prune_cache"):
            proxy_view.prune_cache(valid_urls)

    async def _async_update_store_mode(self) -> dict[str, Any]:
        """Fetch structured deals for every selected store (always present even if empty)."""
        selected_map = {
            normalize_merchant_key(name): name for name in self.selected_stores if name
        }
        deals_by_store: dict[str, list[dict[str, Any]]] = {
            key: [] for key in selected_map
        }
        store_deals_by_keyword: dict[str, dict[str, list[dict[str, Any]]]] = {
            key: {kw: [] for kw in self.watched_items} for key in selected_map
        }
        store_info: dict[str, dict[str, Any]] = {
            key: {
                "name": name,
                "key": key,
                "available_nearby": False,
                "flyer_ids": [],
            }
            for key, name in selected_map.items()
        }

        flyers = await self.api.async_get_flyers_data()
        store_logos: dict[str, str] = {}
        for flyer in flyers:
            merchant = (flyer.get("merchant") or "").strip()
            if not merchant:
                continue
            matched_key = _match_selected_store(merchant, selected_map)
            if not matched_key:
                continue
            info = store_info[matched_key]
            info["available_nearby"] = True
            flyer_id = flyer.get("id")
            if flyer_id and flyer_id not in info["flyer_ids"]:
                info["flyer_ids"].append(flyer_id)
            logo_url = flyer.get("merchant_logo")
            if logo_url and matched_key not in store_logos:
                if logo_url.startswith("http://"):
                    logo_url = "https://" + logo_url[len("http://"):]
                store_logos[matched_key] = logo_url

        # Resolve preferred (if set) or nearest store coordinates for each selected store
        for key, info in store_info.items():
            preferred_id = self.preferred_stores.get(key)
            if preferred_id:
                store = await self.api.async_get_store_for_flyer(
                    info["flyer_ids"][0] if info["flyer_ids"] else 0,
                    preferred_store_id=preferred_id,
                )
                if store and store.lat is not None and store.lon is not None:
                    info["store"] = store.to_dict()
                    continue
            for flyer_id in info["flyer_ids"]:
                store = await self.api.async_get_store_for_flyer(flyer_id)
                if store and store.lat is not None and store.lon is not None:
                    info["store"] = store.to_dict()
                    break

        all_unique_deals: list[FlippDeal] = []
        seen_deal_ids: set[int] = set()
        seen_per_store: dict[str, set[int]] = {key: set() for key in selected_map}

        if self.watched_items:
            try:
                results_by_kw = await self.api.async_get_watched_deals(self.watched_items)
            except FlippApiError as err:
                raise UpdateFailed(f"Error communicating with Flipp API: {err}") from err
            except Exception as err:
                raise UpdateFailed(f"Unexpected error updating Flipp data: {err}") from err

            for kw, deals in results_by_kw.items():
                for deal in deals:
                    matched_key = _match_selected_store(deal.merchant, selected_map)
                    if not matched_key:
                        continue
                    deal_dict = deal.to_dict()
                    store_deals_by_keyword[matched_key][kw].append(deal_dict)
                    if deal.id not in seen_per_store[matched_key]:
                        seen_per_store[matched_key].add(deal.id)
                        deals_by_store[matched_key].append(deal_dict)
                    if deal.id not in seen_deal_ids:
                        seen_deal_ids.add(deal.id)
                        all_unique_deals.append(deal)
        else:
            for key, info in store_info.items():
                store_name = info["name"]
                for flyer_id in info["flyer_ids"]:
                    items = await self.api.async_get_flyer_items(flyer_id, store_name)
                    for deal in items:
                        if deal.id and deal.id in seen_per_store[key]:
                            continue
                        if deal.id:
                            seen_per_store[key].add(deal.id)
                        deals_by_store[key].append(deal.to_dict())
                        if not deal.id or deal.id not in seen_deal_ids:
                            if deal.id:
                                seen_deal_ids.add(deal.id)
                            all_unique_deals.append(deal)

        self._deal_images = {
            str(deal.id): deal.image_url
            for deal in all_unique_deals
            if deal.id and deal.image_url
        }
        self._store_logos = store_logos
        self._active_logo_keys = set(selected_map.keys())

        await self._run_routine_logo_cleanup()

        all_unique_deals.sort(key=lambda d: (d.merchant.lower(), d.name.lower()))
        return {
            "config_mode": MODE_STORE,
            "all_deals": [deal.to_dict() for deal in all_unique_deals],
            "deals_by_store": deals_by_store,
            "store_deals_by_keyword": store_deals_by_keyword,
            "store_info": store_info,
            "deals_by_keyword": {},
            "lowest_deals": {},
            "total_count": len(all_unique_deals),
            "selected_stores": self.selected_stores,
            "excluded_merchants": self.excluded_merchants,
            "included_merchants": self.included_merchants,
            "last_update": dt_util.utcnow().isoformat(),
        }

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch data from Flipp API."""
        if self.config_mode == MODE_STORE:
            return await self._async_update_store_mode()

        if not self.watched_items:
            _LOGGER.debug("No watched items configured for Flipp coordinator")
            self._deal_images = {}
            self._store_logos = {}
            self._active_logo_keys = set()
            await self._run_routine_logo_cleanup()
            return {
                "config_mode": self.config_mode,
                "all_deals": [],
                "deals_by_keyword": {},
                "deals_by_store": {},
                "lowest_deals": {},
                "total_count": 0,
                "excluded_merchants": self.excluded_merchants,
                "included_merchants": self.included_merchants,
                "last_update": dt_util.utcnow().isoformat(),
            }

        try:
            results_by_kw = await self.api.async_get_watched_deals(self.watched_items)
        except FlippApiError as err:
            raise UpdateFailed(f"Error communicating with Flipp API: {err}") from err
        except Exception as err:
            raise UpdateFailed(f"Unexpected error updating Flipp data: {err}") from err

        all_unique_deals: list[FlippDeal] = []
        seen_deal_ids: set[int] = set()
        deals_by_keyword_dict: dict[str, list[dict[str, Any]]] = {}
        lowest_deals_dict: dict[str, dict[str, Any] | None] = {}

        for kw, deals in results_by_kw.items():
            allowed_deals = [d for d in deals if self._is_merchant_allowed(d.merchant)]

            deals_by_keyword_dict[kw] = [deal.to_dict() for deal in allowed_deals]
            for deal in allowed_deals:
                if deal.id not in seen_deal_ids:
                    seen_deal_ids.add(deal.id)
                    all_unique_deals.append(deal)

            priced_deals = [d for d in allowed_deals if d.raw_price is not None]
            if priced_deals:
                lowest_deal = min(priced_deals, key=lambda d: d.raw_price)
                if lowest_deal.flyer_id:
                    preferred_id = self.preferred_stores.get(
                        normalize_merchant_key(lowest_deal.merchant)
                    )
                    store = await self.api.async_get_store_for_flyer(
                        lowest_deal.flyer_id, preferred_store_id=preferred_id
                    )
                    lowest_deal.store = store
                lowest_deals_dict[kw] = lowest_deal.to_dict()
            else:
                lowest_deals_dict[kw] = None

        self._deal_images = {
            str(deal.id): deal.image_url
            for deal in all_unique_deals
            if deal.image_url
        }

        needed_merchants = {
            deal.merchant
            for deal in all_unique_deals
            if deal.merchant
        }
        self._store_logos = await self.api.async_get_merchant_logos(needed_merchants)
        self._active_logo_keys = {
            normalize_merchant_key(m) for m in needed_merchants if m
        }

        await self._run_routine_logo_cleanup()

        all_unique_deals.sort(key=lambda d: (d.merchant.lower(), d.name.lower()))

        return {
            "config_mode": self.config_mode,
            "all_deals": [deal.to_dict() for deal in all_unique_deals],
            "deals_by_keyword": deals_by_keyword_dict,
            "deals_by_store": {},
            "lowest_deals": lowest_deals_dict,
            "total_count": len(all_unique_deals),
            "excluded_merchants": self.excluded_merchants,
            "included_merchants": self.included_merchants,
            "last_update": dt_util.utcnow().isoformat(),
        }

    def get_image_url(self, deal_id: str | int) -> str | None:
        """Get upstream image URL for a given deal ID."""
        return self._deal_images.get(str(deal_id))

    def get_local_logo_url(self, merchant_name_or_key: str) -> str | None:
        """Get cached local logo URL for a merchant without event-loop disk I/O."""
        if not merchant_name_or_key:
            return None
        key = normalize_merchant_key(merchant_name_or_key)
        return self._local_logos.get(key)

    def get_store_logo_url(self, merchant_name_or_key: str) -> str | None:
        """Get upstream store banner URL for a needed merchant."""
        if not merchant_name_or_key:
            return None
        key = normalize_merchant_key(merchant_name_or_key)
        return self._store_logos.get(key)
