"""Unit tests for POST /api/generate endpoint.

Validates Requirements 9.1–9.6:
- Accepts GenerationPlan JSON body
- Selects generator based on iac_format
- Returns file metadata (filename, deployment_order) — no content
- Stores full IaCFile list in server state for export
- Returns HTTP 500 on error
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from sl2cw.planning.models import (
    IaCFormat,
    GenerationPlan,
    OCSFVersion,
    PlanOptions,
)
from sl2cw.server import _state, create_app

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _minimal_plan(fmt: IaCFormat = IaCFormat.CLOUDFORMATION, ocsf: OCSFVersion | None = None) -> dict:
    return {
        "generated_at": "2024-01-15T10:30:00+00:00",
        "options": {
            "iac_format": fmt.value,
            "ocsf_version": ocsf.value if ocsf else None,
            "region_override": None,
        },
        "source_mappings": [],
        "retention_mappings": [],
        "encryption_mappings": [],
        "subscriber_mappings": [],
        "warnings": [],
        "prerequisites": [],
    }


@pytest.fixture()
def client():
    app = create_app()
    return TestClient(app)


@pytest.fixture(autouse=True)
def reset_state():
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


def test_generate_returns_200_with_cloudformation(client):
    """POST /api/generate returns 200 for CloudFormation format."""
    resp = client.post("/api/generate", json=_minimal_plan(IaCFormat.CLOUDFORMATION))
    assert resp.status_code == 200


def test_generate_returns_200_with_cdk(client):
    """POST /api/generate returns 200 for CDK format."""
    resp = client.post("/api/generate", json=_minimal_plan(IaCFormat.CDK))
    assert resp.status_code == 200


def test_generate_returns_200_with_terraform(client):
    """POST /api/generate returns 200 for Terraform format."""
    resp = client.post("/api/generate", json=_minimal_plan(IaCFormat.TERRAFORM))
    assert resp.status_code == 200


def test_generate_response_is_list(client):
    """POST /api/generate returns a JSON list."""
    resp = client.post("/api/generate", json=_minimal_plan())
    assert isinstance(resp.json(), list)


def test_generate_metadata_has_filename_and_deployment_order(client):
    """Each item in the response has filename and deployment_order fields."""
    resp = client.post("/api/generate", json=_minimal_plan())
    assert resp.status_code == 200
    for item in resp.json():
        assert "filename" in item
        assert "deployment_order" in item


def test_generate_response_omits_content(client):
    """Response items must NOT include the content field."""
    resp = client.post("/api/generate", json=_minimal_plan())
    assert resp.status_code == 200
    for item in resp.json():
        assert "content" not in item


def test_generate_stores_iac_files_in_state(client):
    """Full IaCFile list (with content) is stored in server state after generate."""
    assert _state["iac_files"] is None
    resp = client.post("/api/generate", json=_minimal_plan())
    assert resp.status_code == 200
    assert _state["iac_files"] is not None
    assert len(_state["iac_files"]) > 0
    # Stored files must have content
    for f in _state["iac_files"]:
        assert f.content  # non-empty


def test_generate_stores_generation_plan_in_state(client):
    """Generation plan is stored in server state after generate."""
    resp = client.post("/api/generate", json=_minimal_plan())
    assert resp.status_code == 200
    assert _state["generation_plan"] is not None


def test_generate_cloudformation_produces_yaml_filenames(client):
    """CloudFormation generator produces .yaml filenames."""
    resp = client.post("/api/generate", json=_minimal_plan(IaCFormat.CLOUDFORMATION))
    assert resp.status_code == 200
    for item in resp.json():
        assert item["filename"].endswith(".yaml"), f"Expected .yaml, got {item['filename']}"


def test_generate_cdk_produces_ts_filenames(client):
    """CDK generator produces .ts filenames."""
    resp = client.post("/api/generate", json=_minimal_plan(IaCFormat.CDK))
    assert resp.status_code == 200
    for item in resp.json():
        assert item["filename"].endswith(".ts"), f"Expected .ts, got {item['filename']}"


def test_generate_terraform_produces_tf_filenames(client):
    """Terraform generator produces .tf filenames."""
    resp = client.post("/api/generate", json=_minimal_plan(IaCFormat.TERRAFORM))
    assert resp.status_code == 200
    for item in resp.json():
        assert item["filename"].endswith(".tf"), f"Expected .tf, got {item['filename']}"


def test_generate_deployment_order_values_in_range(client):
    """All deployment_order values are in [1, 7]."""
    resp = client.post("/api/generate", json=_minimal_plan())
    assert resp.status_code == 200
    for item in resp.json():
        assert 1 <= item["deployment_order"] <= 7


def test_generate_no_duplicate_deployment_orders(client):
    """No two files share the same deployment_order."""
    resp = client.post("/api/generate", json=_minimal_plan())
    assert resp.status_code == 200
    orders = [item["deployment_order"] for item in resp.json()]
    assert len(orders) == len(set(orders)), "Duplicate deployment_order values found"


def test_generate_without_ocsf_excludes_slot3(client):
    """When ocsf_version is None, no file with deployment_order 3 is returned."""
    resp = client.post("/api/generate", json=_minimal_plan(ocsf=None))
    assert resp.status_code == 200
    orders = [item["deployment_order"] for item in resp.json()]
    assert 3 not in orders


def test_generate_with_ocsf_includes_slot3(client):
    """When ocsf_version is set and sources exist, a file with deployment_order 3 is returned."""
    plan = _minimal_plan(ocsf=OCSFVersion.V1_5)
    plan["source_mappings"] = [{
        "source_name": "VPC_FLOW",
        "source_version": "2.0",
        "account_id": "123456789012",
        "region": "us-east-1",
        "log_group_name": "/aws/vpc/flow-logs",
        "telemetry_config": {"service": "ec2", "enable_flow_logs": True},
        "centralization_rule": {},
    }]
    resp = client.post("/api/generate", json=plan)
    assert resp.status_code == 200
    orders = [item["deployment_order"] for item in resp.json()]
    assert 3 in orders


def test_generate_returns_500_on_invalid_body(client):
    """POST /api/generate returns 422 or 500 for malformed body."""
    resp = client.post("/api/generate", json={"invalid": "data"})
    assert resp.status_code in (422, 500)
