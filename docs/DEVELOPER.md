# Developer Documentation — Flipp (`flipp`)

## Architecture Overview

`custom_components/flipp` is structured around a single `DataUpdateCoordinator` (`FlippDataUpdateCoordinator`), an async `aiohttp` API client (`FlippApiClient`), and a local HTTP proxy (`FlippImageProxyView`).

```text
custom_components/flipp/
├── __init__.py          # Entry setup, coordinator init, registers FlippImageProxyView
├── api.py               # FlippApiClient, FlippDeal, FlippStore, FlippApiError
├── config_flow.py       # FlippConfigFlow & FlippOptionsFlowHandler
├── const.py             # Domain constants, defaults, normalize_merchant_key()
├── coordinator.py       # FlippDataUpdateCoordinator (polling & deal aggregation)
├── image_proxy.py       # FlippImageProxyView (CORS bypass + LRU cache)
├── manifest.json        # Integration metadata
├── sensor.py            # FlippTotalDealsSensor & FlippKeywordSensor
├── strings.json         # UI strings
├── translations/en.json # English translations
└── brand/               # Integration icons & logos
```

## Core Components

### 1. API Client (`api.py`)
- Uses Home Assistant's shared `aiohttp.ClientSession` (`async_get_clientsession(hass)`).
- Defines `FlippStore` and `FlippDeal` dataclasses and raises `FlippApiError` / `FlippConnectionError` on network or payload errors.

### 2. Coordinator (`coordinator.py`)
- `FlippDataUpdateCoordinator` polls Flipp at the configured `scan_interval` (hours, default `6`).
- Aggregates `all_deals`, `deals_by_keyword`, `lowest_deals`, and store logo URLs.
- Applies `included_merchants` and `excluded_merchants` filtering.

### 3. Local Image Proxy (`image_proxy.py`)
- `FlippImageProxyView` (`requires_auth = False`) is registered once per Home Assistant instance (`hass.data[DOMAIN]["image_proxy_registered"]`).
- Endpoints:
  - `GET /api/flipp/image/{deal_id}` — resolves deal image URL from active coordinators.
  - `GET /api/flipp/store_logo/{merchant_key}` — resolves merchant banner/logo URL.
  - `GET /api/flipp/image_proxy?url=...` — fallback proxy restricted to `ALLOWED_HOST_SUFFIXES` (`wishabi.net`, `wishabi.com`, `flipp.com`, `flippenterprise.net`).
- Maintains an in-memory `OrderedDict` LRU cache (`MAX_CACHE_ENTRIES = 300`, `MAX_IMAGE_BYTES = 5 MiB`, `FETCH_TIMEOUT = 10s`).
- `sensor.py` (`get_store_logo_url`) also checks `www/stores/<merchant_key>.{png,jpg,svg}` before falling back to `/api/flipp/store_logo/<merchant_key>`.

### 4. Config & Options Flow (`config_flow.py`)
- `FlippConfigFlow` handles initial setup (`postal_code`, `watched_items`, merchant filters, `scan_interval`).
- `FlippOptionsFlowHandler` uses the modern parameterless `OptionsFlow` pattern (reads `self.config_entry` automatically) and triggers `async_reload_entry` on update.

## Local Development & Validation

1. Symlink or copy `custom_components/flipp` into your Home Assistant `<config>/custom_components/flipp` directory.
2. Validate JSON & Python syntax:
   ```bash
   python3 -m json.tool custom_components/flipp/manifest.json > /dev/null
   python3 -m compileall custom_components/flipp
   ```
3. Run Home Assistant's config check (`homeassistant.check_config`) after changes and verify `validate.yml` (Hassfest + HACS) passes on push.
