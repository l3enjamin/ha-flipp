"""Sensor platform for the Flipp integration."""
from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    ATTR_AVAILABLE_NEARBY,
    ATTR_CONFIG_MODE,
    ATTR_DEAL_COUNT,
    ATTR_DEALS,
    ATTR_DEALS_TRUNCATED,
    ATTR_HAS_DEALS,
    ATTR_KEYWORD,
    ATTR_POSTAL_CODE,
    ATTR_SELECTED_STORES,
    ATTR_STORE_KEY,
    ATTR_STORE_LOGO,
    ATTR_STORE_NAME,
    ATTR_TOTAL_DEALS_AVAILABLE,
    ATTR_WATCHED_KEYWORDS,
    DOMAIN,
    MAX_ATTR_DEALS,
    MODE_STORE,
    normalize_merchant_key,
)
from .coordinator import FlippDataUpdateCoordinator


_COMPACT_DEAL_FIELDS = (
    "id",
    "name",
    "merchant",
    "price",
    "raw_price",
    "valid_to",
    "proxy_image_url",
)


def _compact_deals(deals: list[dict[str, Any]], limit: int = MAX_ATTR_DEALS) -> tuple[list[dict[str, Any]], bool]:
    """Trim deal dicts to recorder-safe fields and cap list length."""
    truncated = len(deals) > limit
    compact = [
        {field: deal.get(field) for field in _COMPACT_DEAL_FIELDS if field in deal}
        for deal in deals[:limit]
    ]
    return compact, truncated


def get_store_logo_url(
    hass: HomeAssistant,
    merchant_name: str | None,
    coordinator: FlippDataUpdateCoordinator | None = None,
) -> str | None:
    """Return cached local (uploaded PNG/SVG or cached) or proxied store banner URL."""
    del hass  # Logo paths are pre-resolved in the coordinator executor
    if not merchant_name or coordinator is None:
        return None
    local_url = coordinator.get_local_logo_url(merchant_name)
    if local_url:
        return local_url
    key = normalize_merchant_key(merchant_name)
    if coordinator.get_store_logo_url(key):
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

    if coordinator.config_mode == MODE_STORE:
        for store_name in coordinator.selected_stores:
            entities.append(FlippStoreSensor(coordinator, entry, store_name))
    else:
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

        all_deals = self.coordinator.data.get("all_deals", [])
        compact_deals, truncated = _compact_deals(all_deals)
        return {
            ATTR_CONFIG_MODE: self.coordinator.config_mode,
            ATTR_POSTAL_CODE: self.coordinator.postal_code,
            ATTR_WATCHED_KEYWORDS: self.coordinator.watched_items,
            ATTR_SELECTED_STORES: self.coordinator.selected_stores,
            "excluded_merchants": self.coordinator.excluded_merchants,
            "included_merchants": self.coordinator.included_merchants,
            ATTR_DEALS: compact_deals,
            ATTR_DEALS_TRUNCATED: truncated,
            ATTR_TOTAL_DEALS_AVAILABLE: len(all_deals),
            "last_updated": self.coordinator.data.get("last_update"),
        }


class FlippStoreSensor(FlippBaseEntity):
    """Sensor for a selected store, always shown with structured deals even when empty."""

    _attr_icon = "mdi:store-outline"

    def __init__(
        self,
        coordinator: FlippDataUpdateCoordinator,
        entry: ConfigEntry,
        store_name: str,
    ) -> None:
        """Initialize the store sensor."""
        super().__init__(coordinator, entry)
        self.store_name = store_name
        self.store_key = normalize_merchant_key(store_name)
        self._attr_unique_id = f"{entry.entry_id}_store_{self.store_key}"
        self._attr_name = f"Store: {store_name}"

    def _get_store_deals(self) -> list[dict[str, Any]]:
        if not self.coordinator.data:
            return []
        return self.coordinator.data.get("deals_by_store", {}).get(self.store_key, [])

    @property
    def native_value(self) -> int:
        """Return number of active deals for this store (0 if none)."""
        return len(self._get_store_deals())

    @property
    def entity_picture(self) -> str | None:
        """Return uploaded local or proxied store logo."""
        return get_store_logo_url(self.hass, self.store_name, self.coordinator)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return structured deals payload regardless of whether deals exist."""
        deals = self._get_store_deals()
        data = self.coordinator.data or {}
        info = data.get("store_info", {}).get(self.store_key, {})
        logo = get_store_logo_url(self.hass, self.store_name, self.coordinator)

        compact_deals, truncated = _compact_deals(deals)
        attrs: dict[str, Any] = {
            ATTR_STORE_NAME: self.store_name,
            ATTR_STORE_KEY: self.store_key,
            ATTR_AVAILABLE_NEARBY: bool(info.get("available_nearby", False)),
            ATTR_DEAL_COUNT: len(deals),
            ATTR_HAS_DEALS: bool(deals),
            ATTR_DEALS: compact_deals,
            ATTR_DEALS_TRUNCATED: truncated,
            ATTR_TOTAL_DEALS_AVAILABLE: len(deals),
            "flyer_ids": info.get("flyer_ids", []),
            "last_updated": data.get("last_update"),
        }
        if logo:
            attrs[ATTR_STORE_LOGO] = logo
        store = info.get("store")
        if store and store.get("lat") is not None and store.get("lon") is not None:
            attrs["latitude"] = store["lat"]
            attrs["longitude"] = store["lon"]
            attrs["store_address"] = store.get("address")
            attrs["store_city"] = store.get("city")
            attrs["store_postal_code"] = store.get("postal_code")
        if self.coordinator.watched_items:
            attrs["deals_by_keyword"] = data.get("store_deals_by_keyword", {}).get(
                self.store_key,
                {kw: [] for kw in self.coordinator.watched_items},
            )
        return attrs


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
                attrs[ATTR_STORE_LOGO] = logo

            store = lowest_deal.get("store")
            if store and store.get("lat") is not None and store.get("lon") is not None:
                attrs["latitude"] = store["lat"]
                attrs["longitude"] = store["lon"]
                attrs["store_name"] = store.get("name")
                attrs["store_address"] = store.get("address")
                attrs["store_city"] = store.get("city")
                attrs["store_postal_code"] = store.get("postal_code")

        return attrs
