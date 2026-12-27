"""The Flipp integration."""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import FlippApiClient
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
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)
from .coordinator import FlippDataUpdateCoordinator
from .image_proxy import FlippImageProxyView, FlippLogoUploadView

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Flipp from a config entry."""
    postal_code: str = entry.data[CONF_POSTAL_CODE]

    config_mode: str = entry.options.get(
        CONF_CONFIG_MODE, entry.data.get(CONF_CONFIG_MODE, DEFAULT_CONFIG_MODE)
    )
    watched_items: list[str] = entry.options.get(
        CONF_WATCHED_ITEMS, entry.data.get(CONF_WATCHED_ITEMS, [])
    )
    selected_stores: list[str] = entry.options.get(
        CONF_SELECTED_STORES, entry.data.get(CONF_SELECTED_STORES, [])
    )
    preferred_stores: dict[str, int] = entry.options.get(
        CONF_PREFERRED_STORES, entry.data.get(CONF_PREFERRED_STORES, {})
    )
    excluded_merchants: list[str] = entry.options.get(
        CONF_EXCLUDED_MERCHANTS, entry.data.get(CONF_EXCLUDED_MERCHANTS, [])
    )
    included_merchants: list[str] = entry.options.get(
        CONF_INCLUDED_MERCHANTS, entry.data.get(CONF_INCLUDED_MERCHANTS, [])
    )
    scan_interval: int = entry.options.get(
        CONF_SCAN_INTERVAL, entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    )
    cleanup_unused_logos: bool = entry.options.get(
        CONF_CLEANUP_UNUSED_LOGOS,
        entry.data.get(CONF_CLEANUP_UNUSED_LOGOS, DEFAULT_CLEANUP_UNUSED_LOGOS),
    )

    domain_data = hass.data.setdefault(DOMAIN, {})

    # Register image proxy & authenticated upload views once across all entries
    if not domain_data.get("image_proxy_registered"):
        proxy_view = FlippImageProxyView(hass)
        hass.http.register_view(proxy_view)
        hass.http.register_view(FlippLogoUploadView(hass))
        domain_data["image_proxy_view"] = proxy_view
        domain_data["image_proxy_registered"] = True

    session = async_get_clientsession(hass)
    api = FlippApiClient(session, postal_code)
    coordinator = FlippDataUpdateCoordinator(
        hass,
        api,
        watched_items=watched_items,
        excluded_merchants=excluded_merchants,
        included_merchants=included_merchants,
        scan_interval_hours=scan_interval,
        config_mode=config_mode,
        selected_stores=selected_stores,
        preferred_stores=preferred_stores,
        cleanup_unused_logos=cleanup_unused_logos,
    )

    domain_data[entry.entry_id] = coordinator
    await coordinator.async_config_entry_first_refresh()

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    entry.async_on_unload(entry.add_update_listener(async_reload_entry))

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)

    return unload_ok


async def async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload config entry when options change."""
    await hass.config_entries.async_reload(entry.entry_id)
