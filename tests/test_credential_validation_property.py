"""Property test for credential validation response completeness — Property 12.

# Feature: sl2cw, Property 12: Credential Validation Response Completeness
# Validates: Requirements 1.2, 1.3
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import botocore.exceptions
import pytest
from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st

from sl2cw.server import app

client = TestClient(app, raise_server_exceptions=False)

# ---------------------------------------------------------------------------
# Strategies
# ---------------------------------------------------------------------------

# 12-digit AWS account ID strings
_account_id_strategy = st.from_regex(r"\d{12}", fullmatch=True)

# Plausible ARN strings (non-empty)
_arn_strategy = st.text(
    alphabet=st.characters(whitelist_categories=("Lu", "Ll", "Nd"), whitelist_characters=":/-_.@"),
    min_size=1,
    max_size=200,
).filter(lambda s: s.strip() != "")

# AWS region strings (non-empty)
_region_strategy = st.text(
    alphabet=st.characters(whitelist_categories=("Ll", "Nd"), whitelist_characters="-"),
    min_size=1,
    max_size=30,
).filter(lambda s: s.strip() != "")

# AWS error codes (non-empty identifiers)
_error_code_strategy = st.text(
    alphabet=st.characters(whitelist_categories=("Lu", "Ll", "Nd")),
    min_size=1,
    max_size=50,
).filter(lambda s: s.strip() != "")

# AWS error messages (non-empty)
_error_message_strategy = st.text(min_size=1, max_size=200).filter(
    lambda s: s.strip() != ""
)


# ---------------------------------------------------------------------------
# Helper — build a mock session for success cases
# ---------------------------------------------------------------------------


def _make_success_session(account_id: str, arn: str, region: str) -> MagicMock:
    session = MagicMock()
    session.region_name = region

    sts_client = MagicMock()
    sts_client.get_caller_identity.return_value = {
        "Account": account_id,
        "Arn": arn,
        "UserId": "AIDAEXAMPLE",
    }

    sl_client = MagicMock()
    sl_client.list_data_lakes.return_value = {"dataLakes": []}

    def _client(service):
        if service == "sts":
            return sts_client
        if service == "securitylake":
            return sl_client
        return MagicMock()

    session.client.side_effect = _client
    return session


# ---------------------------------------------------------------------------
# Property 12 — Success path: all three fields are non-empty strings
# ---------------------------------------------------------------------------


@settings(max_examples=100)
@given(
    account_id=_account_id_strategy,
    arn=_arn_strategy,
    region=_region_strategy,
)
def test_credential_validation_success_response_completeness(
    account_id: str, arn: str, region: str
) -> None:
    """Validates: Requirements 1.2, 1.3

    For any successful sts:GetCallerIdentity response containing an account ID,
    ARN, and region, the credential validation endpoint SHALL return a response
    object that contains all three values as non-empty strings.
    """
    session = _make_success_session(account_id, arn, region)

    with patch("sl2cw.server.get_session", return_value=session):
        resp = client.post("/api/validate-credentials", json={})

    assert resp.status_code == 200
    body = resp.json()

    # All three fields must be present and non-empty strings
    assert isinstance(body["account_id"], str) and body["account_id"] != ""
    assert isinstance(body["arn"], str) and body["arn"] != ""
    assert isinstance(body["region"], str) and body["region"] != ""

    # Values must match what STS returned
    assert body["account_id"] == account_id
    assert body["arn"] == arn
    assert body["region"] == region


# ---------------------------------------------------------------------------
# Property 12 — Failure path: non-empty error message includes failure reason
# ---------------------------------------------------------------------------


@settings(max_examples=100)
@given(
    error_code=_error_code_strategy,
    error_message=_error_message_strategy,
)
def test_credential_validation_failure_response_completeness(
    error_code: str, error_message: str
) -> None:
    """Validates: Requirements 1.2, 1.3

    For any failed sts:GetCallerIdentity call, the response SHALL contain a
    non-empty error message that includes the original failure reason from the
    AWS exception.
    """
    session = MagicMock()
    session.region_name = "us-east-1"

    sts_client = MagicMock()
    error_response = {"Error": {"Code": error_code, "Message": error_message}}
    sts_client.get_caller_identity.side_effect = botocore.exceptions.ClientError(
        error_response, "GetCallerIdentity"
    )
    session.client.return_value = sts_client

    with patch("sl2cw.server.get_session", return_value=session):
        resp = client.post("/api/validate-credentials", json={})

    assert resp.status_code == 401
    body = resp.json()

    # Error field must be present and non-empty
    assert "error" in body
    assert isinstance(body["error"], str) and body["error"] != ""

    # The error message must include the original failure reason
    # (either the error code or the error message from the AWS exception)
    assert error_code in body["error"] or error_message in body["error"]
