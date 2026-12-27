"""Async API client for Flipp."""
from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
import logging
import random
from typing import Any

import aiohttp

from .const import normalize_merchant_key

_LOGGER = logging.getLogger(__name__)

SEARCH_URL = "https://backflipp.wishabi.com/flipp/items/search"
FLYER_DATA_URL = "https://backflipp.wishabi.com/flipp/data"
FLYER_ITEMS_URL = "https://dam.flippenterprise.net/api/flipp/flyers/{flyer_id}/flyer_items"
STORE_NEARBY_URL = (
    "https://dam.flippenterprise.net/api/flipp/flyers/{flyer_id}/stores/nearby"
)
STORE_DETAILS_URL = "https://backflipp.wishabi.com/flipp/stores/{store_id}"


class FlippApiError(Exception):
    """Base exception for Flipp API errors."""


class FlippConnectionError(FlippApiError):
    """Exception for connection failures."""


@dataclass
class FlippStore:
    """Representation of store location details."""

    id: int
    name: str
    address: str
    city: str
    province: str
    postal_code: str
    lat: float | None
    lon: float | None

    def to_dict(self) -> dict[str, Any]:
        """Convert store details to dictionary."""
        return asdict(self)


@dataclass
class FlippDeal:
    """Representation of a single flyer deal item."""

    id: int
    name: str
    merchant: str
    price: str
    raw_price: float | None
    pre_price: str | None
    valid_from: str
    valid_to: str
    image_url: str | None
    flyer_id: int
    keyword: str
    store: FlippStore | None = None

    def to_dict(self) -> dict[str, Any]:
        """Convert deal to dictionary for entity attributes."""
        res = asdict(self)
        if self.store:
            res["store"] = self.store.to_dict()
        res["proxy_image_url"] = f"/api/flipp/image/{self.id}"
        return res


class FlippApiClient:
    """Client for interacting with Flipp REST APIs."""

    def __init__(self, session: aiohttp.ClientSession, postal_code: str) -> None:
        """Initialize the client."""
        self._session = session
        self.postal_code = postal_code.replace(" ", "").upper()
        self._store_cache: dict[int, FlippStore | None] = {}
        self._store_detail_cache: dict[int, FlippStore | None] = {}
        self._nearby_stores_cache: dict[int, list[FlippStore]] = {}
        self._headers = {
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json",
            "Referer": "https://flipp.com/",
            "Origin": "https://flipp.com",
        }

    def _generate_sid(self) -> str:
        """Generate arbitrary 16-digit session id for Flipp enterprise API."""
        return str(random.randint(10**15, 10**16 - 1))

    async def async_get_store_details(self, store_id: int) -> FlippStore | None:
        """Fetch detailed store location and coordinates for a specific store ID."""
        if not store_id:
            return None
        if store_id in self._store_detail_cache:
            return self._store_detail_cache[store_id]

        try:
            detail_url = STORE_DETAILS_URL.format(store_id=store_id)
            async with self._session.get(
                detail_url,
                headers=self._headers,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as detail_resp:
                if detail_resp.status != 200:
                    self._store_detail_cache[store_id] = None
                    return None

                data = await detail_resp.json()
                lat = data.get("lat")
                lon = data.get("lon")
                store = FlippStore(
                    id=store_id,
                    name=data.get("name") or data.get("merchant_name") or "Unknown Store",
                    address=data.get("address") or "",
                    city=data.get("city") or "",
                    province=data.get("province") or "",
                    postal_code=data.get("postal_code") or "",
                    lat=float(lat) if lat is not None else None,
                    lon=float(lon) if lon is not None else None,
                )
                self._store_detail_cache[store_id] = store
                return store
        except Exception as err:
            _LOGGER.debug("Could not fetch store details for store %s: %s", store_id, err)
            self._store_detail_cache[store_id] = None
            return None

    async def async_get_nearby_stores_for_flyer(
        self, flyer_id: int, limit: int = 5
    ) -> list[FlippStore]:
        """Return up to `limit` closest store locations for a given flyer ID."""
        if not flyer_id or limit <= 0:
            return []

        if flyer_id in self._nearby_stores_cache and len(self._nearby_stores_cache[flyer_id]) >= limit:
            return self._nearby_stores_cache[flyer_id][:limit]

        try:
            nearby_url = STORE_NEARBY_URL.format(flyer_id=flyer_id)
            params = {
                "postal_code": self.postal_code,
                "locale": "en",
            }
            async with self._session.get(
                nearby_url,
                params=params,
                headers=self._headers,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                if resp.status != 200:
                    return []

                stores_list = await resp.json()
                if not stores_list or not isinstance(stores_list, list):
                    return []
        except Exception as err:
            _LOGGER.debug("Could not fetch nearby stores for flyer %s: %s", flyer_id, err)
            return []

        results: list[FlippStore] = []
        for entry in stores_list[:limit]:
            store_id = entry.get("id") if isinstance(entry, dict) else None
            if not store_id:
                continue
            store = await self.async_get_store_details(int(store_id))
            if store is not None:
                results.append(store)

        if results:
            self._nearby_stores_cache[flyer_id] = results
        return results

    async def async_get_store_for_flyer(
        self, flyer_id: int, preferred_store_id: int | None = None
    ) -> FlippStore | None:
        """Resolve preferred store location (if set) or closest store for a flyer ID."""
        if preferred_store_id:
            preferred = await self.async_get_store_details(int(preferred_store_id))
            if preferred is not None:
                return preferred

        if not flyer_id:
            return None

        if flyer_id in self._store_cache:
            return self._store_cache[flyer_id]

        nearby = await self.async_get_nearby_stores_for_flyer(flyer_id, limit=1)
        store = nearby[0] if nearby else None
        self._store_cache[flyer_id] = store
        return store

    async def _async_fetch_flyers_data(self) -> list[dict[str, Any]]:
        """Fetch raw flyer metadata list for this postal code."""
        params = {"postal_code": self.postal_code}
        try:
            async with self._session.get(
                FLYER_DATA_URL,
                params=params,
                headers=self._headers,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    flyers = data.get("flyers", [])
                    return flyers if isinstance(flyers, list) else []
        except Exception as err:
            _LOGGER.warning("Could not fetch flyer data for %s: %s", self.postal_code, err)
        return []

    async def async_get_available_merchants(
        self, force_refresh: bool = False
    ) -> list[str]:
        """Retrieve list of unique merchants/stores available in this postal code."""
        if (
            not force_refresh
            and hasattr(self, "_available_merchants_cache")
            and self._available_merchants_cache
        ):
            return self._available_merchants_cache

        flyers = await self._async_fetch_flyers_data()
        merchants: set[str] = set()
        for flyer in flyers:
            m = flyer.get("merchant")
            if m and m.strip():
                merchants.add(m.strip())
        if merchants:
            sorted_merchants = sorted(list(merchants))
            self._available_merchants_cache = sorted_merchants
            return sorted_merchants
        return []

    async def async_get_flyers_data(self) -> list[dict[str, Any]]:
        """Public wrapper to fetch raw flyer metadata list for this postal code."""
        return await self._async_fetch_flyers_data()

    async def async_get_flyer_items(
        self, flyer_id: int, merchant_name: str
    ) -> list[FlippDeal]:
        """Fetch all active items in a specific flyer for store mode."""
        if not flyer_id:
            return []

        url = FLYER_ITEMS_URL.format(flyer_id=flyer_id)
        params = {
            "locale": "en",
            "postal_code": self.postal_code,
            "sid": self._generate_sid(),
        }
        try:
            async with self._session.get(
                url,
                params=params,
                headers=self._headers,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status != 200:
                    _LOGGER.warning(
                        "Flipp flyer items API returned status %s for flyer %s",
                        resp.status,
                        flyer_id,
                    )
                    return []
                items = await resp.json()
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            _LOGGER.warning(
                "Connection error fetching flyer items for flyer %s: %s",
                flyer_id,
                err,
            )
            return []

        if not isinstance(items, list):
            return []

        deals: list[FlippDeal] = []
        for item in items:
            raw_price = item.get("current_price") or item.get("price")
            pre_price = item.get("pre_price_text")

            if raw_price is not None:
                try:
                    price_val = float(raw_price)
                    formatted_price = f"${price_val:.2f}"
                    parsed_raw: float | None = price_val
                except (ValueError, TypeError):
                    formatted_price = str(raw_price)
                    parsed_raw = None
            else:
                formatted_price = "Sale"
                parsed_raw = None

            display_price = f"{pre_price} {formatted_price}" if pre_price else formatted_price
            image_url = (
                item.get("cutout_image_url")
                or item.get("clean_image_url")
                or item.get("clipping_image_url")
            )
            deals.append(
                FlippDeal(
                    id=item.get("id") or item.get("flyer_item_id") or 0,
                    name=item.get("name") or "Unknown Product",
                    merchant=merchant_name or item.get("merchant_name") or "Unknown Store",
                    price=display_price,
                    raw_price=parsed_raw,
                    pre_price=pre_price,
                    valid_from=item.get("valid_from") or "",
                    valid_to=item.get("valid_to") or "",
                    image_url=image_url,
                    flyer_id=flyer_id,
                    keyword="",
                )
            )

        return deals

    async def async_get_merchant_logos(self, needed_merchants: set[str]) -> dict[str, str]:
        """Retrieve logo URLs only for the specified needed merchant names."""
        if not needed_merchants:
            return {}

        needed_keys = {normalize_merchant_key(m) for m in needed_merchants if m}
        flyers = await self._async_fetch_flyers_data()
        logos: dict[str, str] = {}
        for flyer in flyers:
            merchant = flyer.get("merchant")
            logo_url = flyer.get("merchant_logo")
            if not merchant or not logo_url:
                continue
            key = normalize_merchant_key(merchant)
            if key in needed_keys and key not in logos:
                if logo_url.startswith("http://"):
                    logo_url = "https://" + logo_url[len("http://"):]
                logos[key] = logo_url
        return logos

    async def async_search_item(self, query: str) -> list[FlippDeal]:
        """Search active flyer items for a specific keyword in the configured postal code."""
        clean_q = query.strip()
        if not clean_q:
            return []

        params = {
            "postal_code": self.postal_code,
            "q": clean_q,
        }

        try:
            async with self._session.get(
                SEARCH_URL,
                params=params,
                headers=self._headers,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status != 200:
                    text = await resp.text()
                    _LOGGER.warning(
                        "Flipp search API returned status %s for query '%s': %s",
                        resp.status,
                        clean_q,
                        text[:200],
                    )
                    raise FlippApiError(f"HTTP {resp.status} from Flipp search API")

                data = await resp.json()
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            _LOGGER.error("Connection error while querying Flipp API: %s", err)
            raise FlippConnectionError(f"Error communicating with Flipp: {err}") from err

        items = data.get("items", [])
        deals: list[FlippDeal] = []

        for item in items:
            raw_price = item.get("current_price")
            pre_price = item.get("pre_price_text")

            if raw_price is not None:
                try:
                    price_val = float(raw_price)
                    formatted_price = f"${price_val:.2f}"
                except (ValueError, TypeError):
                    formatted_price = f"${raw_price}"
            else:
                formatted_price = "Sale"

            if pre_price:
                display_price = f"{pre_price} {formatted_price}"
            else:
                display_price = formatted_price

            deals.append(
                FlippDeal(
                    id=item.get("id") or item.get("flyer_item_id") or 0,
                    name=item.get("name") or "Unknown Product",
                    merchant=item.get("merchant_name") or "Unknown Store",
                    price=display_price,
                    raw_price=float(raw_price) if raw_price is not None else None,
                    pre_price=pre_price,
                    valid_from=item.get("valid_from") or "",
                    valid_to=item.get("valid_to") or "",
                    image_url=item.get("clean_image_url") or item.get("clipping_image_url"),
                    flyer_id=item.get("flyer_id") or 0,
                    keyword=clean_q,
                )
            )

        return deals

    async def async_get_watched_deals(
        self, watch_keywords: list[str]
    ) -> dict[str, list[FlippDeal]]:
        """Fetch matching deals across all configured watch keywords.

        Returns a dictionary mapping keyword -> list of unique FlippDeal objects.
        """
        results_by_keyword: dict[str, list[FlippDeal]] = {}

        for kw in watch_keywords:
            clean_kw = kw.strip().lower()
            if not clean_kw:
                continue

            try:
                deals = await self.async_search_item(clean_kw)
                results_by_keyword[clean_kw] = deals
            except Exception as err:
                _LOGGER.error("Failed to search deals for keyword '%s': %s", clean_kw, err)
                results_by_keyword[clean_kw] = []

        return results_by_keyword
