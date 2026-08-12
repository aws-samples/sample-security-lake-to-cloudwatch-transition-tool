"""Tests for GET /api/discover SSE endpoint.

Validates Requirements 2.1–2.11, 3.1, 3.2, 3.3, 3.4:
- SSE stream emits progress events for each of the 9 discovery steps
- Final event is type "complete" with full DiscoveryReport
- Failed steps emit status "error" but streaming continues
- SSE event schema: {type, step, completed, total, status, message?}
"""

from __future__ import annotations

import json
from typing import AsyncGenerator
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from sl2cw.discovery.models import DiscoveryReport
from sl2cw.discovery.runner import DiscoveryEvent
from sl2cw.server import create_app

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

TOTAL_STEPS = 9

STEP_NAMES = [
    "GetCallerIdentity",
    "ListDataLakes",
    "GetDataLakeSources",
    "GetDataLakeOrganizationConfiguration",
    "ListLogSources",
    "ListSubscribers",
    "ListAccounts",
    "ListOrganizationalUnitsForParent",
    "ListDataLakeExceptions",
]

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


def _make_progress_events(step_names: list[str] = STEP_NAMES) -> list[DiscoveryEvent]:
    """Build a list of DiscoveryEvent objects simulating a successful run."""
    events: list[DiscoveryEvent] = []
    for i, name in enumerate(step_names):
        # "before" event (completed = i)
        events.append(DiscoveryEvent(step=name, completed=i, total=TOTAL_STEPS, status="ok"))
        # "after" event (completed = i + 1)
        events.append(DiscoveryEvent(step=name, completed=i + 1, total=TOTAL_STEPS, status="ok"))
    # Final complete event
    events.append(
        DiscoveryEvent(
            step="complete",
            completed=TOTAL_STEPS,
            total=TOTAL_STEPS,
            status="ok",
            report=_MINIMAL_REPORT,
        )
    )
    return events


async def _async_gen_from_list(items: list) -> AsyncGenerator:
    for item in items:
        yield item


def _parse_sse_events(raw_text: str) -> list[dict]:
    """Parse raw SSE text into a list of JSON-decoded event data dicts."""
    events = []
    for line in raw_text.splitlines():
        line = line.strip()
        if line.startswith("data:"):
            payload = line[len("data:"):].strip()
            if payload:
                events.append(json.loads(payload))
    return events


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def client():
    app = create_app()
    return TestClient(app)


# ---------------------------------------------------------------------------
# Tests — happy path
# ---------------------------------------------------------------------------


def test_discover_returns_200(client):
    """GET /api/discover returns HTTP 200."""
    mock_events = _make_progress_events()

    async def _mock_run(region_override=None, profile=None):
        for e in mock_events:
            yield e

    with patch("sl2cw.server.run_discovery", side_effect=_mock_run):
        resp = client.get("/api/discover")

    assert resp.status_code == 200


def test_discover_content_type_is_event_stream(client):
    """GET /api/discover returns text/event-stream content type."""
    mock_events = _make_progress_events()

    async def _mock_run(region_override=None, profile=None):
        for e in mock_events:
            yield e

    with patch("sl2cw.server.run_discovery", side_effect=_mock_run):
        resp = client.get("/api/discover")

    assert "text/event-stream" in resp.headers.get("content-type", "")


def test_discover_emits_progress_events_for_all_steps(client):
    """All 9 step names appear in progress events."""
    mock_events = _make_progress_events()

    async def _mock_run(region_override=None, profile=None):
        for e in mock_events:
            yield e

    with patch("sl2cw.server.run_discovery", side_effect=_mock_run):
        resp = client.get("/api/discover")

    events = _parse_sse_events(resp.text)
    progress_events = [e for e in events if e.get("type") == "progress"]
    emitted_steps = {e["step"] for e in progress_events}

    for step in STEP_NAMES:
        assert step in emitted_steps, f"Step '{step}' not found in progress events"


def test_discover_final_event_is_complete_type(client):
    """The last SSE event has type 'complete'."""
    mock_events = _make_progress_events()

    async def _mock_run(region_override=None, profile=None):
        for e in mock_events:
            yield e

    with patch("sl2cw.server.run_discovery", side_effect=_mock_run):
        resp = client.get("/api/discover")

    events = _parse_sse_events(resp.text)
    assert events, "No SSE events received"
    assert events[-1]["type"] == "complete"


def test_discover_complete_event_contains_report(client):
    """The 'complete' event contains a 'report' key with DiscoveryReport fields."""
    mock_events = _make_progress_events()

    async def _mock_run(region_override=None, profile=None):
        for e in mock_events:
            yield e

    with patch("sl2cw.server.run_discovery", side_effect=_mock_run):
        resp = client.get("/api/discover")

    events = _parse_sse_events(resp.text)
    complete_event = next((e for e in events if e.get("type") == "complete"), None)
    assert complete_event is not None
    assert "report" in complete_event
    report = complete_event["report"]
    assert "account_id" in report
    assert "generated_at" in report
    assert "data_lakes" in report
    assert "sources" in report
    assert "subscribers" in report


def test_discover_progress_event_schema(client):
    """Progress events conform to the required schema."""
    mock_events = _make_progress_events()

    async def _mock_run(region_override=None, profile=None):
        for e in mock_events:
            yield e

    with patch("sl2cw.server.run_discovery", side_effect=_mock_run):
        resp = client.get("/api/discover")

    events = _parse_sse_events(resp.text)
    progress_events = [e for e in events if e.get("type") == "progress"]
    assert progress_events, "No progress events found"

    for evt in progress_events:
        assert "type" in evt
        assert "step" in evt
        assert "completed" in evt
        assert "total" in evt
        assert "status" in evt
        assert evt["total"] == TOTAL_STEPS
        assert evt["status"] in ("ok", "error")
        assert isinstance(evt["completed"], int)


def test_discover_completed_counts_increase(client):
    """The 'completed' counter in progress events is non-decreasing."""
    mock_events = _make_progress_events()

    async def _mock_run(region_override=None, profile=None):
        for e in mock_events:
            yield e

    with patch("sl2cw.server.run_discovery", side_effect=_mock_run):
        resp = client.get("/api/discover")

    events = _parse_sse_events(resp.text)
    progress_events = [e for e in events if e.get("type") == "progress"]
    counts = [e["completed"] for e in progress_events]
    for i in range(1, len(counts)):
        assert counts[i] >= counts[i - 1], "completed counter decreased"


def test_discover_complete_report_matches_expected(client):
    """The report in the complete event matches the DiscoveryReport emitted by runner."""
    mock_events = _make_progress_events()

    async def _mock_run(region_override=None, profile=None):
        for e in mock_events:
            yield e

    with patch("sl2cw.server.run_discovery", side_effect=_mock_run):
        resp = client.get("/api/discover")

    events = _parse_sse_events(resp.text)
    complete_event = next(e for e in events if e.get("type") == "complete")
    report = complete_event["report"]

    assert report["account_id"] == _MINIMAL_REPORT.account_id
    assert report["region"] == _MINIMAL_REPORT.region
    assert report["identity_arn"] == _MINIMAL_REPORT.identity_arn


# ---------------------------------------------------------------------------
# Tests — error handling
# ---------------------------------------------------------------------------


def test_discover_continues_after_step_error(client):
    """Failed steps emit status='error' but streaming continues to completion."""
    events_with_error: list[DiscoveryEvent] = []
    for i, name in enumerate(STEP_NAMES):
        events_with_error.append(
            DiscoveryEvent(step=name, completed=i, total=TOTAL_STEPS, status="ok")
        )
        # Step 2 (ListDataLakes) fails
        status = "error" if name == "ListDataLakes" else "ok"
        msg = "AccessDenied: Access denied" if name == "ListDataLakes" else None
        events_with_error.append(
            DiscoveryEvent(
                step=name, completed=i + 1, total=TOTAL_STEPS, status=status, message=msg
            )
        )
    events_with_error.append(
        DiscoveryEvent(
            step="complete",
            completed=TOTAL_STEPS,
            total=TOTAL_STEPS,
            status="ok",
            report=_MINIMAL_REPORT,
        )
    )

    async def _mock_run(region_override=None, profile=None):
        for e in events_with_error:
            yield e

    with patch("sl2cw.server.run_discovery", side_effect=_mock_run):
        resp = client.get("/api/discover")

    assert resp.status_code == 200
    events = _parse_sse_events(resp.text)

    # Should still end with complete event
    assert events[-1]["type"] == "complete"

    # Error step should have status=error and message
    error_events = [
        e for e in events
        if e.get("type") == "progress" and e.get("status") == "error"
    ]
    assert len(error_events) >= 1
    assert error_events[0]["message"] is not None


def test_discover_error_event_includes_message(client):
    """Error progress events include a non-empty 'message' field."""
    error_events_list: list[DiscoveryEvent] = [
        DiscoveryEvent(
            step="GetCallerIdentity",
            completed=0,
            total=TOTAL_STEPS,
            status="ok",
        ),
        DiscoveryEvent(
            step="GetCallerIdentity",
            completed=1,
            total=TOTAL_STEPS,
            status="error",
            message="InvalidClientTokenId: The security token is invalid",
        ),
        DiscoveryEvent(
            step="complete",
            completed=TOTAL_STEPS,
            total=TOTAL_STEPS,
            status="ok",
            report=_MINIMAL_REPORT,
        ),
    ]

    async def _mock_run(region_override=None, profile=None):
        for e in error_events_list:
            yield e

    with patch("sl2cw.server.run_discovery", side_effect=_mock_run):
        resp = client.get("/api/discover")

    events = _parse_sse_events(resp.text)
    error_evt = next(
        (e for e in events if e.get("type") == "progress" and e.get("status") == "error"),
        None,
    )
    assert error_evt is not None
    assert "message" in error_evt
    assert error_evt["message"]  # non-empty


def test_discover_no_message_field_on_ok_events(client):
    """Progress events with status='ok' do not include a 'message' field."""
    mock_events = _make_progress_events()

    async def _mock_run(region_override=None, profile=None):
        for e in mock_events:
            yield e

    with patch("sl2cw.server.run_discovery", side_effect=_mock_run):
        resp = client.get("/api/discover")

    events = _parse_sse_events(resp.text)
    ok_progress = [e for e in events if e.get("type") == "progress" and e.get("status") == "ok"]
    for evt in ok_progress:
        assert "message" not in evt, f"Unexpected 'message' in ok event: {evt}"


# ---------------------------------------------------------------------------
# Tests — region query parameter
# ---------------------------------------------------------------------------


def test_discover_passes_region_override_to_runner(client):
    """The 'region' query param is forwarded to run_discovery as region_override."""
    mock_events = _make_progress_events()
    captured_region = {}

    async def _mock_run(region_override=None, profile=None):
        captured_region["value"] = region_override
        for e in mock_events:
            yield e

    with patch("sl2cw.server.run_discovery", side_effect=_mock_run):
        client.get("/api/discover?region=eu-west-1")

    assert captured_region.get("value") == "eu-west-1"


def test_discover_region_defaults_to_none(client):
    """Without a 'region' query param, run_discovery is called with region_override=None."""
    mock_events = _make_progress_events()
    captured_region = {}

    async def _mock_run(region_override=None, profile=None):
        captured_region["value"] = region_override
        for e in mock_events:
            yield e

    with patch("sl2cw.server.run_discovery", side_effect=_mock_run):
        client.get("/api/discover")

    assert captured_region.get("value") is None
