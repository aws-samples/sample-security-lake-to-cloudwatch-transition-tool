"""Property 5: Discovery Fault Tolerance

**Validates: Requirements 2.9**

For any non-empty subset of the nine discovery API call groups that are
configured to fail with AccessDenied, the discovery runner SHALL still
complete (not raise an unhandled exception), SHALL return a DiscoveryReport
with partial results, and SHALL include a DiscoveryWarning entry for each
failed API call naming the specific operation that failed.
"""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock, patch

import botocore.exceptions
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from sl2cw.discovery.models import DiscoveryReport
from sl2cw.discovery.runner import run_discovery

# The nine API call names used in discovery
API_CALL_NAMES = [
    "sts:GetCallerIdentity",
    "securitylake:ListDataLakes",
    "securitylake:GetDataLakeSources",
    "securitylake:GetDataLakeOrganizationConfiguration",
    "securitylake:ListLogSources",
    "securitylake:ListSubscribers",
    "organizations:ListAccounts",
    "organizations:ListOrganizationalUnitsForParent",
    "securitylake:ListDataLakeExceptions",
]


def _make_access_denied(operation: str) -> botocore.exceptions.ClientError:
    return botocore.exceptions.ClientError(
        {"Error": {"Code": "AccessDeniedException", "Message": f"Access denied for {operation}"}},
        operation,
    )


def _build_mock_session(failing_calls: set[str]) -> MagicMock:
    """Return a mock boto3 Session whose clients raise AccessDenied for the specified calls."""

    def make_client(service_name: str) -> MagicMock:
        client = MagicMock()

        # Map service+method to the API call name used in runner.py
        call_map = {
            # STS
            ("sts", "get_caller_identity"): "sts:GetCallerIdentity",
            # Security Lake
            ("securitylake", "list_data_lakes"): "securitylake:ListDataLakes",
            ("securitylake", "get_data_lake_sources"): "securitylake:GetDataLakeSources",
            ("securitylake", "get_data_lake_organization_configuration"): "securitylake:GetDataLakeOrganizationConfiguration",
            # Organizations
            ("organizations", "list_roots"): "organizations:ListOrganizationalUnitsForParent",
        }

        # Paginated calls go through get_paginator
        paginated_map = {
            ("securitylake", "list_log_sources"): "securitylake:ListLogSources",
            ("securitylake", "list_subscribers"): "securitylake:ListSubscribers",
            ("securitylake", "list_data_lake_exceptions"): "securitylake:ListDataLakeExceptions",
            ("organizations", "list_accounts"): "organizations:ListAccounts",
            ("organizations", "list_organizational_units_for_parent"): "organizations:ListOrganizationalUnitsForParent",
        }

        for (svc, method), api_call in call_map.items():
            if svc == service_name:
                if api_call in failing_calls:
                    getattr(client, method).side_effect = _make_access_denied(api_call)
                else:
                    # Return sensible empty defaults
                    if method == "get_caller_identity":
                        getattr(client, method).return_value = {
                            "Account": "123456789012",
                            "Arn": "arn:aws:iam::123456789012:user/test",
                            "UserId": "AIDATEST",
                        }
                    elif method == "list_data_lakes":
                        getattr(client, method).return_value = {"dataLakes": []}
                    elif method == "get_data_lake_sources":
                        getattr(client, method).return_value = {"dataLakeSources": []}
                    elif method == "get_data_lake_organization_configuration":
                        getattr(client, method).return_value = {"autoEnableNewAccount": {}}
                    elif method == "list_roots":
                        getattr(client, method).return_value = {"Roots": []}

        def get_paginator(operation_name: str) -> MagicMock:
            for (svc, method), api_call in paginated_map.items():
                if svc == service_name and method == operation_name:
                    paginator = MagicMock()
                    if api_call in failing_calls:
                        paginator.paginate.side_effect = _make_access_denied(api_call)
                    else:
                        paginator.paginate.return_value = []
                    return paginator
            # Default: empty paginator
            paginator = MagicMock()
            paginator.paginate.return_value = []
            return paginator

        client.get_paginator.side_effect = get_paginator
        return client

    session = MagicMock()
    session.region_name = "us-east-1"
    session.client.side_effect = make_client
    return session


async def _collect_events(failing_calls: set[str]) -> list:
    """Run discovery with the given failing calls and collect all events."""
    mock_session = _build_mock_session(failing_calls)
    with patch("sl2cw.discovery.runner.get_session", return_value=mock_session):
        with patch("sl2cw.discovery.runner.get_client", side_effect=lambda svc, sess: sess.client(svc)):
            events = []
            async for event in run_discovery():
                events.append(event)
            return events


@given(st.sets(st.sampled_from(API_CALL_NAMES), min_size=1))
@settings(max_examples=50)
def test_discovery_fault_tolerance(failing_calls: set[str]):
    """Property 5: Discovery completes without unhandled exceptions for any subset of failing API calls.

    **Validates: Requirements 2.9**
    """
    events = asyncio.run(_collect_events(failing_calls))

    # Assert: no unhandled exception (we got here, so none was raised)
    assert len(events) > 0, "Expected at least one event"

    # Assert: the final event has a report that is a DiscoveryReport instance
    final_event = events[-1]
    assert final_event.report is not None, "Final event must have a report"
    assert isinstance(final_event.report, DiscoveryReport), (
        f"Expected DiscoveryReport, got {type(final_event.report)}"
    )

    # Assert: report.warnings contains at least one entry per failed API call
    warning_api_calls = {w.api_call for w in final_event.report.warnings}
    for failed_call in failing_calls:
        assert failed_call in warning_api_calls, (
            f"Expected warning for failed API call '{failed_call}', "
            f"but only found warnings for: {warning_api_calls}"
        )
