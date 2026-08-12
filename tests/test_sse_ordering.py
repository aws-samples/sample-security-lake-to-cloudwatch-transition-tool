"""Integration tests for SSE event stream ordering on GET /api/discover.

Validates Requirements 3.1, 3.2, 3.3:
- All 9 progress events are emitted in the correct order before the `complete` event
- The `complete` event is the last event in the stream
- The `completed` counter is non-decreasing across all progress events
- Each progress event has the required fields: type, step, completed, total, status
- The `complete` event contains a `report` key with a valid DiscoveryReport structure
"""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from sl2cw.discovery.models import DiscoveryReport
from sl2cw.discovery.runner import DiscoveryEvent
from sl2cw.server import create_app

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

TOTAL_STEPS = 9

# The 9 API call groups in the required order (one progress event per group)
ORDERED_STEP_NAMES = [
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

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_one_event_per_step(step_names: list[str] = ORDERED_STEP_NAMES) -> list[DiscoveryEvent]:
    """Build exactly one DiscoveryEvent per step (completed = step index + 1),
    followed by a single complete event.  This mirrors the 'after' event that
    the real runner emits once a step finishes successfully.
    """
    events: list[DiscoveryEvent] = []
    for i, name in enumerate(step_names):
        events.append(
            DiscoveryEvent(
                step=name,
                completed=i + 1,
                total=TOTAL_STEPS,
                status="ok",
            )
        )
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


@pytest.fixture()
def sse_events(client):
    """Fixture that returns the parsed SSE events from a single /api/discover call."""
    mock_events = _make_one_event_per_step()

    async def _mock_run(region_override=None, profile=None):
        for e in mock_events:
            yield e

    with patch("sl2cw.server.run_discovery", side_effect=_mock_run):
        resp = client.get("/api/discover")

    assert resp.status_code == 200
    return _parse_sse_events(resp.text)


# ---------------------------------------------------------------------------
# Assertion 1: All 9 step names appear in progress events in the correct order
# Validates: Requirements 3.1, 3.2
# ---------------------------------------------------------------------------


def test_all_9_step_names_present_in_progress_events(sse_events):
    """All 9 step names appear in the progress events.

    Validates: Requirements 3.1, 3.2
    """
    progress_events = [e for e in sse_events if e.get("type") == "progress"]
    emitted_steps = [e["step"] for e in progress_events]

    for step in ORDERED_STEP_NAMES:
        assert step in emitted_steps, f"Step '{step}' not found in progress events"


def test_progress_events_emitted_in_correct_order(sse_events):
    """The 9 progress events appear in the exact required order.

    Validates: Requirements 3.1, 3.2
    """
    progress_events = [e for e in sse_events if e.get("type") == "progress"]
    emitted_steps = [e["step"] for e in progress_events]

    # The emitted steps must contain ORDERED_STEP_NAMES as a subsequence in order
    order_idx = 0
    for step in emitted_steps:
        if order_idx < len(ORDERED_STEP_NAMES) and step == ORDERED_STEP_NAMES[order_idx]:
            order_idx += 1

    assert order_idx == len(ORDERED_STEP_NAMES), (
        f"Steps not emitted in required order. "
        f"Expected order: {ORDERED_STEP_NAMES}, got: {emitted_steps}"
    )


# ---------------------------------------------------------------------------
# Assertion 2: The `complete` event is the last event in the stream
# Validates: Requirements 3.2
# ---------------------------------------------------------------------------


def test_complete_event_is_last(sse_events):
    """The `complete` event is the final event in the SSE stream.

    Validates: Requirements 3.2
    """
    assert sse_events, "No SSE events received"
    assert sse_events[-1]["type"] == "complete", (
        f"Last event type was '{sse_events[-1]['type']}', expected 'complete'"
    )


def test_no_events_after_complete(sse_events):
    """No progress events appear after the `complete` event.

    Validates: Requirements 3.2
    """
    complete_indices = [i for i, e in enumerate(sse_events) if e.get("type") == "complete"]
    assert complete_indices, "No complete event found"

    last_complete_idx = complete_indices[-1]
    events_after = sse_events[last_complete_idx + 1:]
    assert not events_after, f"Found {len(events_after)} event(s) after the complete event"


def test_all_9_progress_events_precede_complete(sse_events):
    """All 9 progress events appear before the `complete` event.

    Validates: Requirements 3.1, 3.2
    """
    complete_idx = next(
        (i for i, e in enumerate(sse_events) if e.get("type") == "complete"), None
    )
    assert complete_idx is not None, "No complete event found"

    progress_before_complete = [
        e for e in sse_events[:complete_idx] if e.get("type") == "progress"
    ]
    emitted_steps = {e["step"] for e in progress_before_complete}

    for step in ORDERED_STEP_NAMES:
        assert step in emitted_steps, (
            f"Step '{step}' did not appear before the complete event"
        )


# ---------------------------------------------------------------------------
# Assertion 3: `completed` counter is non-decreasing across all progress events
# Validates: Requirements 3.1
# ---------------------------------------------------------------------------


def test_completed_counter_is_non_decreasing(sse_events):
    """The `completed` counter in progress events is non-decreasing.

    Validates: Requirements 3.1
    """
    progress_events = [e for e in sse_events if e.get("type") == "progress"]
    assert progress_events, "No progress events found"

    counts = [e["completed"] for e in progress_events]
    for i in range(1, len(counts)):
        assert counts[i] >= counts[i - 1], (
            f"completed counter decreased from {counts[i-1]} to {counts[i]} "
            f"at step index {i}"
        )


def test_completed_counter_starts_at_or_above_zero(sse_events):
    """The first progress event has a non-negative `completed` value.

    Validates: Requirements 3.1
    """
    progress_events = [e for e in sse_events if e.get("type") == "progress"]
    assert progress_events, "No progress events found"
    assert progress_events[0]["completed"] >= 0


# ---------------------------------------------------------------------------
# Assertion 4: Each progress event has the required fields
# Validates: Requirements 3.1, 3.2
# ---------------------------------------------------------------------------


def test_progress_events_have_required_fields(sse_events):
    """Every progress event contains type, step, completed, total, status.

    Validates: Requirements 3.1, 3.2
    """
    progress_events = [e for e in sse_events if e.get("type") == "progress"]
    assert progress_events, "No progress events found"

    required_fields = {"type", "step", "completed", "total", "status"}
    for evt in progress_events:
        missing = required_fields - evt.keys()
        assert not missing, (
            f"Progress event for step '{evt.get('step')}' is missing fields: {missing}"
        )


def test_progress_events_total_equals_9(sse_events):
    """Every progress event reports total == 9.

    Validates: Requirements 3.1
    """
    progress_events = [e for e in sse_events if e.get("type") == "progress"]
    for evt in progress_events:
        assert evt["total"] == TOTAL_STEPS, (
            f"Expected total=9, got {evt['total']} for step '{evt['step']}'"
        )


def test_progress_events_status_is_valid(sse_events):
    """Every progress event has status 'ok' or 'error'.

    Validates: Requirements 3.2, 3.3
    """
    progress_events = [e for e in sse_events if e.get("type") == "progress"]
    for evt in progress_events:
        assert evt["status"] in ("ok", "error"), (
            f"Unexpected status '{evt['status']}' for step '{evt['step']}'"
        )


def test_progress_events_completed_is_integer(sse_events):
    """The `completed` field in every progress event is an integer.

    Validates: Requirements 3.1
    """
    progress_events = [e for e in sse_events if e.get("type") == "progress"]
    for evt in progress_events:
        assert isinstance(evt["completed"], int), (
            f"completed field is not an int for step '{evt['step']}': {evt['completed']!r}"
        )


# ---------------------------------------------------------------------------
# Assertion 5: The `complete` event contains a `report` key with a valid
#              DiscoveryReport structure
# Validates: Requirements 3.2
# ---------------------------------------------------------------------------


def test_complete_event_contains_report_key(sse_events):
    """The `complete` event contains a `report` key.

    Validates: Requirements 3.2
    """
    complete_event = next((e for e in sse_events if e.get("type") == "complete"), None)
    assert complete_event is not None, "No complete event found"
    assert "report" in complete_event, "complete event is missing 'report' key"


def test_complete_event_report_has_discovery_report_fields(sse_events):
    """The report in the `complete` event has all required DiscoveryReport fields.

    Validates: Requirements 3.2
    """
    complete_event = next((e for e in sse_events if e.get("type") == "complete"), None)
    assert complete_event is not None
    report = complete_event["report"]

    required_report_fields = {
        "account_id",
        "generated_at",
        "identity_arn",
        "region",
        "data_lakes",
        "sources",
        "subscribers",
        "org_accounts",
        "org_units",
    }
    missing = required_report_fields - report.keys()
    assert not missing, f"DiscoveryReport is missing fields: {missing}"


def test_complete_event_report_is_valid_discovery_report(sse_events):
    """The report in the `complete` event can be deserialized into a DiscoveryReport.

    Validates: Requirements 3.2
    """
    complete_event = next((e for e in sse_events if e.get("type") == "complete"), None)
    assert complete_event is not None
    report_dict = complete_event["report"]

    # Should not raise
    report = DiscoveryReport.model_validate(report_dict)
    assert report.account_id == _MINIMAL_REPORT.account_id
    assert report.region == _MINIMAL_REPORT.region
    assert report.identity_arn == _MINIMAL_REPORT.identity_arn


# ---------------------------------------------------------------------------
# Error path: failed steps emit status='error' but stream still completes
# Validates: Requirements 3.3
# ---------------------------------------------------------------------------


def test_failed_step_emits_error_status_stream_still_completes(client):
    """A failed step emits status='error' but the stream still ends with complete.

    Validates: Requirements 3.3
    """
    events_with_error: list[DiscoveryEvent] = []
    for i, name in enumerate(ORDERED_STEP_NAMES):
        status = "error" if name == "ListDataLakes" else "ok"
        msg = "AccessDenied: Access denied" if name == "ListDataLakes" else None
        events_with_error.append(
            DiscoveryEvent(
                step=name,
                completed=i + 1,
                total=TOTAL_STEPS,
                status=status,
                message=msg,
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

    # Stream ends with complete
    assert events[-1]["type"] == "complete"

    # The failed step has status=error
    error_events = [
        e for e in events
        if e.get("type") == "progress" and e.get("status") == "error"
    ]
    assert len(error_events) == 1
    assert error_events[0]["step"] == "ListDataLakes"
    assert error_events[0]["message"] is not None

    # All 9 steps still appear
    progress_events = [e for e in events if e.get("type") == "progress"]
    emitted_steps = {e["step"] for e in progress_events}
    for step in ORDERED_STEP_NAMES:
        assert step in emitted_steps


def test_failed_step_error_event_includes_message(client):
    """A failed step's progress event includes a non-empty `message` field.

    Validates: Requirements 3.3
    """
    error_events_list: list[DiscoveryEvent] = [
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
