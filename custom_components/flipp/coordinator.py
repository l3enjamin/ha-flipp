"""DataUpdateCoordinator for the Flipp integration."""
from __future__ import annotations

from datetime import timedelta
import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
import homeassistant.util.dt as dt_util

from .api import FlippApiClient, FlippApiError, FlippDeal
from .const import (
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    normalize_merchant_key,
)

_LOGGER = logging.getLogger(__name__)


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
    ) -> None:
        """Initialize the coordinator."""
        self.api = api
        self.watched_items = [
            item.strip().lower() for item in watched_items if item.strip()
        ]
        self.excluded_merchants = [
            m.strip().lower() for m in (excluded_merchants or []) if m.strip()
        ]
        self.included_merchants = [
            m.strip().lower() for m in (included_merchants or []) if m.strip()
        ]
        self.postal_code = api.postal_code
        self._deal_images: dict[str, str] = {}
        self._store_logos: dict[str, str] = {}

        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{self.postal_code}",
            update_interval=timedelta(hours=scan_interval_hours),
        )

    def _is_merchant_allowed(self, merchant_name: str) -> bool:
        """Check if a merchant is allowed based on excluded/included lists."""
        m_lower = (merchant_name or "").lower().strip()

        # Check exclusions first (partial match, e.g. "no frills" matches "No Frills")
        for excluded in self.excluded_merchants:
            if excluded and excluded in m_lower:
                return False

        # If an inclusion list is provided, merchant must match one of them
        if self.included_merchants:
            return any(inc in m_lower for inc in self.included_merchants if inc)

        return True

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch data from Flipp API."""
        if not self.watched_items:
            _LOGGER.debug("No watched items configured for Flipp coordinator")
            return {
                "all_deals": [],
                "deals_by_keyword": {},
                "lowest_deals": {},
                "total_count": 0,
                "excluded_merchants": self.excluded_merchants,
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
            # Filter out excluded merchants (e.g. No Frills)
            allowed_deals = [d for d in deals if self._is_merchant_allowed(d.merchant)]

            deals_by_keyword_dict[kw] = [deal.to_dict() for deal in allowed_deals]
            for deal in allowed_deals:
                if deal.id not in seen_deal_ids:
                    seen_deal_ids.add(deal.id)
                    all_unique_deals.append(deal)

            # Find lowest price among allowed deals for this keyword
            priced_deals = [d for d in allowed_deals if d.raw_price is not None]
            if priced_deals:
                lowest_deal = min(priced_deals, key=lambda d: d.raw_price)
                # Resolve store coordinates for the lowest priced deal
                if lowest_deal.flyer_id:
                    store = await self.api.async_get_store_for_flyer(lowest_deal.flyer_id)
                    lowest_deal.store = store
                lowest_deals_dict[kw] = lowest_deal.to_dict()
            else:
                lowest_deals_dict[kw] = None

        # Refresh image lookup maps for local image proxy (only active deals & needed stores)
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

        # Sort all deals alphabetically by merchant then product name
        all_unique_deals.sort(key=lambda d: (d.merchant.lower(), d.name.lower()))

        return {
            "all_deals": [deal.to_dict() for deal in all_unique_deals],
            "deals_by_keyword": deals_by_keyword_dict,
            "lowest_deals": lowest_deals_dict,
            "total_count": len(all_unique_deals),
            "excluded_merchants": self.excluded_merchants,
            "included_merchants": self.included_merchants,
            "last_update": dt_util.utcnow().isoformat(),
        }

    def get_image_url(self, deal_id: str | int) -> str | None:
        """Get upstream image URL for a given deal ID."""
        return self._deal_images.get(str(deal_id))

    def get_store_logo_url(self, merchant_name_or_key: str) -> str | None:
        """Get upstream store banner URL for a needed merchant."""
        if not merchant_name_or_key:
            return None
        key = normalize_merchant_key(merchant_name_or_key)
        return self._store_logos.get(key)
