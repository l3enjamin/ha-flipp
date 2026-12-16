# Flipp for Home Assistant

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)

A Home Assistant custom integration that watches weekly grocery and retail flyer deals near your postal/ZIP code using the Flipp API. Includes per-keyword deal sensors, lowest-price tracking, merchant include/exclude filters, and a built-in CORS-safe local image proxy for Lovelace cards and map pins.

## Features

- **UI Config Flow & Options Flow**: Configure postal code, watched item keywords, included/excluded merchants, and polling interval directly in the Home Assistant UI.
- **Total Deals Sensor**: Tracks the total number of matching unique flyer deals (`Watched Deals Count`) with full deal metadata in attributes.
- **Per-Keyword Sensors**: Creates a dedicated `FlippKeywordSensor` (`Deals: <Keyword>`) for each watched item, surfacing the count of deals and highlighting the lowest-priced deal and store logo (`entity_picture`).
- **Merchant Filtering**: Filter deals by `included_merchants` (allowlist) or `excluded_merchants` (blocklist).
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
3. Enter your **Postal / ZIP Code**, **Watched Items** (e.g., `milk, eggs, butter, bread`), optional **Included / Excluded Merchants**, and **Scan Interval** (default: `6` hours).
4. Adjust options anytime via **Configure** on the Flipp integration entry.

## Entities

| Entity | Description |
| :--- | :--- |
| `sensor.flipp_deals_<postal>_watched_deals_count` | Total count of matching unique deals across all watched keywords. Attributes include `deals`, `watched_keywords`, `excluded_merchants`, `included_merchants`, and `last_updated`. |
| `sensor.flipp_deals_<postal>_deals_<keyword>` | Count of active deals for a specific watched keyword, with `entity_picture` pointing to the lowest-price merchant's logo. |

## Developer Documentation

See [docs/DEVELOPER.md](docs/DEVELOPER.md) for architecture details, API client behavior, image proxy endpoints, and local development instructions.
