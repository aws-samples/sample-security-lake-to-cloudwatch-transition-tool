"""Unit tests for GET /api/export endpoint.

Validates Requirements 10.1, 10.2, 10.3:
- ZIP archive contains all required files
- Filename follows sl2cw-output-{timestamp}.zip pattern
- Response has correct media type and Content-Disposition header
"""

from __future__ import annotations

import io
import re
import zipfile

import pytest
from fastapi.testclient import TestClient

from sl2cw.discovery.models import DiscoveryReport
from sl2cw.planning.models import (
    EncryptionMapping,
    IaCFile,
    IaCFormat,
    GenerationPlan,
    PlanWarning,
    OCSFVersion,
    PlanOptions,
    RetentionMapping,
    SourceMapping,
    SubscriberMapping,
)
from sl2cw.server import _state, create_app

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

_MINIMAL_PLAN = GenerationPlan(
    generated_at="2024-01-15T10:30:00+00:00",
    options=PlanOptions(iac_format=IaCFormat.CLOUDFORMATION),
    source_mappings=[],
    retention_mappings=[],
    encryption_mappings=[],
    subscriber_mappings=[],
)

_MINIMAL_REPORT = DiscoveryReport(
    generated_at="2024-01-15T10:00:00+00:00",
    account_id="123456789012",
    identity_arn="arn:aws:iam::123456789012:user/test",
    region="us-east-1",
    data_lakes=[],
    sources=[],
    subscribers=[],
    org_accounts=[],
    org_units=[],
)

_MINIMAL_IAC_FILES = [
    IaCFile(filename="01-prerequisites.yaml", content="# prereqs\n", deployment_order=1),
    IaCFile(filename="02-telemetry-enablement.yaml", content="# telemetry\n", deployment_order=2),
]


@pytest.fixture()
def client():
    """Return a TestClient with a fresh app instance."""
    app = create_app()
    return TestClient(app)


@pytest.fixture(autouse=True)
def reset_state():
    """Reset in-memory state before each test."""
    _state["discovery_report"] = None
    _state["generation_plan"] = None
    _state["iac_files"] = None
    yield
    _state["discovery_report"] = None
    _state["generation_plan"] = None
    _state["iac_files"] = None


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_export_returns_409_when_no_state(client):
    """GET /api/export returns 409 when plan/iac_files not yet generated."""
    resp = client.get("/api/export")
    assert resp.status_code == 409


def test_export_returns_409_when_only_plan_stored(client):
    """GET /api/export returns 409 when plan is stored but iac_files are not."""
    _state["generation_plan"] = _MINIMAL_PLAN
    resp = client.get("/api/export")
    assert resp.status_code == 409


def test_export_returns_zip_bytes(client):
    """GET /api/export returns valid ZIP bytes when state is populated."""
    _state["generation_plan"] = _MINIMAL_PLAN
    _state["discovery_report"] = _MINIMAL_REPORT
    _state["iac_files"] = _MINIMAL_IAC_FILES

    resp = client.get("/api/export")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/zip"

    # Verify the response body is a valid ZIP
    buf = io.BytesIO(resp.content)
    assert zipfile.is_zipfile(buf)


def test_export_content_disposition_header(client):
    """Content-Disposition header follows the required filename pattern."""
    _state["generation_plan"] = _MINIMAL_PLAN
    _state["discovery_report"] = _MINIMAL_REPORT
    _state["iac_files"] = _MINIMAL_IAC_FILES

    resp = client.get("/api/export")
    assert resp.status_code == 200

    disposition = resp.headers.get("content-disposition", "")
    assert disposition.startswith("attachment; filename=sl2cw-output-")
    # Filename must end with .zip
    assert disposition.endswith(".zip")


def test_export_zip_contains_required_files(client):
    """ZIP archive always contains README.md, discovery-report.json, plan.json."""
    _state["generation_plan"] = _MINIMAL_PLAN
    _state["discovery_report"] = _MINIMAL_REPORT
    _state["iac_files"] = _MINIMAL_IAC_FILES

    resp = client.get("/api/export")
    assert resp.status_code == 200

    buf = io.BytesIO(resp.content)
    with zipfile.ZipFile(buf) as zf:
        names = zf.namelist()

    assert "README.md" in names
    assert "discovery-report.json" in names
    assert "plan.json" in names
    assert "01-prerequisites.yaml" in names
    assert "02-telemetry-enablement.yaml" in names


def test_export_works_without_discovery_report(client):
    """GET /api/export succeeds even when discovery_report was never stored."""
    _state["generation_plan"] = _MINIMAL_PLAN
    _state["iac_files"] = _MINIMAL_IAC_FILES
    # discovery_report intentionally left as None

    resp = client.get("/api/export")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/zip"


def test_export_filename_timestamp_format(client):
    """The filename in Content-Disposition uses ISO 8601 with colons replaced by dashes."""
    _state["generation_plan"] = _MINIMAL_PLAN
    _state["discovery_report"] = _MINIMAL_REPORT
    _state["iac_files"] = _MINIMAL_IAC_FILES

    resp = client.get("/api/export")
    disposition = resp.headers.get("content-disposition", "")
    # Extract filename value
    match = re.search(r"filename=(sl2cw-output-.+\.zip)", disposition)
    assert match, f"Unexpected Content-Disposition: {disposition}"
    filename = match.group(1)
    # Colons must not appear in the filename (filesystem safety)
    assert ":" not in filename
