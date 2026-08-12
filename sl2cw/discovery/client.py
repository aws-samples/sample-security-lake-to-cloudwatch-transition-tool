"""boto3 session factory, paginator helpers, and CredentialError exception."""

from __future__ import annotations

import os

import boto3
import botocore.exceptions


class CredentialError(Exception):
    """Raised when sts:GetCallerIdentity fails or credentials are invalid."""


def get_session(region_override: str | None = None, profile: str | None = None) -> boto3.Session:
    """Return a boto3 Session using the default credential chain.

    Args:
        region_override: Optional AWS region name to use instead of the
            region resolved from the environment / config file.
        profile: Optional AWS named profile from ~/.aws/credentials or
            ~/.aws/config (e.g. ``"my-prod-account"``).

    Returns:
        A configured :class:`boto3.Session` instance.
    """
    kwargs: dict = {}
    if region_override:
        kwargs["region_name"] = region_override
    if profile:
        kwargs["profile_name"] = profile

    session = boto3.Session(**kwargs)

    # If no region is resolvable, fall back to us-east-1 so clients don't
    # raise NoRegionError. Security Lake is a global-ish service and
    # us-east-1 is a safe default for the initial STS/ListDataLakes calls.
    if not session.region_name:
        kwargs["region_name"] = "us-east-1"
        session = boto3.Session(**kwargs)

    return session


def get_client(service: str, session: boto3.Session):
    """Return a boto3 client for the given service using the provided session.

    When the ``SL2CW_FIXTURE_DIR`` environment variable is set, returns a
    :class:`~sl2cw.discovery.fixture_client.FixtureClient` that reads from
    JSON fixture files instead of calling real AWS APIs.

    Args:
        service: The AWS service name (e.g. ``"sts"``, ``"securitylake"``).
        session: An active :class:`boto3.Session`.

    Returns:
        A boto3 service client (or FixtureClient when fixture mode is active).
    """
    fixture_dir = os.environ.get("SL2CW_FIXTURE_DIR")
    if fixture_dir:
        from sl2cw.discovery.fixture_client import FixtureClient

        return FixtureClient(service, fixture_dir)
    return session.client(service)


def validate_credentials(session: boto3.Session) -> dict:
    """Call sts:GetCallerIdentity and return identity information.

    Args:
        session: An active :class:`boto3.Session`.

    Returns:
        A dict with keys ``account_id``, ``arn``, and ``region``.

    Raises:
        CredentialError: If the STS call fails for any reason.
    """
    try:
        sts = get_client("sts", session)
        response = sts.get_caller_identity()
        return {
            "account_id": response["Account"],
            "arn": response["Arn"],
            "region": session.region_name or "",
        }
    except botocore.exceptions.ClientError as exc:
        code = exc.response["Error"]["Code"]
        message = exc.response["Error"]["Message"]
        raise CredentialError(f"Credential validation failed ({code}): {message}") from exc
    except Exception as exc:  # covers NoCredentialsError, EndpointResolutionError, etc.
        raise CredentialError(f"Credential validation failed: {exc}") from exc


def paginate(client, operation: str, result_key: str, **kwargs) -> list:
    """Paginate through all pages of a boto3 operation and return combined results.

    Args:
        client: A boto3 service client that supports the given operation.
        operation: The API operation name (e.g. ``"list_data_lakes"``).
        result_key: The key in each page response that holds the list of items.
        **kwargs: Additional keyword arguments forwarded to the paginator.

    Returns:
        A flat list of all items across all pages.

    Raises:
        botocore.exceptions.ClientError: Re-raised if the underlying API call fails.
    """
    try:
        paginator = client.get_paginator(operation)
        results: list = []
        for page in paginator.paginate(**kwargs):
            results.extend(page.get(result_key, []))
        return results
    except botocore.exceptions.ClientError:
        raise
