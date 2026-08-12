"""Auto-add new data sources as JSON overrides (not Python source modifications)."""

from __future__ import annotations

import json
import pathlib
import re

from filelock import FileLock

from sl2cw.data_sources import SUPPORTED_DISPLAY_NAMES, SUPPORTED_RESOURCE_TYPES, OVERRIDES_PATH, _load_overrides
from sl2cw.utils.check_updates import (
    check_for_updates, _fetch_page, _extract_resource_types_from_api,
    _extract_catalog_entries, API_DOC_URL, DATA_SOURCE_CATALOG_URL,
)


def _source_name_from_display(display_name: str) -> str:
    """Convert a display name like 'Amazon CloudFront Distribution' to a source_name like 'CLOUDFRONT'."""
    # Remove common prefixes
    name = display_name
    for prefix in ("Amazon ", "AWS ", "Amazon Amazon "):
        if name.startswith(prefix):
            name = name[len(prefix):]
            break
    # Take first word or two, uppercase, replace spaces with underscore
    parts = re.split(r"[\s\-]+", name)
    # Use first 1-2 meaningful words
    key_parts = [p.upper() for p in parts[:2] if p.upper() not in ("LOGS", "LOG", "USING", "SERVICE")]
    return "_".join(key_parts) if key_parts else parts[0].upper()


def _lookup_catalog_cached(display_name: str, catalog_entries: list[tuple[str, str]]) -> tuple[str, str]:
    """Look up CW @data_source_name and @data_source_type using pre-fetched catalog entries.

    Same heuristic as lookup_catalog_for_source but avoids a network call per source.
    Returns (data_source_name, data_source_type) or ("", "") if not found.
    """
    if not catalog_entries:
        return ("", "")

    display_lower = display_name.lower()
    keyword_map = {
        "vpc flow": "amazon_vpc",
        "route 53": "amazon_route53",
        "cloudtrail": "aws_cloudtrail",
        "eks": "amazon_eks",
        "waf": "aws_waf",
        "security hub": "aws_security_hub",
        "nlb": "aws_nlb",
        "cloudfront": "amazon_cloudfront",
        "bedrock agentcore": "amazon_bedrock_agentcore",
        "msk": "amazon_msk",
    }

    matched_name = ""
    for keyword, catalog_name in keyword_map.items():
        if keyword in display_lower:
            matched_name = catalog_name
            break

    if not matched_name:
        return ("", "")

    for name, dtype in catalog_entries:
        if name == matched_name:
            return (name, dtype)

    return (matched_name, "")


def auto_add_new_sources(dry_run: bool = False) -> list[str]:
    """Check for new sources and add them as JSON overrides.

    Instead of modifying data_sources.py Python source, writes new entries to
    data_source_overrides.json using the same format as the PUT endpoint.
    After writing, calls _load_overrides() to reload into memory.

    Returns list of display names that were added (or would be added in dry_run).
    """
    result = check_for_updates(timeout=15)
    if not result.success or result.is_current:
        return []

    new_sources = result.new_data_sources
    if not new_sources:
        return []

    if dry_run:
        return new_sources

    # Fetch external data BEFORE acquiring the file lock — these network calls
    # don't depend on file content and each has a 10-second timeout.
    api_html = _fetch_page(API_DOC_URL, timeout=10)
    all_rts = _extract_resource_types_from_api(api_html) if api_html else set()

    catalog_html = _fetch_page(DATA_SOURCE_CATALOG_URL, timeout=10)
    catalog_entries = _extract_catalog_entries(catalog_html) if catalog_html else []

    # Build new override entries
    new_entries: dict[str, dict] = {}

    for ds in new_sources:
        rt = ""
        for new_rt in result.new_resource_types:
            ds_lower = ds.lower()
            rt_lower = new_rt.lower()
            if any(word in rt_lower for word in ds_lower.split() if len(word) > 3):
                rt = new_rt
                break
        # Also check existing valid resource types from the (already-fetched) API
        if not rt:
            for valid_rt in all_rts:
                rt_lower = valid_rt.lower()
                if any(word in rt_lower for word in ds.lower().split() if len(word) > 3):
                    rt = valid_rt
                    break
        # Skip sources that don't have a matching ResourceType — can't generate valid IaC
        if not rt:
            continue

        # Look up CW data source name/type from the (already-fetched) catalog
        cw_name, cw_type = _lookup_catalog_cached(ds, catalog_entries)
        source_name = _source_name_from_display(ds)

        new_entries[source_name] = {
            "display_name": ds,
            "resource_type": rt,
            "telemetry_source_types": [],
            "log_group_pattern": "",
            "cw_data_source_name": cw_name,
            "cw_data_source_type": cw_type,
            "telemetry_config": {},
        }

    if not new_entries:
        return []

    # Write to JSON overrides file with file locking
    lock_path = OVERRIDES_PATH.with_suffix(".lock")
    with FileLock(lock_path):
        if OVERRIDES_PATH.exists():
            try:
                overrides = json.loads(OVERRIDES_PATH.read_text())
            except (json.JSONDecodeError, OSError):
                overrides = {}
        else:
            overrides = {}

        # Merge new entries (don't overwrite existing overrides)
        added_names: list[str] = []
        for source_name, entry in new_entries.items():
            if source_name not in overrides:
                overrides[source_name] = entry
                added_names.append(entry["display_name"])

        OVERRIDES_PATH.write_text(json.dumps(overrides, indent=2))

    # Reload overrides into memory
    _load_overrides()

    return added_names
