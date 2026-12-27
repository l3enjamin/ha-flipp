# Developer Documentation — Flipp (`flipp`)

## Architecture Overview

`custom_components/flipp` is structured around a single `DataUpdateCoordinator` (`FlippDataUpdateCoordinator`), an async `aiohttp` API client (`FlippApiClient`), a store logo manager (`logo_manager.py`), and local HTTP views (`FlippImageProxyView`, `FlippLogoUploadView`).

```text
custom_components/flipp/
├── __init__.py          # Entry setup, coordinator init, registers proxy & upload views
├── api.py               # FlippApiClient, FlippDeal, FlippStore, flyer items endpoint
├── config_flow.py       # FlippConfigFlow (keyword/store steps) & FlippOptionsFlowHandler menu
├── const.py             # Domain constants, mode keys, logo limits, normalize_merchant_key()
├── coordinator.py       # FlippDataUpdateCoordinator (keyword mode, store mode, routine cleanup)
├── image_proxy.py       # FlippImageProxyView (CORS proxy + LRU cache) & FlippLogoUploadView
├── logo_manager.py      # PNG/SVG validation, atomic persistence, unused logo cleanup
├── manifest.json        # Integration metadata
├── sensor.py            # FlippTotalDealsSensor, FlippKeywordSensor, FlippStoreSensor
├── strings.json         # UI strings
├── translations/en.json # English translations
└── brand/               # Integration icons & logos
```

## Configuration Modes

### 1. Keyword Watchlist Mode (`MODE_KEYWORD = "keyword"`)
- Searches configured `watched_items` via `FlippApiClient.async_get_watched_deals()`.
- Filters deals using `included_merchants` / `excluded_merchants`.
- Resolves store coordinates for the lowest-priced deal per keyword.
- Exposes `FlippKeywordSensor` per keyword.

### 2. Store Mode (`MODE_STORE = "store"`)
- Initializes `deals_by_store[store_key] = []` and `store_info[store_key]` for **every** store in `selected_stores`.
- If `watched_items` is provided, searches those keywords and groups matching deals under each selected store (also populating `store_deals_by_keyword`).
- If `watched_items` is empty, fetches active flyer items directly via `FlippApiClient.async_get_flyer_items(flyer_id, store_name)` (`FLYER_ITEMS_URL`).
- Exposes `FlippStoreSensor` for every selected store regardless of deal count.

#### `FlippStoreSensor` Structured Attributes
```json
{
  "store_name": "Save-On-Foods",
  "store_key": "save_on_foods",
  "available_nearby": true,
  "deal_count": 0,
  "has_deals": false,
  "deals": [],
  "flyer_ids": [123456],
  "store_logo": "/local/stores/save_on_foods.svg?v=1766397926",
  "last_updated": "2026-12-22T10:00:00+00:00"
}
```
Each item in `deals` uses `FlippDeal.to_dict()` (`id`, `name`, `merchant`, `price`, `raw_price`, `pre_price`, `valid_from`, `valid_to`, `image_url`, `proxy_image_url`, `flyer_id`, `keyword`, `store`).

## Store Logo Upload & Cleanup (`logo_manager.py`)

### Validation & Persistence
- Accepts **PNG** (validated by `\x89PNG\r\n\x1a\n` magic bytes) and **SVG** (UTF-8 XML containing `<svg` and rejecting `<script`, `javascript:`, inline `on*=` handlers, and `<foreignObject>`).
- Enforces `MAX_LOGO_BYTES = 2 * 1024 * 1024` (2 MiB).
- Uses `normalize_merchant_key()` to prevent path traversal.
- Replaces any previous `.png`, `.svg`, or `.jpg` file for the same merchant key and writes atomically (`tmp` + `replace`) into `www/stores/`.
- Local URLs include `?v=<mtime>` to bust browser caches immediately on upload.

### Entry Points
- **Options Flow UI**: `Options → Upload custom store logo` uses `selector.FileSelector` + `homeassistant.components.file_upload.process_uploaded_file`.
- **Authenticated HTTP Upload**: `POST /api/flipp/upload_logo/{merchant_key}` (`requires_auth = True`), accepting `multipart/form-data` (`file`) or raw `image/png` / `image/svg+xml` body.

### Routine & Manual Cleanup
- On every coordinator update (when `cleanup_unused_logos` is enabled), computes the **union** of active merchant keys across all loaded `FlippDataUpdateCoordinator` instances (in `store` mode: all `selected_stores`; in `keyword` mode: active merchants + any `included_merchants`).
- Removes unused `.png`, `.svg`, and `.jpg` files from `www/stores/` and prunes stale URLs from `FlippImageProxyView._cache`.
- Also runnable on demand via `Options → Clean up unused store logos now`.

## Local Development & Validation

1. Symlink or copy `custom_components/flipp` into your Home Assistant `<config>/custom_components/flipp` directory.
2. Validate JSON, Python syntax, and unit tests:
   ```bash
   python3 -m json.tool hacs.json > /dev/null
   python3 -m json.tool custom_components/flipp/manifest.json > /dev/null
   python3 -m json.tool custom_components/flipp/strings.json > /dev/null
   python3 -m json.tool custom_components/flipp/translations/en.json > /dev/null
   python3 -m compileall custom_components/flipp
   python3 -m unittest discover -s tests -v
   ```
3. Run Home Assistant's config check (`homeassistant.check_config`) after changes and verify `validate.yml` (Hassfest + HACS) passes on push.
