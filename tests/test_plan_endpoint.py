"""Unit tests for POST /api/plan endpoint.

Validates Requirements 4.1–4.5:
- Accepts PlanOptions + DiscoveryReport, returns GenerationPlan JSON
- Calls build_plan and stores report/plan in server state
- Returns HTTP 500 with error message on PlanningError
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from sl2cw.discovery.models import (
    DataLakeRegion,
    DataLakeSource,
    DiscoveryReport,
    EncryptionConfig,
    EncryptionType,
    LifecycleConfig,
    ReplicationConfig,
    SourceStatus,
    Subscriber,
    SubscriberAccessType,
)
from sl2cw.planning.models import IaCFormat, GenerationPlan, PlanOptions
from sl2cw.server import _state, create_app

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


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

_MINIMAL_OPTIONS = PlanOptions(iac_format=IaCFormat.CLOUDFORMATION)


def _make_request_body(report: DiscoveryReport = _MINIMAL_REPORT, options: PlanOptions = _MINIMAL_OPTIONS) -> dict:
    import json
    return {
        "report": json.loads(report.model_dump_json()),
        "options": json.loads(options.model_dump_json()),
    }


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_plan_returns_200_with_generation_plan(client):
    """POST /api/plan returns 200 and a valid GenerationPlan JSON body."""
    resp = client.post("/api/plan", json=_make_request_body())
    assert resp.status_code == 200
    data = resp.json()
    # GenerationPlan required fields
    assert "generated_at" in data
    assert "options" in data
    assert "source_mappings" in data
    assert "retention_mappings" in data
    assert "encryption_mappings" in data
    assert "subscriber_mappings" in data
    assert "warnings" in data
    assert "prerequisites" in data


def test_plan_response_is_valid_generation_plan(client):
    """Response body can be deserialized into a GenerationPlan model."""
    resp = client.post("/api/plan", json=_make_request_body())
    assert resp.status_code == 200
    plan = GenerationPlan.model_validate(resp.json())
    assert isinstance(plan, GenerationPlan)


def test_plan_stores_report_in_state(client):
    """POST /api/plan stores the DiscoveryReport in server state."""
    assert _state["discovery_report"] is None
    client.post("/api/plan", json=_make_request_body())
    assert _state["discovery_report"] is not None
    assert _state["discovery_report"].account_id == "123456789012"


def test_plan_stores_generation_plan_in_state(client):
    """POST /api/plan stores the GenerationPlan in server state."""
    assert _state["generation_plan"] is None
    client.post("/api/plan", json=_make_request_body())
    assert _state["generation_plan"] is not None
    assert isinstance(_state["generation_plan"], GenerationPlan)


def test_plan_resets_iac_files_in_state(client):
    """POST /api/plan resets iac_files to None (stale files from prior generate call)."""
    from sl2cw.planning.models import IaCFile
    _state["iac_files"] = [IaCFile(filename="old.yaml", content="x", deployment_order=1)]
    client.post("/api/plan", json=_make_request_body())
    assert _state["iac_files"] is None


def test_plan_maps_sources(client):
    """POST /api/plan maps DataLakeSources to SourceMappings (Req 4.1)."""
    report = DiscoveryReport(
        generated_at="2024-01-15T10:00:00+00:00",
        account_id="123456789012",
        identity_arn="arn:aws:iam::123456789012:user/test",
        region="us-east-1",
        data_lakes=[],
        sources=[
            DataLakeSource(
                source_name="ROUTE53",
                source_version="2.0",
                account_id="123456789012",
                region="us-east-1",
                status=SourceStatus.ACTIVE,
            )
        ],
        subscribers=[],
        org_accounts=[],
        org_units=[],
    )
    resp = client.post("/api/plan", json=_make_request_body(report=report))
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["source_mappings"]) == 1
    assert data["source_mappings"][0]["source_name"] == "ROUTE53"
    assert data["source_mappings"][0]["log_group_name"] == "/aws/route53/queryresolver"


def test_plan_maps_retention(client):
    """POST /api/plan maps data lake lifecycle to RetentionMappings (Req 4.4, 5.x)."""
    report = DiscoveryReport(
        generated_at="2024-01-15T10:00:00+00:00",
        account_id="123456789012",
        identity_arn="arn:aws:iam::123456789012:user/test",
        region="us-east-1",
        data_lakes=[
            DataLakeRegion(
                region="us-east-1",
                s3_bucket_arn="arn:aws:s3:::my-bucket",
                encryption=EncryptionConfig(type=EncryptionType.S3_MANAGED_KEY),
                lifecycle=LifecycleConfig(expiration_days=90),
                replication=ReplicationConfig(),
            )
        ],
        sources=[],
        subscribers=[],
        org_accounts=[],
        org_units=[],
    )
    resp = client.post("/api/plan", json=_make_request_body(report=report))
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["retention_mappings"]) == 1
    assert data["retention_mappings"][0]["original_days"] == 90
    assert data["retention_mappings"][0]["mapped_days"] == 90


def test_plan_includes_prerequisites(client):
    """POST /api/plan includes prerequisites checklist in response (Req 4.5)."""
    resp = client.post("/api/plan", json=_make_request_body())
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["prerequisites"]) > 0
    # Should mention IAM permissions
    prereqs_text = " ".join(data["prerequisites"])
    assert "sts:GetCallerIdentity" in prereqs_text


def test_plan_returns_500_on_planning_error(client, monkeypatch):
    """POST /api/plan returns HTTP 500 when build_plan raises an exception."""
    import sl2cw.server as server_module

    def bad_build_plan(report, options):
        raise ValueError("Simulated planning failure")

    monkeypatch.setattr(server_module, "build_plan", bad_build_plan)

    resp = client.post("/api/plan", json=_make_request_body())
    assert resp.status_code == 500
    assert "Simulated planning failure" in resp.json()["error"]


def test_plan_returns_422_on_invalid_body(client):
    """POST /api/plan returns 422 when request body is malformed."""
    resp = client.post("/api/plan", json={"invalid": "data"})
    assert resp.status_code == 422


def test_plan_with_cdk_format(client):
    """POST /api/plan accepts CDK format option and reflects it in the response."""
    options = PlanOptions(iac_format=IaCFormat.CDK)
    resp = client.post("/api/plan", json=_make_request_body(options=options))
    assert resp.status_code == 200
    data = resp.json()
    assert data["options"]["iac_format"] == "cdk"


def test_plan_with_subscriber(client):
    """POST /api/plan maps subscribers to SubscriberMappings (Req 4.4, 7.x)."""
    report = DiscoveryReport(
        generated_at="2024-01-15T10:00:00+00:00",
        account_id="123456789012",
        identity_arn="arn:aws:iam::123456789012:user/test",
        region="us-east-1",
        data_lakes=[],
        sources=[],
        subscribers=[
            Subscriber(
                subscriber_id="sub-001",
                subscriber_name="MySubscriber",
                principal="987654321098",
                access_type=SubscriberAccessType.S3,
                source_types=["ROUTE53"],
                region="us-east-1",
            )
        ],
        org_accounts=[],
        org_units=[],
    )
    resp = client.post("/api/plan", json=_make_request_body(report=report))
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["subscriber_mappings"]) == 1
    assert data["subscriber_mappings"][0]["subscriber_name"] == "MySubscriber"
    assert data["subscriber_mappings"][0]["delivery_mechanism"] == "KINESIS_STREAMS"
