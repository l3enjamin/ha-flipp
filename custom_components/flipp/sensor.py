"""Sensor platform for the Flipp integration."""
import os
from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    ATTR_DEALS,
    ATTR_KEYWORD,
    ATTR_POSTAL_CODE,
    ATTR_WATCHED_KEYWORDS,
    DOMAIN,
    normalize_merchant_key,
)
from .coordinator import FlippDataUpdateCoordinator


def get_store_logo_url(
    hass: HomeAssistant,
    merchant_name: str | None,
    coordinator: FlippDataUpdateCoordinator | None = None,
) -> str | None:
    """Return local or lazily proxied store banner URL for a merchant if available."""
    if not merchant_name:
        return None
    key = normalize_merchant_key(merchant_name)
    for ext in (".png", ".jpg", ".svg"):
        rel_path = f"stores/{key}{ext}"
        if os.path.exists(hass.config.path("www", rel_path)):
            return f"/local/{rel_path}"
    if coordinator and coordinator.get_store_logo_url(key):
        return f"/api/flipp/store_logo/{key}"
    return None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Flipp sensor entities from a config entry."""
    coordinator: FlippDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]

    entities: list[SensorEntity] = [
        FlippTotalDealsSensor(coordinator, entry),
    ]

    for keyword in coordinator.watched_items:
        entities.append(FlippKeywordSensor(coordinator, entry, keyword))

    async_add_entities(entities)


class FlippBaseEntity(CoordinatorEntity[FlippDataUpdateCoordinator], SensorEntity):
    """Base entity for Flipp sensors."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: FlippDataUpdateCoordinator,
        entry: ConfigEntry,
    ) -> None:
        """Initialize base Flipp entity."""
        super().__init__(coordinator)
        self.entry = entry
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=f"Flipp Deals ({coordinator.postal_code})",
            manufacturer="Flipp",
            model="Grocery Flyer Watcher",
            entry_type=DeviceEntryType.SERVICE,
        )


class FlippTotalDealsSensor(FlippBaseEntity):
    """Sensor for total number of matching watched flyer deals."""

    _attr_icon = "mdi:shopping-outline"
    _attr_translation_key = "total_deals"

    def __init__(
        self,
        coordinator: FlippDataUpdateCoordinator,
        entry: ConfigEntry,
    ) -> None:
        """Initialize the total deals sensor."""
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_total_deals"
        self._attr_name = "Watched Deals Count"

    @property
    def native_value(self) -> int:
        """Return the total number of unique deals."""
        if not self.coordinator.data:
            return 0
        return self.coordinator.data.get("total_count", 0)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return details of all active deals."""
        if not self.coordinator.data:
            return {}

        return {
            ATTR_POSTAL_CODE: self.coordinator.postal_code,
            ATTR_WATCHED_KEYWORDS: self.coordinator.watched_items,
            "excluded_merchants": self.coordinator.excluded_merchants,
            "included_merchants": self.coordinator.included_merchants,
            ATTR_DEALS: self.coordinator.data.get("all_deals", []),
            "last_updated": self.coordinator.data.get("last_update"),
        }


class FlippKeywordSensor(FlippBaseEntity):
    """Sensor for deals matching a specific watched keyword, plotted on map."""

    _attr_icon = "mdi:tag-outline"

    def __init__(
        self,
        coordinator: FlippDataUpdateCoordinator,
        entry: ConfigEntry,
        keyword: str,
    ) -> None:
        """Initialize the keyword deals sensor."""
        super().__init__(coordinator, entry)
        self.keyword = keyword.lower()
        self._attr_unique_id = f"{entry.entry_id}_deals_{self.keyword}"
        self._attr_name = f"Deals: {keyword.title()}"

    @property
    def native_value(self) -> int:
        """Return number of deals for this keyword."""
        if not self.coordinator.data:
            return 0
        deals = self.coordinator.data.get("deals_by_keyword", {}).get(self.keyword, [])
        return len(deals)

    @property
    def entity_picture(self) -> str | None:
        """Return store logo for map marker pin."""
        if not self.coordinator.data:
            return None
        lowest_deal = self.coordinator.data.get("lowest_deals", {}).get(self.keyword)
        if lowest_deal and lowest_deal.get("merchant"):
            logo = get_store_logo_url(self.hass, lowest_deal["merchant"], self.coordinator)
            if logo:
                return logo
        # Fallback to product image if no store logo found
        if lowest_deal and lowest_deal.get("image_url"):
            if lowest_deal.get("id"):
                return f"/api/flipp/image/{lowest_deal['id']}"
            return lowest_deal["image_url"]
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return deals list and lowest price store coordinates for the Map card."""
        if not self.coordinator.data:
            return {}

        deals = self.coordinator.data.get("deals_by_keyword", {}).get(self.keyword, [])
        merchants = sorted(
            list({deal.get("merchant", "") for deal in deals if deal.get("merchant")})
        )
        lowest_deal = self.coordinator.data.get("lowest_deals", {}).get(self.keyword)

        attrs: dict[str, Any] = {
            ATTR_KEYWORD: self.keyword,
            ATTR_DEALS: deals,
            "merchants": merchants,
        }

        if lowest_deal:
            attrs["lowest_price"] = lowest_deal.get("price")
            attrs["lowest_price_item"] = lowest_deal.get("name")
            attrs["lowest_price_merchant"] = lowest_deal.get("merchant")
            attrs["lowest_price_valid_to"] = lowest_deal.get("valid_to")

            if lowest_deal.get("image_url"):
                if lowest_deal.get("id"):
                    attrs["flyer_image"] = f"/api/flipp/image/{lowest_deal['id']}"
                else:
                    attrs["flyer_image"] = lowest_deal["image_url"]

            logo = get_store_logo_url(self.hass, lowest_deal.get("merchant"), self.coordinator)
            if logo:
                attrs["store_logo"] = logo

            store = lowest_deal.get("store")
            if store and store.get("lat") is not None and store.get("lon") is not None:
                # Native Home Assistant Map card attributes
                attrs["latitude"] = store["lat"]
                attrs["longitude"] = store["lon"]
                attrs["store_name"] = store.get("name")
                attrs["store_address"] = store.get("address")
                attrs["store_city"] = store.get("city")
                attrs["store_postal_code"] = store.get("postal_code")

        return attrs
