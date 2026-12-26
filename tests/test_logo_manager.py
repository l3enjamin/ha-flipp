"""Unit tests for Flipp logo validation, persistence, cleanup, and upload view."""
from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest

ROOT = Path(__file__).resolve().parent.parent
PKG_DIR = ROOT / "custom_components" / "flipp"

# Stub minimal Home Assistant & aiohttp modules so tests run standalone
if "custom_components" not in sys.modules:
    pkg = types.ModuleType("custom_components")
    pkg.__path__ = [str(ROOT / "custom_components")]
    sys.modules["custom_components"] = pkg

if "custom_components.flipp" not in sys.modules:
    flipp_pkg = types.ModuleType("custom_components.flipp")
    flipp_pkg.__path__ = [str(PKG_DIR)]
    sys.modules["custom_components.flipp"] = flipp_pkg

const_spec = importlib.util.spec_from_file_location(
    "custom_components.flipp.const", PKG_DIR / "const.py"
)
assert const_spec and const_spec.loader
const_mod = importlib.util.module_from_spec(const_spec)
sys.modules["custom_components.flipp.const"] = const_mod
const_spec.loader.exec_module(const_mod)

logo_spec = importlib.util.spec_from_file_location(
    "custom_components.flipp.logo_manager", PKG_DIR / "logo_manager.py"
)
assert logo_spec and logo_spec.loader
logo_mod = importlib.util.module_from_spec(logo_spec)
sys.modules["custom_components.flipp.logo_manager"] = logo_mod
logo_spec.loader.exec_module(logo_mod)

# Minimal aiohttp / HA stubs for testing FlippLogoUploadView
aiohttp_mod = types.ModuleType("aiohttp")


class _ClientTimeout:
    def __init__(self, total: int = 10) -> None:
        self.total = total


class _FakeResponse:
    def __init__(self, status: int = 200, body: Any = None, **kwargs: Any) -> None:
        self.status = status
        self.body = body
        self.kwargs = kwargs


class _FakeWeb:
    Request = object
    StreamResponse = _FakeResponse
    Response = _FakeResponse

    @staticmethod
    def json_response(data: dict, status: int = 200) -> _FakeResponse:
        return _FakeResponse(status=status, body=data)


aiohttp_mod.ClientTimeout = _ClientTimeout
aiohttp_mod.web = _FakeWeb
sys.modules.setdefault("aiohttp", aiohttp_mod)

ha_mod = types.ModuleType("homeassistant")
ha_comp = types.ModuleType("homeassistant.components")
ha_http = types.ModuleType("homeassistant.components.http")


class _FakeHomeAssistantView:
    pass


ha_http.HomeAssistantView = _FakeHomeAssistantView
ha_core = types.ModuleType("homeassistant.core")
ha_core.HomeAssistant = object
ha_helpers = types.ModuleType("homeassistant.helpers")
ha_aiohttp = types.ModuleType("homeassistant.helpers.aiohttp_client")
ha_aiohttp.async_get_clientsession = lambda hass: None

for name, mod in (
    ("homeassistant", ha_mod),
    ("homeassistant.components", ha_comp),
    ("homeassistant.components.http", ha_http),
    ("homeassistant.core", ha_core),
    ("homeassistant.helpers", ha_helpers),
    ("homeassistant.helpers.aiohttp_client", ha_aiohttp),
):
    sys.modules.setdefault(name, mod)

proxy_spec = importlib.util.spec_from_file_location(
    "custom_components.flipp.image_proxy", PKG_DIR / "image_proxy.py"
)
assert proxy_spec and proxy_spec.loader
proxy_mod = importlib.util.module_from_spec(proxy_spec)
sys.modules["custom_components.flipp.image_proxy"] = proxy_mod
proxy_spec.loader.exec_module(proxy_mod)

VALID_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
VALID_SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><circle cx="5" cy="5" r="4"/></svg>'


class _FakeContent:
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks

    async def iter_chunked(self, size: int):
        for chunk in self._chunks:
            yield chunk


class _FakeRequest:
    def __init__(
        self,
        *,
        is_admin: bool,
        content_type: str = "image/png",
        chunks: list[bytes] | None = None,
    ) -> None:
        self.headers = {"Content-Type": content_type}
        self._data = {"hass_user": types.SimpleNamespace(is_admin=is_admin)}
        self.content = _FakeContent(chunks or [])

    def get(self, key: str, default=None):
        return self._data.get(key, default)


class TestLogoManager(unittest.TestCase):
    """Tests for PNG/SVG validation, saving, lookup, and cleanup."""

    def test_validate_png_and_svg(self) -> None:
        data, ext = logo_mod.detect_and_validate_logo(VALID_PNG, filename="logo.png")
        self.assertEqual(ext, ".png")
        self.assertEqual(data, VALID_PNG)

        data, ext = logo_mod.detect_and_validate_logo(VALID_SVG, filename="logo.svg")
        self.assertEqual(ext, ".svg")
        self.assertEqual(data, VALID_SVG)

    def test_reject_unsafe_svg_and_invalid_formats(self) -> None:
        bad_svgs = [
            b"<svg><script>alert(1)</script></svg>",
            b'<svg onload="alert(1)"></svg>',
            b'<svg><animate attributeName="href" to="javascript:alert(1)"/></svg>',
            b'<svg><set attributeName="onload" to="alert(1)"/></svg>',
            b'<svg><iframe src="https://evil.example"/></svg>',
            b'<svg><foreignObject><div>x</div></foreignObject></svg>',
            b'<svg><use href="javascript:alert(1)"/></svg>',
            b'<svg><use href="&#106;avascript:alert(1)"/></svg>',
            b'<svg><use href="data:image/svg+xml,<svg/>"/></svg>',
            b'<!DOCTYPE svg [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><svg>&xxe;</svg>',
        ]
        for payload in bad_svgs:
            with self.subTest(payload=payload):
                with self.assertRaises(logo_mod.LogoValidationError):
                    logo_mod.detect_and_validate_logo(payload, filename="bad.svg")

        with self.assertRaises(logo_mod.LogoValidationError):
            logo_mod.detect_and_validate_logo(b"not an image", filename="bad.jpg")

        with self.assertRaises(logo_mod.LogoValidationError):
            logo_mod.detect_and_validate_logo(VALID_PNG, filename="mismatch.svg")

        with self.assertRaises(logo_mod.LogoValidationError):
            logo_mod.detect_and_validate_logo(b"", filename="empty.png")

    def test_save_replaces_old_extension_and_finds_local_url(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            logos_dir = Path(tmp)
            old_jpg = logos_dir / "save_on_foods.jpg"
            old_jpg.write_bytes(b"old")

            saved = logo_mod.save_store_logo_sync(
                logos_dir, "Save-On-Foods", VALID_SVG, ".svg"
            )
            self.assertTrue(saved.exists())
            self.assertEqual(saved.name, "save_on_foods.svg")
            self.assertFalse(old_jpg.exists())

            url = logo_mod.find_local_store_logo(logos_dir, "Save-On-Foods")
            self.assertIsNotNone(url)
            self.assertTrue(url.startswith("/local/stores/save_on_foods.svg?v="))

            manifest = json.loads(
                (logos_dir / logo_mod.CUSTOM_LOGOS_MANIFEST).read_text(encoding="utf-8")
            )
            self.assertEqual(manifest, ["save_on_foods"])

    def test_cleanup_removes_only_unused_non_custom_logos(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            logos_dir = Path(tmp)
            # Custom-uploaded logo (protected even when not in active_keys)
            logo_mod.save_store_logo_sync(logos_dir, "Costco", VALID_SVG, ".svg")
            # Cached non-custom logos
            (logos_dir / "save_on_foods.svg").write_bytes(VALID_SVG)
            (logos_dir / "walmart.png").write_bytes(VALID_PNG)
            (logos_dir / "unused_store.jpg").write_bytes(b"old")
            (logos_dir / "notes.txt").write_text("keep me")

            removed = logo_mod.cleanup_unused_store_logos_sync(
                logos_dir, {"Save-On-Foods"}
            )
            self.assertEqual(sorted(removed), ["unused_store.jpg", "walmart.png"])
            self.assertTrue((logos_dir / "costco.svg").exists())
            self.assertTrue((logos_dir / "save_on_foods.svg").exists())
            self.assertTrue((logos_dir / "notes.txt").exists())

    def test_resolve_local_store_logos_priority(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            logos_dir = Path(tmp)
            (logos_dir / "store_a.jpg").write_bytes(b"jpg")
            (logos_dir / "store_a.svg").write_bytes(VALID_SVG)
            (logos_dir / "store_b.png").write_bytes(VALID_PNG)

            resolved = logo_mod.resolve_local_store_logos_sync(logos_dir)
            self.assertTrue(resolved["store_a"].startswith("/local/stores/store_a.svg?v="))
            self.assertTrue(resolved["store_b"].startswith("/local/stores/store_b.png?v="))


class TestLogoUploadView(unittest.TestCase):
    """Tests for admin authorization and streaming size limit in FlippLogoUploadView."""

    def test_non_admin_returns_403(self) -> None:
        view = proxy_mod.FlippLogoUploadView(hass=types.SimpleNamespace(data={}))
        req = _FakeRequest(is_admin=False, chunks=[VALID_PNG])
        resp = asyncio.run(view.post(req, "save_on_foods"))
        self.assertEqual(resp.status, 403)

    def test_raw_body_over_limit_returns_413(self) -> None:
        view = proxy_mod.FlippLogoUploadView(hass=types.SimpleNamespace(data={}))
        oversize = [b"a" * (1024 * 1024)] * 3  # 3 MB > 2 MB limit
        req = _FakeRequest(is_admin=True, content_type="image/png", chunks=oversize)
        resp = asyncio.run(view.post(req, "save_on_foods"))
        self.assertEqual(resp.status, 413)


if __name__ == "__main__":
    unittest.main()
