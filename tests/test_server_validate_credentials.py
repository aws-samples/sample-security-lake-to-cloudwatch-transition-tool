"""Tests for POST /api/validate-credentials endpoint."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import botocore.exceptions
import pytest
from fastapi.testclient import TestClient

from sl2cw.server import app

client = TestClient(app, raise_server_exceptions=False)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_session(account="123456789012", arn="arn:aws:iam::123456789012:user/test", region="us-east-1"):
    session = MagicMock()
    session.region_name = region

    sts_client = MagicMock()
    sts_client.get_caller_identity.return_value = {
        "Account": account,
        "Arn": arn,
        "UserId": "AIDAEXAMPLE",
    }

    sl_client = MagicMock()
    sl_client.list_data_lakes.return_value = {
        "dataLakes": [{"region": region, "s3BucketArn": "arn:aws:s3:::example"}]
    }

    def _client(service):
        if service == "sts":
            return sts_client
        if service == "securitylake":
            return sl_client
        return MagicMock()

    session.client.side_effect = _client
    return session


# ---------------------------------------------------------------------------
# Success cases
# ---------------------------------------------------------------------------


def test_validate_credentials_returns_identity():
    session = _make_session()
    with patch("sl2cw.server.get_session", return_value=session):
        resp = client.post("/api/validate-credentials", json={})

    assert resp.status_code == 200
    body = resp.json()
    assert body["account_id"] == "123456789012"
    assert body["arn"] == "arn:aws:iam::123456789012:user/test"
    assert body["region"] == "us-east-1"


def test_validate_credentials_no_warning_when_lakes_found():
    session = _make_session()
    with patch("sl2cw.server.get_session", return_value=session):
        resp = client.post("/api/validate-credentials", json={})

    assert resp.status_code == 200
    assert resp.json()["delegated_admin_warning"] is None


def test_validate_credentials_warning_when_no_lakes():
    session = _make_session()
    # Override securitylake to return empty list
    sl_client = MagicMock()
    sl_client.list_data_lakes.return_value = {"dataLakes": []}

    def _client(service):
        if service == "sts":
            sts = MagicMock()
            sts.get_caller_identity.return_value = {
                "Account": "123456789012",
                "Arn": "arn:aws:iam::123456789012:user/test",
                "UserId": "AIDAEXAMPLE",
            }
            return sts
        if service == "securitylake":
            return sl_client
        return MagicMock()

    session.client.side_effect = _client

    with patch("sl2cw.server.get_session", return_value=session):
        resp = client.post("/api/validate-credentials", json={})

    assert resp.status_code == 200
    body = resp.json()
    assert body["delegated_admin_warning"] is not None
    assert "delegated administrator" in body["delegated_admin_warning"].lower()


def test_validate_credentials_warning_when_securitylake_call_fails():
    session = _make_session()
    sl_client = MagicMock()
    error_response = {"Error": {"Code": "AccessDenied", "Message": "Access denied"}}
    sl_client.list_data_lakes.side_effect = botocore.exceptions.ClientError(
        error_response, "ListDataLakes"
    )

    def _client(service):
        if service == "sts":
            sts = MagicMock()
            sts.get_caller_identity.return_value = {
                "Account": "123456789012",
                "Arn": "arn:aws:iam::123456789012:user/test",
                "UserId": "AIDAEXAMPLE",
            }
            return sts
        if service == "securitylake":
            return sl_client
        return MagicMock()

    session.client.side_effect = _client

    with patch("sl2cw.server.get_session", return_value=session):
        resp = client.post("/api/validate-credentials", json={})

    assert resp.status_code == 200
    body = resp.json()
    assert body["delegated_admin_warning"] is not None


def test_validate_credentials_with_region_override():
    session = _make_session(region="eu-west-1")
    with patch("sl2cw.server.get_session", return_value=session) as mock_get_session:
        resp = client.post("/api/validate-credentials", json={"region_override": "eu-west-1"})

    assert resp.status_code == 200
    mock_get_session.assert_called_once_with("eu-west-1", None)


def test_validate_credentials_empty_body():
    """Empty body (no JSON) should use defaults."""
    session = _make_session()
    with patch("sl2cw.server.get_session", return_value=session):
        resp = client.post("/api/validate-credentials")

    assert resp.status_code == 200


# ---------------------------------------------------------------------------
# Failure cases — CredentialError → HTTP 401
# ---------------------------------------------------------------------------


def test_validate_credentials_returns_401_on_credential_error():
    session = MagicMock()
    session.region_name = "us-east-1"
    sts_client = MagicMock()
    error_response = {"Error": {"Code": "InvalidClientTokenId", "Message": "Token invalid"}}
    sts_client.get_caller_identity.side_effect = botocore.exceptions.ClientError(
        error_response, "GetCallerIdentity"
    )
    session.client.return_value = sts_client

    with patch("sl2cw.server.get_session", return_value=session):
        resp = client.post("/api/validate-credentials", json={})

    assert resp.status_code == 401
    body = resp.json()
    assert "error" in body
    assert body["error"]  # non-empty


def test_validate_credentials_401_error_message_contains_reason():
    session = MagicMock()
    session.region_name = "us-east-1"
    sts_client = MagicMock()
    error_response = {"Error": {"Code": "ExpiredTokenException", "Message": "Token has expired"}}
    sts_client.get_caller_identity.side_effect = botocore.exceptions.ClientError(
        error_response, "GetCallerIdentity"
    )
    session.client.return_value = sts_client

    with patch("sl2cw.server.get_session", return_value=session):
        resp = client.post("/api/validate-credentials", json={})

    assert resp.status_code == 401
    assert "ExpiredTokenException" in resp.json()["error"]


def test_validate_credentials_401_on_no_credentials():
    session = MagicMock()
    session.region_name = "us-east-1"
    sts_client = MagicMock()
    sts_client.get_caller_identity.side_effect = Exception("Unable to locate credentials")
    session.client.return_value = sts_client

    with patch("sl2cw.server.get_session", return_value=session):
        resp = client.post("/api/validate-credentials", json={})

    assert resp.status_code == 401
    assert "Unable to locate credentials" in resp.json()["error"]
