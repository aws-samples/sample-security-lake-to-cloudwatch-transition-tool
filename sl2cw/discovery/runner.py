"""Orchestrates all discovery API call groups and emits DiscoveryEvents."""

from __future__ import annotations

import datetime
import logging
import time
from dataclasses import dataclass, field
from typing import AsyncGenerator, Optional

import botocore.exceptions

from sl2cw.discovery.client import get_session, get_client, validate_credentials, paginate
from sl2cw.discovery.models import (
    DataLakeRegion,
    DataLakeSource,
    DiscoveryReport,
    DiscoveryWarning,
    EncryptionConfig,
    EncryptionType,
    LifecycleConfig,
    OrgAccount,
    OrgUnit,
    ReplicationConfig,
    SourceStatus,
    Subscriber,
    SubscriberAccessType,
)
from sl2cw.utils.regions import CW_CENTRALIZATION_REGIONS

logger = logging.getLogger("sl2cw.discovery")

TOTAL_STEPS = 7

_STEP_API_CALLS = {
    "GetCallerIdentity": "sts:GetCallerIdentity",
    "ListDataLakes": "securitylake:ListDataLakes",
    "GetDataLakeOrganizationConfiguration": "securitylake:GetDataLakeOrganizationConfiguration",
    "ListLogSources": "securitylake:ListLogSources",
    "ListSubscribers": "securitylake:ListSubscribers",
    "ListAccounts": "organizations:ListAccounts",
    "ListOrganizationalUnitsForParent": "organizations:ListOrganizationalUnitsForParent",
}


def _sl_error_msg(exc: botocore.exceptions.ClientError, operation: str) -> str:
    """Return a human-friendly error message for Security Lake ClientErrors."""
    code = exc.response["Error"]["Code"]
    raw = exc.response["Error"]["Message"]
    if code == "AccessDeniedException":
        return (
            f"Access denied on {operation} — Security Lake may not be enabled in this account, "
            f"or the credentials lack the required permission."
        )
    return f"{code}: {raw}"


@dataclass
class DiscoveryEvent:
    step: str
    completed: int
    total: int
    status: str  # "ok" | "error"
    message: Optional[str] = None
    report: Optional[DiscoveryReport] = None


async def run_discovery(
    region_override: str | None = None,
    profile: str | None = None,
    max_accounts: int = 1000,
    timeout_seconds: int = 300,
) -> AsyncGenerator[DiscoveryEvent, None]:
    """Async generator that orchestrates all 9 discovery API call groups.

    Args:
        region_override: Optional AWS region to use instead of the default.
        profile: Optional AWS named profile (e.g. ``"my-prod-account"``).
        max_accounts: Maximum number of accounts to discover (default: 1000).
        timeout_seconds: Maximum time in seconds for the entire discovery (default: 300).
    """
    session = get_session(region_override, profile)
    warnings: list[DiscoveryWarning] = []
    completed = 0
    start_time = time.monotonic()

    def _check_timeout(step_name: str) -> bool:
        """Check if elapsed time exceeds timeout. Returns True if timed out."""
        elapsed = time.monotonic() - start_time
        if elapsed > timeout_seconds:
            logger.warning(
                "Discovery timeout reached (%.0fs > %ds) at step '%s'. "
                "Stopping early with data collected so far.",
                elapsed, timeout_seconds, step_name,
            )
            # A timeout means this step's data is missing, so report it as an error
            # against the canonical API call name. Planning treats a missing
            # ListLogSources or ListSubscribers as incomplete discovery.
            warnings.append(
                DiscoveryWarning(
                    api_call=_STEP_API_CALLS.get(step_name, step_name),
                    message=f"Discovery timed out after {int(elapsed)}s (limit: {timeout_seconds}s). Results may be incomplete.",
                    severity="error",
                )
            )
            return True
        return False

    # Collected data
    identity: dict = {}
    data_lakes: list[DataLakeRegion] = []
    sources: list[DataLakeSource] = []
    org_config: dict = {}
    log_sources: list[dict] = []
    subscribers: list[Subscriber] = []
    org_accounts: list[OrgAccount] = []
    org_units: list[OrgUnit] = []

    # ------------------------------------------------------------------ #
    # Step 1: sts:GetCallerIdentity                                        #
    # ------------------------------------------------------------------ #
    step_name = "GetCallerIdentity"
    if _check_timeout(step_name):
        completed += 1
        yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="error", message="Timeout")
    else:
        yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="ok")
        try:
            identity = validate_credentials(session)
            completed += 1
            yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="ok")
        except Exception as exc:
            warnings.append(DiscoveryWarning(api_call="sts:GetCallerIdentity", message=str(exc), severity="error"))
            completed += 1
            yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="error", message=str(exc))

    # ------------------------------------------------------------------ #
    # Step 2: securitylake:ListDataLakes                                   #
    # ------------------------------------------------------------------ #
    step_name = "ListDataLakes"
    if _check_timeout(step_name):
        completed += 1
        yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="error", message="Timeout")
    else:
        yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="ok")
        try:
            sl_client = get_client("securitylake", session)
            raw_lakes = sl_client.list_data_lakes().get("dataLakes", [])
            for lake in raw_lakes:
                enc_raw = lake.get("encryptionConfiguration", {})
                enc_type_str = enc_raw.get("kmsKeyId", "")
                if enc_type_str and enc_type_str != "S3_MANAGED_KEY":
                    enc_type = EncryptionType.SSE_KMS
                    kms_arn: Optional[str] = enc_type_str
                else:
                    enc_type = EncryptionType.S3_MANAGED_KEY
                    kms_arn = None

                lifecycle_raw = lake.get("lifecycleConfiguration", {})
                expiration_days: Optional[int] = None
                expiration = lifecycle_raw.get("expiration", {})
                if expiration and expiration.get("days"):
                    expiration_days = int(expiration["days"])

                replication_raw = lake.get("replicationConfiguration", {})
                replication_regions: list[str] = replication_raw.get("regions", [])
                replication_role: Optional[str] = replication_raw.get("roleArn")

                data_lakes.append(
                    DataLakeRegion(
                        region=lake.get("region", ""),
                        s3_bucket_arn=lake.get("s3BucketArn", ""),
                        encryption=EncryptionConfig(type=enc_type, kms_key_arn=kms_arn),
                        lifecycle=LifecycleConfig(expiration_days=expiration_days),
                        replication=ReplicationConfig(
                            regions=replication_regions,
                            role_arn=replication_role,
                        ),
                    )
                )
            if not data_lakes:
                warnings.append(
                    DiscoveryWarning(
                        api_call="securitylake:ListDataLakes",
                        message=(
                            "No Security Lake data lakes found in this account. "
                            "Security Lake may not be enabled, or this account may not be the "
                            "delegated administrator. Discovery will continue but results may be empty."
                        ),
                        severity="warning",
                    )
                )
            completed += 1
            yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="ok")
        except botocore.exceptions.ClientError as exc:
            code = exc.response["Error"]["Code"]
            raw_msg = exc.response["Error"]["Message"]
            if code == "AccessDeniedException":
                msg = (
                    "Access denied — Security Lake may not be enabled in this account, "
                    "or the credentials lack the required securitylake:ListDataLakes permission."
                )
            else:
                msg = f"{code}: {raw_msg}"
            warnings.append(DiscoveryWarning(api_call="securitylake:ListDataLakes", message=msg, severity="error"))
            completed += 1
            yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="error", message=msg)

    # ------------------------------------------------------------------ #
    # Step 3: securitylake:GetDataLakeOrganizationConfiguration           #
    # ------------------------------------------------------------------ #
    step_name = "GetDataLakeOrganizationConfiguration"
    if _check_timeout(step_name):
        completed += 1
        yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="error", message="Timeout")
    else:
        yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="ok")
        try:
            sl_client = get_client("securitylake", session)
            org_config = sl_client.get_data_lake_organization_configuration().get(
                "autoEnableNewAccount", {}
            )
            completed += 1
            yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="ok")
        except botocore.exceptions.ClientError as exc:
            msg = _sl_error_msg(exc, "securitylake:GetDataLakeOrganizationConfiguration")
            warnings.append(
                DiscoveryWarning(
                    api_call="securitylake:GetDataLakeOrganizationConfiguration",
                    message=msg,
                    severity="warning",
                )
            )
            completed += 1
            yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="error", message=msg)

    # ------------------------------------------------------------------ #
    # Step 5: securitylake:ListLogSources                                  #
    # ------------------------------------------------------------------ #
    step_name = "ListLogSources"
    if _check_timeout(step_name):
        completed += 1
        yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="error", message="Timeout")
    else:
        yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="ok")
        try:
            sl_client = get_client("securitylake", session)
            raw_log_sources = paginate(sl_client, "list_log_sources", "sources")
            # ListLogSources returns: [{account, region, sources: [{awsLogSource|customLogSource}]}]
            for entry in raw_log_sources:
                account_id = entry.get("account", "")
                region = entry.get("region", "")
                for src in entry.get("sources", []):
                    aws_src = src.get("awsLogSource", {})
                    custom_src = src.get("customLogSource", {})
                    source_name = aws_src.get("sourceName") or custom_src.get("sourceName", "")
                    source_version = aws_src.get("sourceVersion") or custom_src.get("sourceVersion")

                    if not source_name:
                        warnings.append(
                            DiscoveryWarning(
                                api_call="securitylake:ListLogSources",
                                message=(
                                    f"Skipping log source entry with missing sourceName "
                                    f"(account={account_id}, region={region}, raw={src!r}). "
                                    f"This may indicate an API schema change or data inconsistency."
                                ),
                                severity="warning",
                            )
                        )
                        continue

                    if not source_version:
                        warnings.append(
                            DiscoveryWarning(
                                api_call="securitylake:ListLogSources",
                                message=(
                                    f"Log source '{source_name}' (account={account_id}, region={region}) "
                                    f"has no sourceVersion — defaulting to '1.0'. "
                                    f"This may indicate an older API response before versioning was introduced."
                                ),
                                severity="warning",
                            )
                        )
                        source_version = "1.0"

                    sources.append(
                        DataLakeSource(
                            source_name=source_name,
                            source_version=source_version,
                            account_id=account_id,
                            region=region,
                            status=SourceStatus.ACTIVE,
                        )
                    )
            completed += 1
            yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="ok")
        except botocore.exceptions.ClientError as exc:
            msg = _sl_error_msg(exc, "securitylake:ListLogSources")
            warnings.append(DiscoveryWarning(api_call="securitylake:ListLogSources", message=msg, severity="error"))
            completed += 1
            yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="error", message=msg)

    # ------------------------------------------------------------------ #
    # Step 6: securitylake:ListSubscribers                                 #
    # ------------------------------------------------------------------ #
    step_name = "ListSubscribers"
    if _check_timeout(step_name):
        completed += 1
        yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="error", message="Timeout")
    else:
        yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="ok")
        try:
            sl_client = get_client("securitylake", session)
            raw_subs = paginate(sl_client, "list_subscribers", "subscribers")
            for sub in raw_subs:
                access_types = sub.get("accessTypes", ["S3"])
                access_type_str = access_types[0] if access_types else "S3"
                source_types = [
                    s.get("awsLogSource", {}).get("sourceName", "")
                    or s.get("customLogSource", {}).get("sourceName", "")
                    for s in sub.get("sources", [])
                ]
                subscribers.append(
                    Subscriber(
                        subscriber_id=sub.get("subscriberId", ""),
                        subscriber_name=sub.get("subscriberName", ""),
                        subscriber_description=sub.get("subscriberDescription"),
                        principal=sub.get("subscriberIdentity", {}).get("principal", sub.get("roleArn", "")),
                        access_type=SubscriberAccessType(access_type_str),
                        source_types=[s for s in source_types if s],
                        region=sub.get("resourceShareRegion", identity.get("region", "")),
                    )
                )
            completed += 1
            yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="ok")
        except botocore.exceptions.ClientError as exc:
            msg = _sl_error_msg(exc, "securitylake:ListSubscribers")
            warnings.append(DiscoveryWarning(api_call="securitylake:ListSubscribers", message=msg, severity="error"))
            completed += 1
            yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="error", message=msg)

    # ------------------------------------------------------------------ #
    # Step 7: organizations:ListAccounts                                   #
    # M-7: Respect max_accounts limit
    # ------------------------------------------------------------------ #
    step_name = "ListAccounts"
    if _check_timeout(step_name):
        completed += 1
        yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="error", message="Timeout")
    else:
        yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="ok")
        try:
            org_client = get_client("organizations", session)
            raw_accounts = paginate(org_client, "list_accounts", "Accounts")
            for acct in raw_accounts:
                if len(org_accounts) >= max_accounts:
                    warnings.append(
                        DiscoveryWarning(
                            api_call="organizations:ListAccounts",
                            message=f"Reached max_accounts limit ({max_accounts}). Some accounts may not be included.",
                            severity="warning",
                        )
                    )
                    break
                org_accounts.append(
                    OrgAccount(
                        account_id=acct.get("Id", ""),
                        name=acct.get("Name", ""),
                        email=acct.get("Email", ""),
                        ou_id=None,
                    )
                )
            completed += 1
            yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="ok")
        except botocore.exceptions.ClientError as exc:
            code = exc.response["Error"]["Code"]
            msg = f"{code}: {exc.response['Error']['Message']}"
            warnings.append(DiscoveryWarning(api_call="organizations:ListAccounts", message=msg, severity="warning"))
            completed += 1
            yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="error", message=msg)

    # ------------------------------------------------------------------ #
    # Step 8: organizations:ListOrganizationalUnitsForParent               #
    # ------------------------------------------------------------------ #
    step_name = "ListOrganizationalUnitsForParent"
    if _check_timeout(step_name):
        completed += 1
        yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="error", message="Timeout")
    else:
        yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="ok")
        try:
            org_client = get_client("organizations", session)
            # Fetch the root first, then list OUs under it
            roots = org_client.list_roots().get("Roots", [])
            for root in roots:
                root_id = root["Id"]
                raw_ous = paginate(
                    org_client,
                    "list_organizational_units_for_parent",
                    "OrganizationalUnits",
                    ParentId=root_id,
                )
                for ou in raw_ous:
                    org_units.append(
                        OrgUnit(
                            id=ou.get("Id", ""),
                            name=ou.get("Name", ""),
                            parent_id=root_id,
                        )
                    )
            completed += 1
            yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="ok")
        except botocore.exceptions.ClientError as exc:
            code = exc.response["Error"]["Code"]
            msg = f"{code}: {exc.response['Error']['Message']}"
            warnings.append(
                DiscoveryWarning(
                    api_call="organizations:ListOrganizationalUnitsForParent",
                    message=msg,
                    severity="warning",
                )
            )
            completed += 1
            yield DiscoveryEvent(step=step_name, completed=completed, total=TOTAL_STEPS, status="error", message=msg)

    # ------------------------------------------------------------------ #
    # Cross-reference Security Lake regions vs CW centralization regions  #
    # ------------------------------------------------------------------ #
    sl_regions = {dl.region for dl in data_lakes}
    unsupported_regions = sorted(sl_regions - set(CW_CENTRALIZATION_REGIONS))
    for region in unsupported_regions:
        warnings.append(
            DiscoveryWarning(
                api_call="region_check",
                message=f"Region '{region}' is not supported by CloudWatch Logs cross-account centralization.",
                severity="warning",
            )
        )

    # ------------------------------------------------------------------ #
    # Build final DiscoveryReport and yield completion event              #
    # ------------------------------------------------------------------ #
    report = DiscoveryReport(
        generated_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        account_id=identity.get("account_id", ""),
        identity_arn=identity.get("arn", ""),
        region=identity.get("region", ""),
        data_lakes=data_lakes,
        sources=sources,
        subscribers=subscribers,
        org_accounts=org_accounts,
        org_units=org_units,
        warnings=warnings,
        unsupported_regions=unsupported_regions,
    )

    yield DiscoveryEvent(
        step="complete",
        completed=TOTAL_STEPS,
        total=TOTAL_STEPS,
        status="ok",
        report=report,
    )
