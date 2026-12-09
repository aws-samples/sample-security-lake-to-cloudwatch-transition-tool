"""Integration test for full discovery pipeline with moto mocks.

Task 11.1 — Validates: Requirements 2.1–2.11

Uses moto to mock `sts` and `organizations`, and `unittest.mock.patch` for
`securitylake` calls (moto's securitylake support is limited).
"""

from __future__ import annotations

import asyncio
import datetime
from unittest.mock import MagicMock, patch

import boto3
import pytest
from moto import mock_aws

from sl2cw.discovery.models import DiscoveryReport
from sl2cw.discovery.runner import run_discovery


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _iso8601(s: str) -> bool:
    """Return True if *s* is a parseable ISO 8601 datetime string."""
    try:
        datetime.datetime.fromisoformat(s)
        return True
    except (ValueError, TypeError):
        return False


# ---------------------------------------------------------------------------
# Moto fixtures
# ---------------------------------------------------------------------------

def _setup_org(org_client):
    """Create a minimal AWS Organization with one account and one OU."""
    org_client.create_organization(FeatureSet="ALL")
    # The management account is created automatically; add a member account
    # via invite is not supported in moto, but list_accounts will return the
    # management account itself.
    roots = org_client.list_roots()["Roots"]
    root_id = roots[0]["Id"]
    org_client.create_organizational_unit(ParentId=root_id, Name="TestOU")
    return root_id


# ---------------------------------------------------------------------------
# securitylake mock helpers (moto doesn't fully support securitylake)
# ---------------------------------------------------------------------------

def _make_securitylake_client():
    """Return a mock securitylake client with realistic data."""
    client = MagicMock()

    # list_data_lakes
    client.list_data_lakes.return_value = {
        "dataLakes": [
            {
                "region": "us-east-1",
                "s3BucketArn": "arn:aws:s3:::aws-security-data-lake-us-east-1-abc123",
                "encryptionConfiguration": {"kmsKeyId": "S3_MANAGED_KEY"},
                "lifecycleConfiguration": {"expiration": {"days": 365}},
                "replicationConfiguration": {"regions": [], "roleArn": None},
            }
        ]
    }

    # get_data_lake_sources
    client.get_data_lake_sources.return_value = {
        "dataLakeSources": [
            {
                "region": "us-east-1",
                "dataLakeSources": [
                    {
                        "account": "123456789012",
                        "sourcesStatuses": [
                            {
                                "sourceName": "ROUTE53",
                                "sourceVersion": "2.0",
                                "sourceStatus": "ACTIVE",
                            }
                        ],
                    }
                ],
            }
        ]
    }

    # get_data_lake_organization_configuration
    client.get_data_lake_organization_configuration.return_value = {
        "autoEnableNewAccount": {}
    }

    # Paginators
    def _get_paginator(operation_name: str) -> MagicMock:
        paginator = MagicMock()
        if operation_name == "list_log_sources":
            paginator.paginate.return_value = [
                {
                    "sources": [
                        {
                            "account": "123456789012",
                            "region": "us-east-1",
                            "sources": [
                                {"awsLogSource": {"sourceName": "ROUTE53", "sourceVersion": "2.0"}}
                            ],
                        }
                    ]
                }
            ]
        elif operation_name == "list_subscribers":
            paginator.paginate.return_value = [
                {
                    "subscribers": [
                        {
                            "subscriberId": "sub-001",
                            "subscriberName": "TestSubscriber",
                            "subscriberDescription": "Integration test subscriber",
                            "subscriberArn": "arn:aws:iam::111122223333:role/TestRole",
                            "accessTypes": ["S3"],
                            "sources": [
                                {"awsLogSource": {"sourceName": "ROUTE53"}}
                            ],
                            "resourceShareRegion": "us-east-1",
                        }
                    ]
                }
            ]
        elif operation_name == "list_data_lake_exceptions":
            paginator.paginate.return_value = [{"exceptions": []}]
        else:
            paginator.paginate.return_value = []
        return paginator

    client.get_paginator.side_effect = _get_paginator
    return client


# ---------------------------------------------------------------------------
# Integration test
# ---------------------------------------------------------------------------

@mock_aws
def test_full_discovery_pipeline_report_structure():
    """Integration test: run_discovery() produces a well-formed DiscoveryReport.

    Uses real moto mocks for sts and organizations; patches securitylake
    because moto's support for that service is limited.
    """
    # Set up real moto-backed organizations
    org_client = boto3.client("organizations", region_name="us-east-1")
    _setup_org(org_client)

    sl_client = _make_securitylake_client()

    def _get_client(service: str, session):
        if service == "securitylake":
            return sl_client
        # For sts and organizations, use real moto-backed clients
        return boto3.client(service, region_name="us-east-1")

    async def _run():
        with patch("sl2cw.discovery.runner.get_session") as mock_get_session, \
             patch("sl2cw.discovery.runner.get_client", side_effect=_get_client), \
             patch("sl2cw.discovery.runner.validate_credentials") as mock_validate:

            mock_session = MagicMock()
            mock_session.region_name = "us-east-1"
            mock_get_session.return_value = mock_session

            mock_validate.return_value = {
                "account_id": "123456789012",
                "arn": "arn:aws:iam::123456789012:user/test-user",
                "region": "us-east-1",
            }

            events = []
            async for event in run_discovery():
                events.append(event)
            return events

    events = asyncio.run(_run())

    # Must have at least one event and a final complete event
    assert len(events) > 0, "Expected at least one event from run_discovery()"

    final_event = events[-1]
    assert final_event.step == "complete", f"Last event step should be 'complete', got '{final_event.step}'"
    assert final_event.report is not None, "Final event must carry a DiscoveryReport"

    report: DiscoveryReport = final_event.report

    # --- DiscoveryReport structure assertions ---

    # account_id, identity_arn, region must be non-empty strings
    assert isinstance(report.account_id, str) and report.account_id, \
        "report.account_id must be a non-empty string"
    assert isinstance(report.identity_arn, str) and report.identity_arn, \
        "report.identity_arn must be a non-empty string"
    assert isinstance(report.region, str) and report.region, \
        "report.region must be a non-empty string"

    # generated_at must be a valid ISO 8601 string
    assert isinstance(report.generated_at, str), "report.generated_at must be a string"
    assert _iso8601(report.generated_at), \
        f"report.generated_at '{report.generated_at}' is not a valid ISO 8601 datetime"

    # All collection fields must be lists (may be empty due to moto limitations)
    assert isinstance(report.data_lakes, list), "report.data_lakes must be a list"
    assert isinstance(report.sources, list), "report.sources must be a list"
    assert isinstance(report.subscribers, list), "report.subscribers must be a list"
    assert isinstance(report.org_accounts, list), "report.org_accounts must be a list"
    assert isinstance(report.org_units, list), "report.org_units must be a list"
    assert isinstance(report.warnings, list), "report.warnings must be a list"
    assert isinstance(report.unsupported_regions, list), "report.unsupported_regions must be a list"


@mock_aws
def test_full_discovery_pipeline_with_org_data():
    """Integration test: org accounts and OUs are populated from real moto organizations."""
    org_client = boto3.client("organizations", region_name="us-east-1")
    _setup_org(org_client)

    sl_client = _make_securitylake_client()

    def _get_client(service: str, session):
        if service == "securitylake":
            return sl_client
        return boto3.client(service, region_name="us-east-1")

    async def _run():
        with patch("sl2cw.discovery.runner.get_session") as mock_get_session, \
             patch("sl2cw.discovery.runner.get_client", side_effect=_get_client), \
             patch("sl2cw.discovery.runner.validate_credentials") as mock_validate:

            mock_session = MagicMock()
            mock_session.region_name = "us-east-1"
            mock_get_session.return_value = mock_session

            mock_validate.return_value = {
                "account_id": "123456789012",
                "arn": "arn:aws:iam::123456789012:user/test-user",
                "region": "us-east-1",
            }

            events = []
            async for event in run_discovery():
                events.append(event)
            return events

    events = asyncio.run(_run())
    report: DiscoveryReport = events[-1].report

    # moto creates the management account automatically — at least one account
    assert len(report.org_accounts) >= 1, \
        "Expected at least one org account from moto organizations"

    # We created one OU in _setup_org
    assert len(report.org_units) >= 1, \
        "Expected at least one OU from moto organizations"

    # Verify account fields are populated
    for acct in report.org_accounts:
        assert acct.account_id, "OrgAccount.account_id must be non-empty"
        assert acct.name, "OrgAccount.name must be non-empty"


@mock_aws
def test_full_discovery_pipeline_securitylake_data():
    """Integration test: securitylake data (data lakes, sources, subscribers) is populated."""
    org_client = boto3.client("organizations", region_name="us-east-1")
    _setup_org(org_client)

    sl_client = _make_securitylake_client()

    def _get_client(service: str, session):
        if service == "securitylake":
            return sl_client
        return boto3.client(service, region_name="us-east-1")

    async def _run():
        with patch("sl2cw.discovery.runner.get_session") as mock_get_session, \
             patch("sl2cw.discovery.runner.get_client", side_effect=_get_client), \
             patch("sl2cw.discovery.runner.validate_credentials") as mock_validate:

            mock_session = MagicMock()
            mock_session.region_name = "us-east-1"
            mock_get_session.return_value = mock_session

            mock_validate.return_value = {
                "account_id": "123456789012",
                "arn": "arn:aws:iam::123456789012:user/test-user",
                "region": "us-east-1",
            }

            events = []
            async for event in run_discovery():
                events.append(event)
            return events

    events = asyncio.run(_run())
    report: DiscoveryReport = events[-1].report

    # Data lake was set up in the mock
    assert len(report.data_lakes) == 1, "Expected one data lake region"
    assert report.data_lakes[0].region == "us-east-1"
    assert report.data_lakes[0].s3_bucket_arn.startswith("arn:aws:s3:::")

    # Source was set up in the mock
    assert len(report.sources) == 1, "Expected one data lake source"
    assert report.sources[0].source_name == "ROUTE53"
    assert report.sources[0].account_id == "123456789012"

    # Subscriber was set up in the mock
    assert len(report.subscribers) == 1, "Expected one subscriber"
    assert report.subscribers[0].subscriber_name == "TestSubscriber"
    assert report.subscribers[0].access_type.value == "S3"


@mock_aws
def test_full_discovery_pipeline_emits_progress_events():
    """Integration test: run_discovery() emits progress events for all 9 steps."""
    org_client = boto3.client("organizations", region_name="us-east-1")
    _setup_org(org_client)

    sl_client = _make_securitylake_client()

    def _get_client(service: str, session):
        if service == "securitylake":
            return sl_client
        return boto3.client(service, region_name="us-east-1")

    async def _run():
        with patch("sl2cw.discovery.runner.get_session") as mock_get_session, \
             patch("sl2cw.discovery.runner.get_client", side_effect=_get_client), \
             patch("sl2cw.discovery.runner.validate_credentials") as mock_validate:

            mock_session = MagicMock()
            mock_session.region_name = "us-east-1"
            mock_get_session.return_value = mock_session

            mock_validate.return_value = {
                "account_id": "123456789012",
                "arn": "arn:aws:iam::123456789012:user/test-user",
                "region": "us-east-1",
            }

            events = []
            async for event in run_discovery():
                events.append(event)
            return events

    events = asyncio.run(_run())

    # The final event is the complete event; all others are progress events
    progress_events = [e for e in events if e.step != "complete"]
    complete_events = [e for e in events if e.step == "complete"]

    assert len(complete_events) == 1, "Expected exactly one 'complete' event"
    assert len(progress_events) > 0, "Expected progress events before the complete event"

    # Each progress event should have total == 7
    for evt in progress_events:
        assert evt.total == 7, f"Expected total=7 in progress event, got {evt.total}"

    # completed counter on the final complete event should be 7
    assert complete_events[0].completed == 7, \
        f"Expected completed=7 on complete event, got {complete_events[0].completed}"
