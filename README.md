# Flipp for Home Assistant

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)

A Home Assistant custom integration that watches weekly grocery and retail flyer deals near your postal/ZIP code using the Flipp API. Supports **Keyword Watchlist Mode** and **Store Mode**, merchant include/exclude filters, custom PNG/SVG store logo uploads, routine unused-logo cleanup, and a built-in CORS-safe local image proxy for Lovelace cards and map pins.

## Features

- **Two Configuration Modes**:
  - **Keyword Watchlist Mode (`keyword`)**: Tracks watched item keywords across nearby stores (with merchant allowlist/blocklist filters) and creates a sensor per keyword highlighting the lowest-priced deal.
  - **Store Mode (`store`)**: Creates a dedicated `FlippStoreSensor` entity for **every selected store**, always visible whether or not there are current deals. Deals are listed in a structured `deals` array (`[]` when empty), with optional keyword filtering.
- **Custom Store Logo Uploads (PNG / SVG)**: Upload replacement PNG or SVG logos directly in the integration **Options → Upload custom store logo** flow (or via admin-only `POST /api/flipp/upload_logo/{merchant_key}` with a streaming 2 MB limit) when upstream Flipp logos have awkward dimensions.
- **Automatic Unused Logo Cleanup**: Routinely removes unused non-custom store logos from `www/stores/` once all enabled Flipp entries are loaded (custom-uploaded logos are protected in `.custom_logos.json`), and prunes stale entries from the in-memory image proxy cache. Can also be triggered manually via **Options → Clean up unused store logos now**.
- **CORS-Safe Image Proxy**: Registers a local `HomeAssistantView` (`/api/flipp/image/{deal_id}`, `/api/flipp/image_proxy`, and `/api/flipp/store_logo/{merchant_key}`) with an in-memory LRU cache so flyer images and store logos render cleanly in dashboards and map cards without external CDN CORS issues.

## Installation (HACS)

1. Open **HACS** in Home Assistant.
2. Go to **Integrations** → **⋮** (top-right menu) → **Custom repositories**.
3. Add `https://github.com/l3enjamin/ha-flipp` with category **Integration**.
4. Search for **Flipp** and click **Download**.
5. Restart Home Assistant.

## Configuration

1. Go to **Settings** → **Devices & Services** → **Add Integration**.
2. Search for **Flipp**.
3. Enter your **Postal / ZIP Code**, select **Configuration Mode** (`Keyword Watchlist Mode` or `Store Mode`), **Scan Interval** (default: `6` hours), and whether to **Automatically clean up unused store logos** (default: enabled).
4. Complete the mode-specific step:
   - **Keyword Watchlist Mode**: Enter **Watched Items** (e.g., `milk, eggs, butter, bread`) and optional **Excluded / Allowed Stores**.
   - **Store Mode**: Select **Selected Stores** (always exposed as entities) and an optional **Keyword Filter** (leave blank to fetch all active flyer items for those stores).
5. Adjust settings, upload custom PNG/SVG store logos, or run manual logo cleanup anytime via **Configure** on the Flipp integration entry.

## Entities

| Entity | Mode | Description |
| :--- | :--- | :--- |
| `sensor.flipp_deals_<postal>_watched_deals_count` | Both | Total count of matching unique deals. Attributes include `config_mode`, `deals`, `watched_keywords`, `selected_stores`, `excluded_merchants`, `included_merchants`, and `last_updated`. |
| `sensor.flipp_deals_<postal>_deals_<keyword>` | `keyword` | Count of active deals for a specific watched keyword, with `entity_picture` pointing to the lowest-price merchant's logo. |
| `sensor.flipp_deals_<postal>_store_<store>` | `store` | Always-shown entity for a selected store (`0` when no deals). Attributes include `store_name`, `store_key`, `available_nearby`, `deal_count`, `has_deals`, structured `deals` (`[]` when empty), `flyer_ids`, `store_logo`, `deals_by_keyword` (when keywords are set), and `last_updated`. |

## Developer Documentation

See [docs/DEVELOPER.md](docs/DEVELOPER.md) for architecture details, Store Mode payload schema, logo upload/cleanup internals, API endpoints, and local development instructions.
