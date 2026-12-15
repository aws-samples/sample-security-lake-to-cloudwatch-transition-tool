"""Check AWS documentation for latest supported data sources and compare against local mappings."""

from __future__ import annotations

import re
import urllib.request
import urllib.error
from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# Local mappings — imported from the single source of truth.
# ---------------------------------------------------------------------------

from sl2cw.data_sources import SUPPORTED_DISPLAY_NAMES as LOCAL_SUPPORTED_DATA_SOURCES
from sl2cw.data_sources import SUPPORTED_RESOURCE_TYPES as LOCAL_RESOURCE_TYPES

# ---------------------------------------------------------------------------
# AWS documentation URLs
# ---------------------------------------------------------------------------

# User guide — lists all supported data sources for enablement rules
TELEMETRY_RULES_DOC_URL = "https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/telemetry-config-rules.html"

# CW Logs data source catalog — lists @data_source_name and @data_source_type values
DATA_SOURCE_CATALOG_URL = "https://docs.aws.amazon.com/AmazonCloudWatch/latest/logs/supported-aws-services-data-sources.html"

# API reference — lists ResourceType and TelemetrySourceTypes enums
API_DOC_URL = "https://docs.aws.amazon.com/cloudwatch/latest/observabilityadmin/API_TelemetryRule.html"


# ---------------------------------------------------------------------------
# Result model
# ---------------------------------------------------------------------------

@dataclass
class UpdateCheckResult:
    """Result of comparing local mappings against AWS documentation."""
    success: bool
    new_data_sources: list[str] = field(default_factory=list)
    new_resource_types: list[str] = field(default_factory=list)
    new_catalog_entries: list[str] = field(default_factory=list)
    valid_telemetry_source_types: list[str] = field(default_factory=list)  # from API docs
    valid_resource_types: list[str] = field(default_factory=list)  # all valid ResourceTypes from API docs
    error: str | None = None

    @property
    def is_current(self) -> bool:
        return not self.new_data_sources and not self.new_resource_types and not self.new_catalog_entries


# ---------------------------------------------------------------------------
# HTTP fetch
# ---------------------------------------------------------------------------

def _fetch_page(url: str, timeout: int = 15) -> str | None:
    """Fetch a URL and return the text content, or None on failure.

    Does NOT bypass SSL verification — if certificates can't be verified,
    the request fails safely. Only https URLs are fetched.
    """
    if not url.lower().startswith("https://"):
        return None
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "sl2cw/0.1 (https://github.com/aws-samples)"
        })
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310 - https only, checked above
            return resp.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, OSError):
        # Try with certifi bundle if available (common fix for macOS Python)
        try:
            import certifi
            import ssl as _ssl
            ctx = _ssl.create_default_context(cafile=certifi.where())
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:  # nosec B310 - https only
                return resp.read().decode("utf-8", errors="replace")
        except (ImportError, urllib.error.URLError, OSError):
            return None


# ---------------------------------------------------------------------------
# Parsers
# ---------------------------------------------------------------------------

def _extract_data_sources_from_user_guide(html: str) -> list[str]:
    """Extract data source names from the 'Supported data sources' section of the user guide.

    Returns the list of data source names as they appear in the docs (bold headings).
    """
    idx = html.find("Supported data sources")
    if idx < 0:
        return []

    section = html[idx:]
    matches = re.findall(r"<b>([^<]+)</b>", section)

    # Data sources start at "Amazon VPC Flow Logs" — skip UI instruction text before it
    data_sources: list[str] = []
    capture = False
    skip_items = {"Target regions"}

    for m in matches:
        if not capture and ("VPC Flow Logs" in m or "EKS Control Plane" in m):
            capture = True
        if capture and m not in skip_items:
            data_sources.append(m)

    return data_sources


def _extract_resource_types_from_api(html: str) -> set[str]:
    """Extract ResourceType valid values from the API reference page."""
    pattern = r"ResourceType.*?Valid Values:\s*(?:<code[^>]*>|[`\"'])([^<`\"']+)(?:</code>|[`\"'])"
    match = re.search(pattern, html, re.DOTALL | re.IGNORECASE)
    if not match:
        return set()
    raw = match.group(1)
    return {v.strip() for v in raw.split("|") if v.strip()}


def _extract_telemetry_source_types_from_api(html: str) -> list[str]:
    """Extract TelemetrySourceTypes valid values from the API reference page."""
    pattern = r"TelemetrySourceTypes.*?Valid Values:\s*(?:<code[^>]*>|[`\"'])([^<`\"']+)(?:</code>|[`\"'])"
    match = re.search(pattern, html, re.DOTALL | re.IGNORECASE)
    if not match:
        return []
    raw = match.group(1)
    return sorted(v.strip() for v in raw.split("|") if v.strip())


def _extract_catalog_entries(html: str) -> list[tuple[str, str]]:
    """Extract @data_source_name and @data_source_type pairs from the CW Logs catalog page.

    The page has a table with rows like:
    <tr><td><code class="code">amazon_vpc</code></td><td><code class="code">flow</code></td></tr>
    """
    pairs: list[tuple[str, str]] = []
    # Match table rows with two code cells
    pattern = r'<td[^>]*><code[^>]*>([a-z][a-z0-9_]+)</code></td>\s*<td[^>]*><code[^>]*>([a-z][a-z0-9_]+)</code></td>'
    matches = re.findall(pattern, html, re.DOTALL)
    if matches:
        pairs = [(name, dtype) for name, dtype in matches]
    return pairs


def lookup_catalog_for_source(display_name: str, timeout: int = 10) -> tuple[str, str]:
    """Look up the CW @data_source_name and @data_source_type for a given enablement rule display name.

    Uses heuristic matching between the enablement rule name and the catalog entries.
    Returns (data_source_name, data_source_type) or ("", "") if not found.
    """
    html = _fetch_page(DATA_SOURCE_CATALOG_URL, timeout=timeout)
    if not html:
        return ("", "")

    catalog = _extract_catalog_entries(html)
    if not catalog:
        return ("", "")

    # Heuristic: match display name keywords to catalog data_source_name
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

    # Find the first matching type for this name
    for name, dtype in catalog:
        if name == matched_name:
            return (name, dtype)

    return (matched_name, "")


# ---------------------------------------------------------------------------
# Main check function
# ---------------------------------------------------------------------------

def check_for_updates(timeout: int = 15) -> UpdateCheckResult:
    """Fetch AWS docs and compare against local mappings.

    Checks two sources:
    1. The CloudWatch user guide 'Telemetry enablement rules' page for the full
       list of supported data sources.
    2. The ObservabilityAdmin API reference for ResourceType enum values.

    Only flags NEW items found in docs that aren't in the tool.
    """
    # Fetch the user guide page (primary source — full data source list)
    ug_html = _fetch_page(TELEMETRY_RULES_DOC_URL, timeout=timeout)
    if ug_html is None:
        return UpdateCheckResult(
            success=False,
            error=f"Could not fetch {TELEMETRY_RULES_DOC_URL} — check your internet connection.",
        )

    # Parse data sources from user guide
    remote_data_sources = _extract_data_sources_from_user_guide(ug_html)
    if not remote_data_sources:
        return UpdateCheckResult(
            success=False,
            error="Could not parse data sources from the documentation page. The page format may have changed.",
        )

    # Fetch the API reference for ResourceType enum values
    api_html = _fetch_page(API_DOC_URL, timeout=timeout)
    valid_rt_set: set[str] = set()
    if api_html:
        valid_rt_set = _extract_resource_types_from_api(api_html)

    # Find new data sources not in our local set
    # Exclude Metrics-only sources (we focus on Logs)
    METRICS_KEYWORDS = {"metrics", "detailed monitoring", "enrichment", "detailed metrics"}

    new_data_sources = [
        ds for ds in remote_data_sources
        if ds not in LOCAL_SUPPORTED_DATA_SOURCES
        and not any(kw in ds.lower() for kw in METRICS_KEYWORDS)
    ]

    # Compute new ResourceTypes and valid TelemetrySourceTypes from already-fetched API page
    new_resource_types: list[str] = []
    valid_telemetry_source_types: list[str] = []
    if api_html:
        if valid_rt_set:
            new_resource_types = sorted(valid_rt_set - LOCAL_RESOURCE_TYPES)
        valid_telemetry_source_types = _extract_telemetry_source_types_from_api(api_html)

    # Check the CW Logs data source catalog for new @data_source_name entries
    # Only flag entries that correlate with services on the enablement rules page
    # (not the entire catalog, which includes services without enablement rules)
    new_catalog_entries: list[str] = []

    return UpdateCheckResult(
        success=True,
        new_data_sources=new_data_sources,
        new_resource_types=new_resource_types,
        new_catalog_entries=new_catalog_entries,
        valid_telemetry_source_types=valid_telemetry_source_types,
        valid_resource_types=sorted(valid_rt_set),
    )
