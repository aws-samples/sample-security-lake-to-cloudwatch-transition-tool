"""Unit tests for sl2cw/discovery/client.py."""

from unittest.mock import MagicMock, patch

import botocore.exceptions
import pytest

from sl2cw.discovery.client import CredentialError, get_client, get_session, paginate, validate_credentials


# ---------------------------------------------------------------------------
# get_client
# ---------------------------------------------------------------------------

def test_get_client_returns_boto3_client():
    session = MagicMock()
    mock_client = MagicMock()
    session.client.return_value = mock_client
    result = get_client("sts", session)
    session.client.assert_called_once_with("sts")
    assert result is mock_client


# ---------------------------------------------------------------------------
# get_session
# ---------------------------------------------------------------------------

def test_get_session_no_override():
    session = get_session()
    import boto3
    assert isinstance(session, boto3.Session)


def test_get_session_with_region_override():
    session = get_session(region_override="eu-west-1")
    assert session.region_name == "eu-west-1"


def test_get_session_none_override():
    session = get_session(region_override=None)
    import boto3
    assert isinstance(session, boto3.Session)


# ---------------------------------------------------------------------------
# validate_credentials
# ---------------------------------------------------------------------------

def _make_session(account="123456789012", arn="arn:aws:iam::123456789012:user/test", region="us-east-1"):
    session = MagicMock()
    session.region_name = region
    sts_client = MagicMock()
    sts_client.get_caller_identity.return_value = {"Account": account, "Arn": arn, "UserId": "AIDAEXAMPLE"}
    session.client.return_value = sts_client
    return session


def test_validate_credentials_success():
    session = _make_session()
    result = validate_credentials(session)
    assert result["account_id"] == "123456789012"
    assert result["arn"] == "arn:aws:iam::123456789012:user/test"
    assert result["region"] == "us-east-1"


def test_validate_credentials_raises_credential_error_on_client_error():
    session = MagicMock()
    session.region_name = "us-east-1"
    sts_client = MagicMock()
    error_response = {"Error": {"Code": "InvalidClientTokenId", "Message": "The security token is invalid."}}
    sts_client.get_caller_identity.side_effect = botocore.exceptions.ClientError(error_response, "GetCallerIdentity")
    session.client.return_value = sts_client

    with pytest.raises(CredentialError) as exc_info:
        validate_credentials(session)

    assert "InvalidClientTokenId" in str(exc_info.value)


def test_validate_credentials_raises_credential_error_on_generic_exception():
    session = MagicMock()
    session.region_name = "us-east-1"
    sts_client = MagicMock()
    sts_client.get_caller_identity.side_effect = Exception("No credentials found")
    session.client.return_value = sts_client

    with pytest.raises(CredentialError) as exc_info:
        validate_credentials(session)

    assert "No credentials found" in str(exc_info.value)


def test_validate_credentials_empty_region():
    session = _make_session(region=None)
    session.region_name = None
    result = validate_credentials(session)
    assert result["region"] == ""


# ---------------------------------------------------------------------------
# paginate
# ---------------------------------------------------------------------------

def _make_paginator(pages: list[list]) -> MagicMock:
    """Build a mock paginator that yields the given pages."""
    paginator = MagicMock()
    paginator.paginate.return_value = [{"Items": page} for page in pages]
    return paginator


def test_paginate_single_page():
    client = MagicMock()
    client.get_paginator.return_value = _make_paginator([["a", "b", "c"]])
    result = paginate(client, "list_things", "Items")
    assert result == ["a", "b", "c"]


def test_paginate_multiple_pages():
    client = MagicMock()
    client.get_paginator.return_value = _make_paginator([["a", "b"], ["c", "d"], ["e"]])
    result = paginate(client, "list_things", "Items")
    assert result == ["a", "b", "c", "d", "e"]


def test_paginate_empty_result():
    client = MagicMock()
    client.get_paginator.return_value = _make_paginator([[]])
    result = paginate(client, "list_things", "Items")
    assert result == []


def test_paginate_missing_result_key():
    """Pages that don't contain the result key should contribute nothing."""
    client = MagicMock()
    paginator = MagicMock()
    paginator.paginate.return_value = [{"OtherKey": ["x"]}]
    client.get_paginator.return_value = paginator
    result = paginate(client, "list_things", "Items")
    assert result == []


def test_paginate_forwards_kwargs():
    client = MagicMock()
    paginator = MagicMock()
    paginator.paginate.return_value = [{"Items": []}]
    client.get_paginator.return_value = paginator
    paginate(client, "list_things", "Items", Filters=[{"Name": "status", "Values": ["active"]}])
    paginator.paginate.assert_called_once_with(Filters=[{"Name": "status", "Values": ["active"]}])


def test_paginate_reraises_client_error():
    client = MagicMock()
    error_response = {"Error": {"Code": "AccessDenied", "Message": "Access denied"}}
    client.get_paginator.side_effect = botocore.exceptions.ClientError(error_response, "ListThings")

    with pytest.raises(botocore.exceptions.ClientError):
        paginate(client, "list_things", "Items")
