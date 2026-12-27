"""Constants for the Flipp integration."""
from __future__ import annotations

import re
from typing import Final

DOMAIN: Final = "flipp"

CONF_POSTAL_CODE: Final = "postal_code"
CONF_CONFIG_MODE: Final = "config_mode"
CONF_WATCHED_ITEMS: Final = "watched_items"
CONF_SELECTED_STORES: Final = "selected_stores"
CONF_PREFERRED_STORES: Final = "preferred_stores"
CONF_EXCLUDED_MERCHANTS: Final = "excluded_merchants"
CONF_INCLUDED_MERCHANTS: Final = "included_merchants"
CONF_SCAN_INTERVAL: Final = "scan_interval"
CONF_CLEANUP_UNUSED_LOGOS: Final = "cleanup_unused_logos"

NEARBY_STORES_LIMIT: Final = 5

MODE_KEYWORD: Final = "keyword"
MODE_STORE: Final = "store"
CONFIG_MODES: Final = (MODE_KEYWORD, MODE_STORE)
DEFAULT_CONFIG_MODE: Final = MODE_KEYWORD

DEFAULT_SCAN_INTERVAL: Final = 6  # hours
DEFAULT_POSTAL_CODE: Final = "V5H0C1"
DEFAULT_WATCHED_ITEMS: Final = "milk, eggs, butter, bread"
DEFAULT_EXCLUDED_MERCHANTS: Final = "No Frills"
DEFAULT_INCLUDED_MERCHANTS: Final = ""
DEFAULT_CLEANUP_UNUSED_LOGOS: Final = True

STORE_LOGOS_SUBDIR: Final = "stores"
ALLOWED_LOGO_EXTENSIONS: Final = (".png", ".svg", ".jpg")
UPLOADABLE_LOGO_EXTENSIONS: Final = (".png", ".svg")
MAX_LOGO_BYTES: Final = 2 * 1024 * 1024  # 2 MB
MAX_ATTR_DEALS: Final = 50

ATTR_DEALS: Final = "deals"
ATTR_DEALS_TRUNCATED: Final = "deals_truncated"
ATTR_TOTAL_DEALS_AVAILABLE: Final = "total_deals_available"
ATTR_KEYWORD: Final = "keyword"
ATTR_MERCHANT: Final = "merchant"
ATTR_PRICE: Final = "price"
ATTR_VALID_FROM: Final = "valid_from"
ATTR_VALID_TO: Final = "valid_to"
ATTR_IMAGE_URL: Final = "image_url"
ATTR_FLYER_ID: Final = "flyer_id"
ATTR_POSTAL_CODE: Final = "postal_code"
ATTR_WATCHED_KEYWORDS: Final = "watched_keywords"
ATTR_EXCLUDED_MERCHANTS: Final = "excluded_merchants"
ATTR_CONFIG_MODE: Final = "config_mode"
ATTR_SELECTED_STORES: Final = "selected_stores"
ATTR_STORE_NAME: Final = "store_name"
ATTR_STORE_KEY: Final = "store_key"
ATTR_STORE_LOGO: Final = "store_logo"
ATTR_DEAL_COUNT: Final = "deal_count"
ATTR_HAS_DEALS: Final = "has_deals"
ATTR_AVAILABLE_NEARBY: Final = "available_nearby"


def normalize_merchant_key(merchant_name: str) -> str:
    """Normalize a merchant name into a filesystem/URL-safe key."""
    return re.sub(r"[^a-zA-Z0-9]+", "_", merchant_name.lower()).strip("_")
