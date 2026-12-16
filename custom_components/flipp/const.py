"""Constants for the Flipp integration."""
from __future__ import annotations

import re
from typing import Final

DOMAIN: Final = "flipp"

CONF_POSTAL_CODE: Final = "postal_code"
CONF_WATCHED_ITEMS: Final = "watched_items"
CONF_EXCLUDED_MERCHANTS: Final = "excluded_merchants"
CONF_INCLUDED_MERCHANTS: Final = "included_merchants"
CONF_SCAN_INTERVAL: Final = "scan_interval"

DEFAULT_SCAN_INTERVAL: Final = 6  # hours
DEFAULT_POSTAL_CODE: Final = "V5H0C1"
DEFAULT_WATCHED_ITEMS: Final = "milk, eggs, butter, bread"
DEFAULT_EXCLUDED_MERCHANTS: Final = "No Frills"
DEFAULT_INCLUDED_MERCHANTS: Final = ""

ATTR_DEALS: Final = "deals"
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


def normalize_merchant_key(merchant_name: str) -> str:
    """Normalize a merchant name into a filesystem/URL-safe key."""
    return re.sub(r"[^a-zA-Z0-9]+", "_", merchant_name.lower()).strip("_")
