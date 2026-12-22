"""Unit tests for Flipp logo validation, persistence, and cleanup helpers."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import tempfile
import types
import unittest

ROOT = Path(__file__).resolve().parent.parent
PKG_DIR = ROOT / "custom_components" / "flipp"

# Load const.py and logo_manager.py without requiring homeassistant installed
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

VALID_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
VALID_SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><circle cx="5" cy="5" r="4"/></svg>'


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
        unsafe_svg = b'<svg><script>alert(1)</script></svg>'
        with self.assertRaises(logo_mod.LogoValidationError):
            logo_mod.detect_and_validate_logo(unsafe_svg, filename="bad.svg")

        onload_svg = b'<svg onload="alert(1)"></svg>'
        with self.assertRaises(logo_mod.LogoValidationError):
            logo_mod.detect_and_validate_logo(onload_svg, filename="bad.svg")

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

    def test_cleanup_removes_only_unused_logos(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            logos_dir = Path(tmp)
            (logos_dir / "save_on_foods.svg").write_bytes(VALID_SVG)
            (logos_dir / "walmart.png").write_bytes(VALID_PNG)
            (logos_dir / "unused_store.jpg").write_bytes(b"old")
            (logos_dir / "notes.txt").write_text("keep me")

            removed = logo_mod.cleanup_unused_store_logos_sync(
                logos_dir, {"Save-On-Foods"}
            )
            self.assertEqual(sorted(removed), ["unused_store.jpg", "walmart.png"])
            self.assertTrue((logos_dir / "save_on_foods.svg").exists())
            self.assertTrue((logos_dir / "notes.txt").exists())


if __name__ == "__main__":
    unittest.main()
