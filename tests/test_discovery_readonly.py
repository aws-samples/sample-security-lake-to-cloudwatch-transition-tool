"""Property test for read-only discovery (Property 4).

Validates: Requirements 2.8, 15.1

Property 4: Read-Only Discovery
For any discovery run, the set of boto3 API calls made SHALL contain only
read-only operations. No Create*, Put*, Update*, Delete*, or Modify* calls
SHALL appear in the recorded API call log.
"""

from __future__ import annotations

import asyncio
import re
from unittest.mock import MagicMock, patch

import pytest
from hypothesis import given, settings, HealthCheck
from hypothesis import strategies as st

from sl2cw.discovery.runner import run_discovery

# Pattern matching mutating API call names (case-insensitive)
MUTATING_PATTERN = re.compile(r"^(create|put|update|delete|modify)_", re.IGNORECASE)

# ---------------------------------------------------------------------------
# Helpers to build mock boto3 responses
# ---------------------------------------------------------------------------

def _make_mock_session():
    """Return a mock boto3 Session whose clients record all method calls."""
    recorded_calls: list[str] = []

    def _make_client(service_name, **kwargs):
        client = MagicMock(name=f"client:{service_name}")

        # Wrap __getattr__ so every attribute access on the client that is
        # called records the method name.
        original_getattr = client.__getattribute__

        def _recording_getattr(name):
            attr = original_getattr(name)
            if callable(attr) and not name.startswith("_"):
                def _wrapper(*a, **kw):
                    recorded_calls.append(name)
                    return attr(*a, **kw)
                return _wrapper
            return attr

        client.__getattribute__ = _recording_getattr

        # Provide sensible default return values for the calls runner.py makes
        client.list_data_lakes.return_value = {"dataLakes": []}
        client.get_data_lake_sources.return_value = {"dataLakeSources": []}
        client.get_data_lake_organization_configuration.return_value = {"autoEnableNewAccount": {}}
        client.list_roots.return_value = {"Roots": []}

        # Paginators
        def _get_paginator(operation):
            paginator = MagicMock(name=f"paginator:{operation}")
            paginator.paginate.return_value = []
            recorded_calls.append("get_paginator")
            return paginator

        client.get_paginator.side_effect = _get_paginator

        # STS
        client.get_caller_identity.return_value = {
            "Account": "123456789012",
            "Arn": "arn:aws:iam::123456789012:user/test",
            "UserId": "AIDAEXAMPLE",
        }

        return client

    session = MagicMock(name="session")
    session.region_name = "us-east-1"
    session.client.side_effect = _make_client

    return session, recorded_calls


async def _collect_calls(region_override=None):
    """Run discovery with a mock session and return the list of recorded call names."""
    session, recorded_calls = _make_mock_session()

    with patch("sl2cw.discovery.runner.get_session", return_value=session), \
         patch("sl2cw.discovery.runner.get_client", side_effect=lambda svc, sess: sess.client(svc)), \
         patch("sl2cw.discovery.runner.validate_credentials", return_value={
             "account_id": "123456789012",
             "arn": "arn:aws:iam::123456789012:user/test",
             "region": "us-east-1",
         }), \
         patch("sl2cw.discovery.runner.paginate", side_effect=lambda client, op, key, **kw: (
             recorded_calls.append(op) or []
         )):
        async for _ in run_discovery(region_override=region_override):
            pass

    return recorded_calls


# ---------------------------------------------------------------------------
# Property test
# ---------------------------------------------------------------------------

@settings(max_examples=10, suppress_health_check=[HealthCheck.too_slow])
@given(
    region_override=st.one_of(st.none(), st.just("us-east-1"), st.just("eu-west-1"))
)
def test_discovery_read_only(region_override):
    """Property 4: Read-Only Discovery

    Validates: Requirements 2.8, 15.1

    All boto3 method calls made during discovery must be read-only.
    No call name may match create_*, put_*, update_*, delete_*, or modify_*.
    """
    calls = asyncio.run(_collect_calls(region_override=region_override))

    mutating_calls = [c for c in calls if MUTATING_PATTERN.match(c)]

    assert mutating_calls == [], (
        f"Discovery made mutating API calls: {mutating_calls}. "
        "Discovery must be strictly read-only."
    )
