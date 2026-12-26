"""Store logo validation, upload persistence, and routine cleanup for Flipp."""
from __future__ import annotations

import json
import logging
from pathlib import Path
import re
from typing import TYPE_CHECKING
import xml.etree.ElementTree as StdET

try:
    from defusedxml import ElementTree as DefusedET
except ImportError:  # pragma: no cover - optional in standalone unit tests
    DefusedET = None  # type: ignore[assignment]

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
CUSTOM_LOGOS_MANIFEST = ".custom_logos.json"

_DOCTYPE_OR_ENTITY_RE = re.compile(r"<!\s*(DOCTYPE|ENTITY)\b", re.IGNORECASE)
_CSS_UNSAFE_RE = re.compile(
    r"(javascript\s*:|data\s*:|vbscript\s*:|expression\s*\(|url\s*\(\s*['\"]?(?!#))",
    re.IGNORECASE,
)

_ALLOWED_SVG_TAGS = frozenset(
    {
        "svg",
        "g",
        "path",
        "circle",
        "ellipse",
        "rect",
        "line",
        "polyline",
        "polygon",
        "defs",
        "lineargradient",
        "radialgradient",
        "stop",
        "clippath",
        "mask",
        "title",
        "desc",
        "symbol",
        "use",
        "text",
        "tspan",
        "pattern",
    }
)


class LogoValidationError(ValueError):
    """Raised when an uploaded store logo fails validation."""


def get_logos_dir(hass: HomeAssistant) -> Path:
    """Return the local directory storing custom/cached store logos."""
    return Path(hass.config.path("www", STORE_LOGOS_SUBDIR))


def _local_name(tag: str) -> str:
    """Strip XML namespace prefix from a tag or attribute name."""
    if "}" in tag:
        return tag.rsplit("}", 1)[1].lower()
    if ":" in tag:
        return tag.rsplit(":", 1)[1].lower()
    return tag.lower()


def _validate_svg_xml(text: str) -> None:
    """Parse and validate SVG markup against a strict static element/attribute allowlist."""
    if _DOCTYPE_OR_ENTITY_RE.search(text):
        raise LogoValidationError("SVG DOCTYPE and ENTITY declarations are not allowed.")

    parser_mod = DefusedET if DefusedET is not None else StdET
    try:
        root = parser_mod.fromstring(text)
    except Exception as err:
        raise LogoValidationError("SVG file is not valid XML.") from err

    if _local_name(root.tag) != "svg":
        raise LogoValidationError("SVG root element must be <svg>.")

    for elem in root.iter():
        tag_name = _local_name(elem.tag)
        if tag_name not in _ALLOWED_SVG_TAGS:
            raise LogoValidationError(f"SVG element <{tag_name}> is not allowed.")

        for attr_name, attr_val in elem.attrib.items():
            local_attr = _local_name(attr_name)
            val = (attr_val or "").strip()

            if local_attr.startswith("on"):
                raise LogoValidationError(
                    f"SVG event handler attribute '{local_attr}' is not allowed."
                )

            if local_attr == "href":
                if val and not val.startswith("#"):
                    raise LogoValidationError(
                        "SVG href attributes may only reference internal '#id' fragments."
                    )

            if local_attr == "style" and _CSS_UNSAFE_RE.search(val):
                raise LogoValidationError("SVG inline style contains disallowed content.")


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

    # Check SVG by strict XML allowlist validation
    is_svg_hint = lower_name.endswith(".svg") or lower_ct in (
        "image/svg+xml",
        "text/xml",
        "application/xml",
    )
    try:
        text = data.decode("utf-8-sig").strip()
    except UnicodeDecodeError as err:
        raise LogoValidationError("Logo must be a valid PNG or SVG file.") from err

    if is_svg_hint or "<svg" in text.lower():
        _validate_svg_xml(text)
        return data, ".svg"

    raise LogoValidationError("Only PNG and SVG store logos are supported.")


def _load_protected_logo_keys(logos_dir: Path) -> set[str]:
    """Load the set of custom-uploaded merchant keys protected from auto-cleanup."""
    manifest_path = logos_dir / CUSTOM_LOGOS_MANIFEST
    if not manifest_path.is_file():
        return set()
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return {normalize_merchant_key(k) for k in raw if isinstance(k, str) and k}
    except Exception as err:
        _LOGGER.warning("Could not read custom logo manifest %s: %s", manifest_path, err)
    return set()


def _save_protected_logo_keys(logos_dir: Path, keys: set[str]) -> None:
    """Atomically persist the protected custom-uploaded merchant keys manifest."""
    manifest_path = logos_dir / CUSTOM_LOGOS_MANIFEST
    tmp_path = logos_dir / f"{CUSTOM_LOGOS_MANIFEST}.tmp"
    payload = json.dumps(sorted(keys), indent=2)
    tmp_path.write_text(payload, encoding="utf-8")
    tmp_path.replace(manifest_path)


def save_store_logo_sync(
    logos_dir: Path,
    merchant_name: str,
    data: bytes,
    ext: str,
) -> Path:
    """Persist a validated custom store logo and mark it protected from auto-cleanup."""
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

    protected = _load_protected_logo_keys(logos_dir)
    protected.add(key)
    _save_protected_logo_keys(logos_dir, protected)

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


def resolve_local_store_logos_sync(logos_dir: Path) -> dict[str, str]:
    """Scan logos_dir once in an executor and return {merchant_key: local_url}."""
    if not logos_dir.is_dir():
        return {}

    resolved: dict[str, str] = {}
    # Iterate in priority order so .svg overrides .png overrides .jpg if duplicates exist
    ext_priority = {".svg": 0, ".png": 1, ".jpg": 2}
    entries = sorted(
        (
            e
            for e in logos_dir.iterdir()
            if e.is_file() and e.suffix.lower() in ext_priority
        ),
        key=lambda e: ext_priority[e.suffix.lower()],
    )
    for entry in entries:
        key = normalize_merchant_key(entry.stem)
        if not key or key in resolved:
            continue
        mtime = int(entry.stat().st_mtime)
        resolved[key] = f"/local/{STORE_LOGOS_SUBDIR}/{entry.name}?v={mtime}"
    return resolved


def cleanup_unused_store_logos_sync(
    logos_dir: Path,
    active_keys: set[str],
    protect_custom: bool = True,
) -> list[str]:
    """Delete unused store logo files, preserving active keys and custom uploads."""
    if not logos_dir.is_dir():
        return []

    normalized_active = {normalize_merchant_key(k) for k in active_keys if k}
    protected_keys = _load_protected_logo_keys(logos_dir) if protect_custom else set()
    keep_keys = normalized_active | protected_keys
    removed: list[str] = []

    for entry in sorted(logos_dir.iterdir()):
        if not entry.is_file():
            continue
        if entry.suffix.lower() not in ALLOWED_LOGO_EXTENSIONS:
            continue
        stem_key = normalize_merchant_key(entry.stem)
        if stem_key not in keep_keys:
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


async def async_resolve_local_store_logos(hass: HomeAssistant) -> dict[str, str]:
    """Scan www/stores once in an executor and return a cached lookup map."""
    logos_dir = get_logos_dir(hass)
    return await hass.async_add_executor_job(resolve_local_store_logos_sync, logos_dir)


async def async_cleanup_unused_store_logos(
    hass: HomeAssistant,
    active_keys: set[str],
    protect_custom: bool = True,
) -> list[str]:
    """Remove unused store logos from www/stores asynchronously."""
    logos_dir = get_logos_dir(hass)
    return await hass.async_add_executor_job(
        cleanup_unused_store_logos_sync, logos_dir, active_keys, protect_custom
    )
