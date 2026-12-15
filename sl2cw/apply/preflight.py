"""Read-only checks that the account running ``sl2cw apply`` is ready to deploy."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from botocore.exceptions import BotoCoreError, ClientError

OK = "ok"
WARN = "warn"
FAIL = "fail"

_NOT_AUTHORIZED_CODES = {"UnauthorizedException", "AccessDeniedException", "AccessDenied"}


@dataclass
class Check:
    name: str
    status: str  # ok | warn | fail
    detail: str
    fix: str = ""


def _code(exc: ClientError) -> str:
    return exc.response.get("Error", {}).get("Code", "")


def check_identity(session: Any) -> tuple[Optional[str], Check]:
    try:
        ident = session.client("sts").get_caller_identity()
    except (ClientError, BotoCoreError) as exc:
        return None, Check("AWS credentials", FAIL, f"Could not validate credentials: {exc}", "Check your profile or environment credentials.")
    return ident["Account"], Check("AWS credentials", OK, f"Account {ident['Account']} ({ident['Arn']})")


def check_cloudformation(session: Any, stack_prefix: str) -> Check:
    try:
        session.client("cloudformation").describe_stacks(StackName=f"{stack_prefix}-preflight-probe")
    except ClientError as exc:
        # A missing stack answers with ValidationError, which proves we can call the API.
        if _code(exc) == "ValidationError":
            return Check("CloudFormation access", OK, "Can call CloudFormation in this region")
        return Check("CloudFormation access", FAIL, f"CloudFormation call failed ({_code(exc)}): {exc}", "Grant cloudformation:* on the sl2cw stacks and the resource permissions in the README.")
    except BotoCoreError as exc:
        return Check("CloudFormation access", FAIL, str(exc))
    return Check("CloudFormation access", OK, "Can call CloudFormation in this region")


def check_organization_access(session: Any) -> Check:
    """The ObservabilityAdmin organization APIs only answer for the management account
    or a CloudWatch delegated administrator."""
    try:
        session.client("observabilityadmin").list_centralization_rules_for_organization()
    except ClientError as exc:
        if _code(exc) in _NOT_AUTHORIZED_CODES:
            return Check(
                "Delegated administrator",
                FAIL,
                "This account cannot manage organization telemetry rules. It is neither the organization management account nor a CloudWatch delegated administrator.",
                "From the management account, register this account as the delegated administrator for observabilityadmin.amazonaws.com, then run sl2cw from it.",
            )
        return Check("Delegated administrator", FAIL, f"Organization API call failed ({_code(exc)}): {exc}")
    except BotoCoreError as exc:
        return Check("Delegated administrator", FAIL, str(exc))
    return Check("Delegated administrator", OK, "This account can manage organization telemetry and centralization rules")


def check_telemetry_evaluation(session: Any) -> Check:
    try:
        status = session.client("observabilityadmin").get_telemetry_evaluation_status_for_organization().get("Status", "UNKNOWN")
    except ClientError as exc:
        return Check("Telemetry configuration", FAIL, f"Could not read the status ({_code(exc)}): {exc}")
    except BotoCoreError as exc:
        return Check("Telemetry configuration", FAIL, str(exc))
    if status == "RUNNING":
        return Check("Telemetry configuration", OK, "Organization telemetry configuration is running")
    fix = (
        "From the management account, turn on telemetry configuration for the organization (CloudWatch console, Settings, "
        "Telemetry config), or run: aws observabilityadmin start-telemetry-evaluation-for-organization"
    )
    if status == "FAILED_START":
        fix += ". The first attempt can fail while service-linked roles are created; run it again."
    if status in {"STARTING"}:
        return Check("Telemetry configuration", WARN, "Organization telemetry configuration is still starting", "Wait a few minutes and run again.")
    return Check("Telemetry configuration", FAIL, f"Organization telemetry configuration status is {status}", fix)


def check_lake_formation(session: Any) -> Check:
    try:
        settings = session.client("lakeformation").get_data_lake_settings()["DataLakeSettings"]
    except (ClientError, BotoCoreError) as exc:
        return Check("Lake Formation permission version", WARN, f"Could not read Lake Formation settings: {exc}")
    version = str(settings.get("Parameters", {}).get("CROSS_ACCOUNT_VERSION", "1"))
    try:
        ok = int(version) >= 4
    except ValueError:
        ok = False
    if ok:
        return Check("Lake Formation permission version", OK, f"Version {version}")
    return Check(
        "Lake Formation permission version",
        WARN,
        f"Version {version}. Sharing S3 Tables with Lake Formation subscribers is documented to need version 4 or higher.",
        "In the Lake Formation console, Settings, set the cross-account permission version to 4 before deploying template 04.",
    )


def run_preflight(session: Any, stack_prefix: str, needs_lake_formation: bool) -> tuple[Optional[str], list[Check]]:
    account, ident_check = check_identity(session)
    checks = [ident_check]
    if account is None:
        return None, checks
    checks.append(check_cloudformation(session, stack_prefix))
    checks.append(check_organization_access(session))
    if checks[-1].status == OK:
        checks.append(check_telemetry_evaluation(session))
    if needs_lake_formation:
        checks.append(check_lake_formation(session))
    return account, checks


def has_failures(checks: list[Check]) -> bool:
    return any(c.status == FAIL for c in checks)
