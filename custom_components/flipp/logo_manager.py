"""Store logo validation, upload persistence, and routine cleanup for Flipp."""
from __future__ import annotations

import logging
from pathlib import Path
import re
from typing import TYPE_CHECKING

from .const import (
    ALLOWED_LOGO_EXTENSIONS,
    MAX_LOGO_BYTES,
    STORE_LOGOS_SUBDIR,
    UPLOADABLE_LOGO_EXTENSIONS,
    normalize_merchant_key,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_SVG_TAG_RE = re.compile(r"<svg[\s>]", re.IGNORECASE)
_SVG_UNSAFE_RE = re.compile(
    r"(<script\b|javascript\s*:|\bon[a-z]+\s*=|<\s*foreignObject\b)",
    re.IGNORECASE,
)


class LogoValidationError(ValueError):
    """Raised when an uploaded store logo fails validation."""


def get_logos_dir(hass: HomeAssistant) -> Path:
    """Return the local directory storing custom/cached store logos."""
    return Path(hass.config.path("www", STORE_LOGOS_SUBDIR))


def detect_and_validate_logo(
    data: bytes,
    filename: str | None = None,
    content_type: str | None = None,
) -> tuple[bytes, str]:
    """Validate uploaded PNG or SVG logo bytes and return (bytes, extension)."""
    if not data:
        raise LogoValidationError("Uploaded logo file is empty.")
    if len(data) > MAX_LOGO_BYTES:
        raise LogoValidationError(
            f"Uploaded logo exceeds maximum size of {MAX_LOGO_BYTES // (1024 * 1024)} MB."
        )

    lower_name = (filename or "").lower()
    lower_ct = (content_type or "").split(";")[0].strip().lower()

    # Check PNG by magic signature first
    if data.startswith(PNG_MAGIC):
        if lower_name and lower_name.endswith(".svg"):
            raise LogoValidationError("File extension is .svg but content is PNG.")
        return data, ".png"

    # Check SVG by XML/tag inspection
    is_svg_hint = lower_name.endswith(".svg") or lower_ct in (
        "image/svg+xml",
        "text/xml",
        "application/xml",
    )
    try:
        text = data.decode("utf-8-sig").strip()
    except UnicodeDecodeError as err:
        raise LogoValidationError("Logo must be a valid PNG or SVG file.") from err

    if _SVG_TAG_RE.search(text) or is_svg_hint:
        if not _SVG_TAG_RE.search(text):
            raise LogoValidationError("SVG file does not contain an <svg> root element.")
        if _SVG_UNSAFE_RE.search(text):
            raise LogoValidationError(
                "SVG file contains disallowed active content (script/event handlers/foreignObject)."
            )
        return data, ".svg"

    raise LogoValidationError("Only PNG and SVG store logos are supported.")


def save_store_logo_sync(
    logos_dir: Path,
    merchant_name: str,
    data: bytes,
    ext: str,
) -> Path:
    """Persist a validated store logo to disk, replacing any prior extension."""
    key = normalize_merchant_key(merchant_name)
    if not key:
        raise LogoValidationError("Invalid store/merchant name.")
    if ext not in UPLOADABLE_LOGO_EXTENSIONS:
        raise LogoValidationError(f"Unsupported logo extension: {ext}")

    logos_dir.mkdir(parents=True, exist_ok=True)

    # Remove older logo files for the same merchant key
    for old_ext in ALLOWED_LOGO_EXTENSIONS:
        old_path = logos_dir / f"{key}{old_ext}"
        if old_path.exists():
            old_path.unlink()

    target_path = logos_dir / f"{key}{ext}"
    tmp_path = logos_dir / f".{key}{ext}.tmp"
    tmp_path.write_bytes(data)
    tmp_path.replace(target_path)
    _LOGGER.info("Saved custom store logo for '%s' at %s", merchant_name, target_path)
    return target_path


def find_local_store_logo(logos_dir: Path, merchant_name: str) -> str | None:
    """Return local URL for a store logo file if present, with cache-busting mtime."""
    key = normalize_merchant_key(merchant_name)
    if not key:
        return None
    for ext in (".svg", ".png", ".jpg"):
        candidate = logos_dir / f"{key}{ext}"
        if candidate.is_file():
            mtime = int(candidate.stat().st_mtime)
            return f"/local/{STORE_LOGOS_SUBDIR}/{key}{ext}?v={mtime}"
    return None


def cleanup_unused_store_logos_sync(
    logos_dir: Path,
    active_keys: set[str],
) -> list[str]:
    """Delete store logo files whose merchant key is not in active_keys."""
    if not logos_dir.is_dir():
        return []

    normalized_active = {normalize_merchant_key(k) for k in active_keys if k}
    removed: list[str] = []

    for entry in sorted(logos_dir.iterdir()):
        if not entry.is_file():
            continue
        if entry.suffix.lower() not in ALLOWED_LOGO_EXTENSIONS:
            continue
        stem_key = normalize_merchant_key(entry.stem)
        if stem_key not in normalized_active:
            try:
                entry.unlink()
                removed.append(entry.name)
            except OSError as err:
                _LOGGER.warning("Could not remove unused store logo %s: %s", entry, err)

    if removed:
        _LOGGER.info(
            "Cleaned up %d unused Flipp store logo(s): %s",
            len(removed),
            ", ".join(removed),
        )
    return removed


async def async_save_store_logo(
    hass: HomeAssistant,
    merchant_name: str,
    data: bytes,
    filename: str | None = None,
    content_type: str | None = None,
) -> tuple[Path, str]:
    """Validate and persist a store logo asynchronously."""
    validated_data, ext = detect_and_validate_logo(
        data, filename=filename, content_type=content_type
    )
    logos_dir = get_logos_dir(hass)
    saved_path = await hass.async_add_executor_job(
        save_store_logo_sync, logos_dir, merchant_name, validated_data, ext
    )
    key = normalize_merchant_key(merchant_name)
    return saved_path, key


async def async_cleanup_unused_store_logos(
    hass: HomeAssistant,
    active_keys: set[str],
) -> list[str]:
    """Remove unused store logos from www/stores asynchronously."""
    logos_dir = get_logos_dir(hass)
    return await hass.async_add_executor_job(
        cleanup_unused_store_logos_sync, logos_dir, active_keys
    )
