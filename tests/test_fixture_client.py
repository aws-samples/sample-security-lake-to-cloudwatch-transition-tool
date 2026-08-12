"""Tests for the fixture injection shim (SL2CW_FIXTURE_DIR).

Verifies that:
1. A minimal fixture set drives run_discovery() to produce a correct DiscoveryReport.
2. Error fixtures (containing an "Error" key) produce warnings, not crashes.
3. Nested OU fixtures keyed by parent ID are resolved correctly.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from sl2cw.discovery.fixture_client import FixtureClient, FixturePaginator
from sl2cw.discovery.models import DiscoveryReport
from sl2cw.discovery.runner import run_discovery


# ---------------------------------------------------------------------------
# Fixture data builders (matching the Rust generator's JSON shapes exactly)
# ---------------------------------------------------------------------------

def _sts_identity() -> dict:
    """sts_get_caller_identity.json — PascalCase, matching GetCallerIdentityResponse."""
    return {
        "Account": "111122223333",
        "Arn": "arn:aws:iam::111122223333:role/AdminRole",
        "UserId": "AROA1234567890EXAMPLE",
    }


def _list_data_lakes() -> dict:
    """securitylake_list_data_lakes.json — camelCase, matching ListDataLakesResponse."""
    return {
        "dataLakes": [
            {
                "region": "us-east-1",
                "s3BucketArn": "arn:aws:s3:::aws-security-data-lake-us-east-1-abcdef",
                "encryptionConfiguration": {"kmsKeyId": "S3_MANAGED_KEY"},
                "lifecycleConfiguration": {"expiration": {"days": 365}},
                "replicationConfiguration": {"regions": [], "roleArn": None},
            }
        ]
    }


def _org_config() -> dict:
    """securitylake_get_data_lake_organization_configuration.json — camelCase."""
    return {
        "autoEnableNewAccount": [
            {
                "region": "us-east-1",
                "sources": [
                    {"sourceName": "ROUTE53", "sourceVersion": "2.0"},
                    {"sourceName": "VPC_FLOW", "sourceVersion": "2.0"},
                ],
            }
        ]
    }


def _list_log_sources() -> dict:
    """securitylake_list_log_sources.json — camelCase, matching ListLogSourcesResponse."""
    return {
        "sources": [
            {
                "account": "111122223333",
                "region": "us-east-1",
                "sources": [
                    {"awsLogSource": {"sourceName": "ROUTE53", "sourceVersion": "2.0"}},
                    {"awsLogSource": {"sourceName": "VPC_FLOW", "sourceVersion": "2.0"}},
                ],
            }
        ]
    }


def _list_subscribers() -> dict:
    """securitylake_list_subscribers.json — camelCase, matching ListSubscribersResponse."""
    return {"subscribers": []}


def _list_roots() -> dict:
    """organizations_list_roots.json — PascalCase, matching ListRootsResponse."""
    return {
        "Roots": [
            {
                "Id": "r-root",
                "Name": "Root",
                "Arn": "arn:aws:organizations::111122223333:root/o-org/r-root",
            }
        ]
    }


def _list_accounts() -> dict:
    """organizations_list_accounts.json — PascalCase, matching ListAccountsResponse."""
    return {
        "Accounts": [
            {
                "Id": "111122223333",
                "Name": "admin-account",
                "Email": "admin@example.com",
                "Status": "ACTIVE",
            }
        ]
    }


def _list_ous_flat() -> dict:
    """organizations_list_organizational_units_for_parent.json — keyed by parent ID.

    FlatAccounts: root has no child OUs.
    """
    return {
        "r-root": {
            "OrganizationalUnits": [],
        }
    }


def _list_ous_nested() -> dict:
    """Nested OU fixture: root -> Platform -> Engineering + Security."""
    return {
        "r-root": {
            "OrganizationalUnits": [
                {"Id": "ou-root-platform", "Name": "Platform"},
            ]
        },
        "ou-root-platform": {
            "OrganizationalUnits": [
                {"Id": "ou-platform-engineering", "Name": "Engineering"},
                {"Id": "ou-platform-security", "Name": "Security"},
            ]
        },
        "ou-platform-engineering": {
            "OrganizationalUnits": [],
        },
        "ou-platform-security": {
            "OrganizationalUnits": [],
        },
    }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _write_fixtures(tmpdir: Path, overrides: dict[str, dict] | None = None) -> None:
    """Write the minimal fixture set into *tmpdir*."""
    fixtures = {
        "sts_get_caller_identity.json": _sts_identity(),
        "securitylake_list_data_lakes.json": _list_data_lakes(),
        "securitylake_get_data_lake_organization_configuration.json": _org_config(),
        "securitylake_list_log_sources.json": _list_log_sources(),
        "securitylake_list_subscribers.json": _list_subscribers(),
        "organizations_list_roots.json": _list_roots(),
        "organizations_list_accounts.json": _list_accounts(),
        "organizations_list_organizational_units_for_parent.json": _list_ous_flat(),
    }
    if overrides:
        fixtures.update(overrides)

    for filename, data in fixtures.items():
        (tmpdir / filename).write_text(json.dumps(data, indent=2))


def _run_discovery_sync(**kwargs) -> DiscoveryReport:
    """Run the async discovery pipeline synchronously, return the final report."""
    async def _run():
        events = []
        async for event in run_discovery(**kwargs):
            events.append(event)
        return events

    events = asyncio.run(_run())
    final = events[-1]
    assert final.step == "complete", f"Expected final step 'complete', got '{final.step}'"
    assert final.report is not None, "Final event must carry a DiscoveryReport"
    return final.report


# ---------------------------------------------------------------------------
# Unit tests for FixtureClient and FixturePaginator
# ---------------------------------------------------------------------------

class TestFixtureClientUnit:
    """Unit tests for FixtureClient without running the full discovery pipeline."""

    def test_load_non_paginated_call(self, tmp_path):
        """A non-paginated call loads the fixture and returns the dict."""
        (tmp_path / "sts_get_caller_identity.json").write_text(
            json.dumps(_sts_identity())
        )
        client = FixtureClient("sts", str(tmp_path))
        result = client.get_caller_identity()
        assert result["Account"] == "111122223333"
        assert result["Arn"] == "arn:aws:iam::111122223333:role/AdminRole"

    def test_load_error_fixture_raises_client_error(self, tmp_path):
        """When fixture JSON has an "Error" key, ClientError is raised."""
        error_data = {
            "Error": {
                "Code": "AccessDeniedException",
                "Message": "You do not have access.",
            }
        }
        (tmp_path / "securitylake_list_data_lakes.json").write_text(
            json.dumps(error_data)
        )
        client = FixtureClient("securitylake", str(tmp_path))
        with pytest.raises(Exception) as exc_info:
            client.list_data_lakes()
        # Verify it's a ClientError with the correct code
        assert "AccessDeniedException" in str(exc_info.value)

    def test_get_paginator_simple(self, tmp_path):
        """get_paginator returns a FixturePaginator yielding items."""
        (tmp_path / "securitylake_list_log_sources.json").write_text(
            json.dumps(_list_log_sources())
        )
        client = FixtureClient("securitylake", str(tmp_path))
        paginator = client.get_paginator("list_log_sources")
        pages = list(paginator.paginate())
        assert len(pages) == 1
        assert "sources" in pages[0]
        assert len(pages[0]["sources"]) == 1

    def test_get_paginator_ou_keyed(self, tmp_path):
        """OU paginator looks up items by ParentId."""
        (tmp_path / "organizations_list_organizational_units_for_parent.json").write_text(
            json.dumps(_list_ous_nested())
        )
        client = FixtureClient("organizations", str(tmp_path))
        paginator = client.get_paginator("list_organizational_units_for_parent")

        # Root has one child OU
        pages = list(paginator.paginate(ParentId="r-root"))
        assert len(pages) == 1
        assert len(pages[0]["OrganizationalUnits"]) == 1
        assert pages[0]["OrganizationalUnits"][0]["Id"] == "ou-root-platform"

        # Platform has two child OUs
        pages = list(paginator.paginate(ParentId="ou-root-platform"))
        assert len(pages) == 1
        assert len(pages[0]["OrganizationalUnits"]) == 2

        # Unknown parent returns empty
        pages = list(paginator.paginate(ParentId="nonexistent"))
        assert pages[0]["OrganizationalUnits"] == []

    def test_missing_fixture_file_raises(self, tmp_path):
        """Accessing a fixture file that doesn't exist raises FileNotFoundError."""
        client = FixtureClient("sts", str(tmp_path))
        with pytest.raises(FileNotFoundError):
            client.get_caller_identity()


# ---------------------------------------------------------------------------
# Integration tests — full discovery pipeline with fixtures
# ---------------------------------------------------------------------------

class TestFixtureDiscoveryIntegration:
    """Run the real discovery pipeline against fixture files."""

    def test_minimal_fixture_set(self, tmp_path):
        """1 account, 1 region, 2 sources, 0 subscribers produces correct report."""
        _write_fixtures(tmp_path)

        # Patch get_session so it doesn't try to resolve real AWS creds;
        # the fixture shim bypasses session.client() but get_session is
        # still called to create a Session object.
        mock_session = MagicMock()
        mock_session.region_name = "us-east-1"

        with patch.dict(os.environ, {"SL2CW_FIXTURE_DIR": str(tmp_path)}), \
             patch("sl2cw.discovery.runner.get_session", return_value=mock_session):

            report = _run_discovery_sync()

        # Identity
        assert report.account_id == "111122223333"
        assert "AdminRole" in report.identity_arn

        # Data lakes
        assert len(report.data_lakes) == 1
        assert report.data_lakes[0].region == "us-east-1"
        assert report.data_lakes[0].s3_bucket_arn.startswith("arn:aws:s3:::")

        # Sources
        assert len(report.sources) == 2
        source_names = {s.source_name for s in report.sources}
        assert source_names == {"ROUTE53", "VPC_FLOW"}
        for src in report.sources:
            assert src.account_id == "111122223333"
            assert src.region == "us-east-1"

        # Subscribers — empty
        assert len(report.subscribers) == 0

        # Org accounts
        assert len(report.org_accounts) == 1
        assert report.org_accounts[0].account_id == "111122223333"

        # Org units — flat (no OUs)
        assert len(report.org_units) == 0

    def test_error_fixture_produces_warning_not_crash(self, tmp_path):
        """An error fixture for list_data_lakes produces a warning in the report."""
        error_data = {
            "Error": {
                "Code": "AccessDeniedException",
                "Message": "User is not authorized to perform securitylake:ListDataLakes",
            }
        }
        _write_fixtures(tmp_path, overrides={
            "securitylake_list_data_lakes.json": error_data,
        })

        mock_session = MagicMock()
        mock_session.region_name = "us-east-1"

        with patch.dict(os.environ, {"SL2CW_FIXTURE_DIR": str(tmp_path)}), \
             patch("sl2cw.discovery.runner.get_session", return_value=mock_session):

            report = _run_discovery_sync()

        # Discovery should complete (not crash)
        assert report is not None

        # There should be a warning about the failed ListDataLakes call
        warning_messages = [w.message for w in report.warnings]
        assert any("Access denied" in m or "AccessDeniedException" in m for m in warning_messages), \
            f"Expected an access-denied warning, got warnings: {warning_messages}"

        # Data lakes should be empty since the call failed
        assert len(report.data_lakes) == 0

        # Other steps should still have succeeded
        assert len(report.sources) == 2
        assert len(report.org_accounts) == 1

    def test_nested_ou_fixture(self, tmp_path):
        """Nested OU fixture: root -> Platform -> Engineering + Security."""
        _write_fixtures(tmp_path, overrides={
            "organizations_list_organizational_units_for_parent.json": _list_ous_nested(),
        })

        mock_session = MagicMock()
        mock_session.region_name = "us-east-1"

        with patch.dict(os.environ, {"SL2CW_FIXTURE_DIR": str(tmp_path)}), \
             patch("sl2cw.discovery.runner.get_session", return_value=mock_session):

            report = _run_discovery_sync()

        # The runner only lists OUs under roots (one level).
        # It calls list_organizational_units_for_parent(ParentId="r-root")
        # which returns [Platform].  It does NOT recurse deeper.
        assert len(report.org_units) == 1
        assert report.org_units[0].id == "ou-root-platform"
        assert report.org_units[0].name == "Platform"
        assert report.org_units[0].parent_id == "r-root"

    def test_env_var_not_set_does_not_activate_fixtures(self):
        """When SL2CW_FIXTURE_DIR is not set, the fixture shim is not used."""
        # Ensure the env var is not set
        env = os.environ.copy()
        env.pop("SL2CW_FIXTURE_DIR", None)

        with patch.dict(os.environ, env, clear=True):
            from sl2cw.discovery.client import get_client

            mock_session = MagicMock()
            mock_session.client.return_value = "real-client"
            result = get_client("sts", mock_session)
            assert result == "real-client"
            mock_session.client.assert_called_once_with("sts")


class TestFixturePaginatorUnit:
    """Direct unit tests for FixturePaginator."""

    def test_single_page(self):
        """Simple paginator yields one page with all items."""
        items = [{"name": "a"}, {"name": "b"}]
        pag = FixturePaginator(items, "Items", keyed=False)
        pages = list(pag.paginate())
        assert len(pages) == 1
        assert pages[0]["Items"] == items

    def test_keyed_paginator_returns_per_parent(self):
        """Keyed paginator yields items for the requested parent."""
        data = {
            "parent-1": {"Children": [{"id": "c1"}, {"id": "c2"}]},
            "parent-2": {"Children": [{"id": "c3"}]},
        }
        pag = FixturePaginator(data, "Children", keyed=True)

        pages = list(pag.paginate(ParentId="parent-1"))
        assert pages[0]["Children"] == [{"id": "c1"}, {"id": "c2"}]

        pages = list(pag.paginate(ParentId="parent-2"))
        assert pages[0]["Children"] == [{"id": "c3"}]

    def test_keyed_paginator_missing_parent_returns_empty(self):
        """Keyed paginator returns empty list for unknown parent."""
        data = {"parent-1": {"Children": [{"id": "c1"}]}}
        pag = FixturePaginator(data, "Children", keyed=True)
        pages = list(pag.paginate(ParentId="unknown"))
        assert pages[0]["Children"] == []
