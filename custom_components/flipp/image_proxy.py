"""Local image proxy for Flipp deals to prevent CORS blocking on Google Maps and UI cards."""
from __future__ import annotations

from collections import OrderedDict
import logging
from urllib.parse import urlparse

import aiohttp
from aiohttp import web

from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

MAX_CACHE_ENTRIES = 300
MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB
FETCH_TIMEOUT = aiohttp.ClientTimeout(total=10)
ALLOWED_HOST_SUFFIXES = (
    "wishabi.net",
    "wishabi.com",
    "flipp.com",
    "flippenterprise.net",
)


class FlippImageProxyView(HomeAssistantView):
    """View to proxy and cache Flipp deal images locally with CORS headers."""

    url = "/api/flipp/image/{deal_id}"
    extra_urls = [
        "/api/flipp/image_proxy",
        "/api/flipp/store_logo/{merchant_key}",
    ]
    name = "api:flipp:image"
    requires_auth = False

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize the Flipp image proxy view."""
        self.hass = hass
        self._cache: OrderedDict[str, tuple[bytes, str]] = OrderedDict()

    def _get_target_url(
        self,
        request: web.Request,
        deal_id: str | None = None,
        merchant_key: str | None = None,
    ) -> str | None:
        """Resolve the target image URL from deal_id, merchant_key, or query parameter."""
        if merchant_key:
            for coordinator in self.hass.data.get(DOMAIN, {}).values():
                if hasattr(coordinator, "get_store_logo_url"):
                    url = coordinator.get_store_logo_url(merchant_key)
                    if url:
                        return url

        if deal_id:
            # Look up deal across active coordinators in hass.data[DOMAIN]
            for coordinator in self.hass.data.get(DOMAIN, {}).values():
                if hasattr(coordinator, "get_image_url"):
                    url = coordinator.get_image_url(deal_id)
                    if url:
                        return url

        # Fallback to query param ?url=
        raw_url = request.query.get("url")
        if raw_url:
            parsed = urlparse(raw_url)
            if parsed.scheme in ("http", "https") and parsed.hostname:
                host = parsed.hostname.lower()
                if any(host == suffix or host.endswith(f".{suffix}") for suffix in ALLOWED_HOST_SUFFIXES):
                    return raw_url

        return None

    async def options(
        self,
        request: web.Request,
        deal_id: str | None = None,
        merchant_key: str | None = None,
    ) -> web.Response:
        """Handle CORS pre-flight requests."""
        return web.Response(
            status=200,
            headers={
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Methods": "GET, OPTIONS",
                "Access-Control-Allow-Headers": "Content-Type, Authorization",
            },
        )

    async def get(
        self,
        request: web.Request,
        deal_id: str | None = None,
        merchant_key: str | None = None,
    ) -> web.StreamResponse:
        """Fetch and serve the proxied image."""
        target_url = self._get_target_url(request, deal_id, merchant_key)
        if not target_url:
            return web.Response(
                status=404,
                text="Image not found",
                headers={"Access-Control-Allow-Origin": "*"},
            )

        # Check memory cache
        if target_url in self._cache:
            body, content_type = self._cache[target_url]
            self._cache.move_to_end(target_url)
            return web.Response(
                body=body,
                content_type=content_type,
                headers={
                    "Access-Control-Allow-Origin": "*",
                    "Cache-Control": "public, max-age=604800",
                },
            )

        session = async_get_clientsession(self.hass)
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
            )
        }

        try:
            async with session.get(target_url, headers=headers, timeout=FETCH_TIMEOUT) as resp:
                if resp.status != 200:
                    _LOGGER.warning("Upstream error %s fetching %s", resp.status, target_url)
                    return web.Response(
                        status=resp.status,
                        text="Upstream error",
                        headers={"Access-Control-Allow-Origin": "*"},
                    )

                content_type = resp.headers.get("Content-Type", "image/jpeg").split(";")[0]
                if not content_type.startswith("image/"):
                    content_type = "image/jpeg"

                body = await resp.read()
                if len(body) > MAX_IMAGE_BYTES:
                    return web.Response(
                        status=413,
                        text="Image too large",
                        headers={"Access-Control-Allow-Origin": "*"},
                    )

                # Store in cache
                if len(self._cache) >= MAX_CACHE_ENTRIES:
                    self._cache.popitem(last=False)
                self._cache[target_url] = (body, content_type)

                return web.Response(
                    body=body,
                    content_type=content_type,
                    headers={
                        "Access-Control-Allow-Origin": "*",
                        "Cache-Control": "public, max-age=604800",
                    },
                )
        except Exception as err:
            _LOGGER.warning("Failed to proxy image %s: %s", target_url, err)
            return web.Response(
                status=502,
                text="Fetch failed",
                headers={"Access-Control-Allow-Origin": "*"},
            )

    async def head(
        self,
        request: web.Request,
        deal_id: str | None = None,
        merchant_key: str | None = None,
    ) -> web.Response:
        """Handle HEAD requests."""
        resp = await self.get(request, deal_id, merchant_key)
        if isinstance(resp, web.Response):
            return web.Response(
                status=resp.status,
                headers=resp.headers,
                content_type=resp.content_type,
            )
        return resp
