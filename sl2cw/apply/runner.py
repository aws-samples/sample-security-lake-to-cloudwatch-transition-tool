"""Orchestration for ``sl2cw apply`` and ``sl2cw destroy``.

Flow for apply: preflight checks, read-only discovery, plan, generate the CloudFormation
templates, then preview every stack with a change set. Only with ``apply=True`` and a
matching account confirmation are the stacks created or updated, in template order.
"""

from __future__ import annotations

import asyncio
import re
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from sl2cw.apply.cfn import CfnDeployer, ChangeSetInfo, StackError, StackSpec
from sl2cw.apply.preflight import FAIL, OK, WARN, Check, has_failures, run_preflight

# template file prefix -> (stack suffix, label, capabilities)
_TEMPLATES: dict[str, tuple[str, str, list[str]]] = {
    "01": ("telemetry", "Telemetry enablement rules", []),
    "02": ("centralization", "Centralization rules and S3 Tables integration", ["CAPABILITY_IAM"]),
    "03": ("ocsf-pipelines", "OCSF pipelines", ["CAPABILITY_IAM"]),
    "04": ("s3-tables-access", "S3 Tables query access (Lake Formation)", ["CAPABILITY_NAMED_IAM"]),
    "05": ("subscription-filters", "Subscription filters", []),
}

_DATABASE_NOT_FOUND = "Database not found"
# Lake Formation needs a minute or two after the catalog is created before it can reach the table buckets.
_FEDERATION_NOT_READY = "FederationSourceException"
_FEDERATION_WAIT_SECONDS = 10 * 60
_FEDERATION_RETRY_SECONDS = 60
_PREFIX_RE = re.compile(r"^[A-Za-z][A-Za-z0-9-]{0,30}$")


@dataclass
class ApplyOptions:
    profile: Optional[str] = None
    region: Optional[str] = None
    scope: Optional[str] = None
    whole_organization: bool = False
    ocsf_version: Optional[str] = None
    apply: bool = False
    confirm_account: Optional[str] = None
    only: Optional[list[str]] = None
    subscribers: dict[str, tuple[str, str]] = field(default_factory=dict)
    wait_for_data_minutes: int = 0
    allow_incomplete: bool = False
    stack_prefix: str = "sl2cw"
    max_accounts: int = 1000
    discovery_timeout: int = 300

    def __post_init__(self) -> None:
        # Whitespace-only text is not a scope. Treating it as one would silently mean "everything".
        self.scope = (self.scope or "").strip() or None
        self.confirm_account = self.confirm_account.strip() if self.confirm_account is not None else None


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def parse_subscriber_args(values: list[str]) -> dict[str, tuple[str, str]]:
    """Parse ``NAME=DESTINATION_ARN,ROLE_ARN`` options."""
    out: dict[str, tuple[str, str]] = {}
    for raw in values:
        name, sep, rest = raw.partition("=")
        dest, comma, role = rest.partition(",")
        if not (name.strip() and sep and comma and dest.strip() and role.strip()):
            raise ValueError(f"Invalid --subscriber value {raw!r}. Use NAME=DESTINATION_ARN,ROLE_ARN.")
        out[name.strip()] = (dest.strip(), role.strip())
    return out


def validate_options(opts: ApplyOptions) -> Optional[str]:
    """Return an error message when the options are unsafe or incomplete, else None."""
    if not opts.scope and not opts.whole_organization:
        return (
            "Choose where the rules apply. Pass --scope \"AccountId = '123456789012'\" to start with one account, "
            "or --whole-organization to apply to every account in the organization."
        )
    if opts.scope and opts.whole_organization:
        return "Use either --scope or --whole-organization, not both."
    if not _PREFIX_RE.match(opts.stack_prefix or ""):
        return "--stack-prefix must start with a letter and use only letters, digits and hyphens (31 characters at most)."
    if opts.only is not None and not opts.only:
        return "--only needs at least one template number, for example --only 01,02."
    if opts.only:
        bad = [k for k in opts.only if k not in _TEMPLATES]
        if bad:
            return f"Unknown template number(s) in --only: {', '.join(bad)}. Use 01 to 05."
    return None


def _print_checks(echo: Callable[[str], None], checks: list[Check]) -> None:
    marks = {OK: "OK  ", WARN: "WARN", FAIL: "FAIL"}
    for c in checks:
        echo(f"  [{marks[c.status]}] {c.name}: {c.detail}")
        if c.fix and c.status != OK:
            echo(f"         Fix: {c.fix}")


def _build_specs(
    files: list[Any],
    deployer: CfnDeployer,
    opts: ApplyOptions,
    account: str,
    plan: Any,
    echo: Callable[[str], None],
) -> tuple[list[StackSpec], list[str]]:
    """Return the stacks to deploy and a list of templates skipped (with the reason)."""
    specs: list[StackSpec] = []
    skipped: list[str] = []
    for f in sorted(files, key=lambda x: x.deployment_order):
        key = f.filename[:2]
        if key not in _TEMPLATES or not f.filename.endswith(".yaml"):
            continue
        if opts.only and key not in opts.only:
            continue
        suffix, label, caps = _TEMPLATES[key]
        params: dict[str, str] = {}
        if key == "04":
            params["DestinationAccountId"] = account
        if key == "05":
            template_params = deployer.template_parameters(f.content)
            params, missing = _subscriber_parameters(template_params, plan, opts.subscribers)
            if missing:
                names = ", ".join(sorted(missing))
                echo(
                    "  Skipping template 05 (subscription filters): provide a Kinesis stream and IAM role for "
                    f"{names} with --subscriber NAME=DESTINATION_ARN,ROLE_ARN."
                )
                skipped.append(f"05 ({label}): no --subscriber values for {names}")
                continue
        specs.append(StackSpec(key, label, f"{opts.stack_prefix}-{suffix}", f.content, params, caps))
    return specs, skipped


def _subscriber_parameters(
    template_params: list[str], plan: Any, provided: dict[str, tuple[str, str]]
) -> tuple[dict[str, str], set[str]]:
    """Match --subscriber values to the DestinationArn* and RoleArn* template parameters.

    The CloudFormation generator names the parameters after the subscriber, with
    punctuation removed and a number added when two names collapse to the same text.
    This repeats that naming so each subscriber gets its own parameters.
    """
    from sl2cw.generators.cloudformation import _safe_id
    from sl2cw.generators.sanitize import unique_id

    by_norm = {_norm(name): vals for name, vals in provided.items()}
    params: dict[str, str] = {}
    missing: set[str] = set()
    used: set[str] = set()
    for sm in plan.subscriber_mappings:
        if sm.delivery_mechanism not in ("KINESIS_STREAMS", "KINESIS_FIREHOSE"):
            continue
        suffix = unique_id(_safe_id(sm.subscriber_name), used)
        vals = by_norm.get(_norm(sm.subscriber_name))
        if vals is None:
            missing.add(sm.subscriber_name)
            continue
        params[f"DestinationArn{suffix}"], params[f"RoleArn{suffix}"] = vals
    # Only pass parameters the template declares.
    params = {k: v for k, v in params.items() if k in set(template_params)}
    return params, missing


def _unknown_subscribers(plan: Any, provided: dict[str, tuple[str, str]]) -> list[str]:
    """--subscriber names that match no Kinesis subscriber in the plan (usually a typo)."""
    known = {
        _norm(sm.subscriber_name)
        for sm in plan.subscriber_mappings
        if sm.delivery_mechanism in ("KINESIS_STREAMS", "KINESIS_FIREHOSE")
    }
    return sorted(name for name in provided if _norm(name) not in known)


def _confirm(
    opts: ApplyOptions,
    account: str,
    region: str,
    echo: Callable[[str], None],
    prompt: Callable[[str], str],
    *,
    action: str,
    where: Optional[str],
) -> bool:
    echo("")
    echo(f"About to {action} in:")
    echo(f"  Account: {account}")
    echo(f"  Region:  {region}")
    if where:
        echo(f"  Rules apply to: {where}")
    if opts.confirm_account is not None:
        return opts.confirm_account == account
    if not sys.stdin.isatty():
        echo("Not an interactive terminal. Pass --confirm-account " + account + " to proceed.")
        return False
    return prompt(f"Type the account ID ({account}) to continue: ").strip() == account


async def _discover(opts: ApplyOptions, echo: Callable[[str], None]) -> Any:
    from sl2cw.discovery.runner import run_discovery

    report = None
    async for event in run_discovery(
        region_override=opts.region,
        profile=opts.profile,
        max_accounts=opts.max_accounts,
        timeout_seconds=opts.discovery_timeout,
    ):
        if event.report is not None:
            report = event.report
        elif event.status == "error":
            echo(f"  [warning] Step '{event.step}' failed: {event.message}")
    return report


def run_apply(
    opts: ApplyOptions,
    *,
    echo: Callable[[str], None] = print,
    prompt: Callable[[str], str] = input,
    session_factory: Optional[Callable[[], Any]] = None,
    discover: Optional[Callable[[ApplyOptions, Callable[[str], None]], Any]] = None,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Return 0 on success, 1 on a deployment failure, 2 on bad options or failed prerequisites,
    130 when interrupted."""
    from sl2cw.discovery.client import get_session
    from sl2cw.generators.cloudformation import CloudFormationGenerator
    from sl2cw.planning.mapper import build_plan
    from sl2cw.planning.models import IaCFormat, OCSFVersion, PlanOptions

    error = validate_options(opts)
    if error:
        echo(error)
        return 2

    try:
        session = session_factory() if session_factory else get_session(opts.region, opts.profile)
    except Exception as exc:  # noqa: BLE001 - bad profile, unreadable config, and so on
        echo(f"Could not create an AWS session: {exc}")
        return 2
    region = getattr(session, "region_name", None) or opts.region
    if not region:
        echo("No AWS region. Pass --region, set AWS_REGION, or configure a default region.")
        return 2

    echo("Checking prerequisites...")
    account, checks = run_preflight(session, opts.stack_prefix, needs_lake_formation=True)
    _print_checks(echo, checks)
    if account is None or has_failures(checks):
        echo("Prerequisites are not met. Nothing was changed.")
        return 2

    echo("Running discovery (read-only)...")
    try:
        report = (discover or (lambda o, e: asyncio.run(_discover(o, e))))(opts, echo)
    except Exception as exc:  # noqa: BLE001 - surface any discovery failure plainly
        echo(f"Discovery failed: {exc}")
        return 1
    if report is None:
        echo("Discovery did not produce a report.")
        return 1

    plan_options = PlanOptions(
        iac_format=IaCFormat.CLOUDFORMATION,
        ocsf_version=OCSFVersion(opts.ocsf_version) if opts.ocsf_version else None,
        region_override=opts.region,
        destination_account_id=account,
        destination_region=region,
        scope=opts.scope,
    )
    plan = build_plan(report, plan_options)
    # The scope the user asked for must be the scope in the templates. Never fall back to "everything".
    if plan.options.scope != opts.scope:
        echo("Internal check failed: the scope in the plan does not match the scope you asked for. Nothing was changed.")
        return 2
    incomplete = [w for w in plan.warnings if w.category == "incomplete_discovery"]
    if incomplete and not opts.allow_incomplete:
        for w in incomplete:
            echo(f"  {w.message}")
        echo("Discovery was incomplete, so the templates could drop sources or subscribers. Nothing was changed. "
             "Fix the access issue and run again (or pass --allow-incomplete to accept the risk).")
        return 2
    if not plan.source_mappings:
        echo("Discovery found no Security Lake sources. Nothing to deploy.")
        return 2
    unknown = _unknown_subscribers(plan, opts.subscribers)
    if unknown:
        echo("These --subscriber names match no Kinesis subscriber in Security Lake: " + ", ".join(unknown) + ". Nothing was changed.")
        return 2

    files = CloudFormationGenerator().generate_all(plan)
    deployer = CfnDeployer(session.client("cloudformation"), echo=echo, sleep=sleep)
    try:
        specs, skipped = _build_specs(files, deployer, opts, account, plan, echo)
    except StackError as exc:
        echo(str(exc))
        return 1
    if not specs:
        echo("No templates selected.")
        return 2

    where = opts.scope or "the whole organization"
    echo("")
    echo(f"Plan: {len(plan.source_mappings)} source mapping(s) across {len({s.region for s in plan.source_mappings})} region(s).")
    echo(f"Rules apply to: {where}")
    echo("Stacks: " + ", ".join(f"{s.stack_name} ({s.key})" for s in specs))

    echo("")
    echo("Previewing changes (change sets, and the empty stack CloudFormation needs for a new one, are created and removed; nothing is deployed)...")
    current: Optional[tuple[StackSpec, ChangeSetInfo]] = None
    try:
        for spec in specs:
            info = deployer.create_change_set(spec, preview=True)
            current = (spec, info)
            if info.preview_only:
                echo(f"- {spec.key} {spec.label} [{spec.stack_name}]: replace")
            else:
                echo(f"- {spec.key} {spec.label} [{spec.stack_name}]: " + ("no changes" if info.empty else f"{info.change_type.lower()}, {len(info.changes)} change(s)"))
            for line in info.changes[:25]:
                echo(f"    {line}")
            if len(info.changes) > 25:
                echo(f"    ... and {len(info.changes) - 25} more")
            deployer.discard_preview(spec, info)
            current = None
    except StackError as exc:
        echo(f"Preview failed: {exc}")
        return 1
    except KeyboardInterrupt:
        if current:
            deployer.discard_preview(*current)
        echo("Interrupted. Preview change sets were removed. Nothing was deployed.")
        return 130

    if skipped:
        echo("")
        echo("Skipped: " + "; ".join(skipped))

    if not opts.apply:
        echo("")
        echo("This was a preview. Nothing was deployed.")
        echo(f"To deploy, run again with --apply --confirm-account {account}")
        return 0

    if not _confirm(opts, account, region, echo, prompt, action="create or update CloudFormation stacks", where=where if opts.scope else "THE WHOLE ORGANIZATION"):
        echo("Confirmation did not match. Nothing was deployed.")
        return 2

    echo("")
    echo("Deploying...")
    deployed: list[str] = []
    try:
        for spec in specs:
            echo(f"- {spec.key} {spec.label}")
            try:
                result = _deploy_one(deployer, spec, opts, echo, sleep)
            except StackError as exc:
                echo(f"  FAILED: {exc}")
                if deployed:
                    echo("  Already deployed: " + ", ".join(deployed))
                echo("  Nothing after this step was deployed. Fix the cause and run again; finished stacks show no changes.")
                return 1
            echo(f"  {result}")
            deployed.append(spec.stack_name)
    except KeyboardInterrupt:
        echo("Interrupted. A stack operation that already started keeps running in CloudFormation; check the console before running again.")
        return 130

    echo("")
    if skipped:
        echo("Skipped: " + "; ".join(skipped))
    echo("Done. Next steps:")
    echo("  - Check that logs arrive in the destination log groups before changing downstream consumers.")
    echo("  - Security Lake keeps running. You pay ingestion on both until you decide what to turn off.")
    echo("  - To remove what sl2cw created, run: sl2cw destroy (preview), then add --apply.")
    return 0


def _deploy_one(
    deployer: CfnDeployer, spec: StackSpec, opts: ApplyOptions, echo: Callable[[str], None], sleep: Callable[[float], None]
) -> str:
    """Deploy one stack. Template 04 can wait for data to arrive and retry."""
    deadline = time.monotonic() + opts.wait_for_data_minutes * 60
    federation_deadline = time.monotonic() + _FEDERATION_WAIT_SECONDS
    while True:
        info = deployer.create_change_set(spec)
        try:
            return deployer.execute(spec, info)
        except StackError as exc:
            if spec.key == "04" and _FEDERATION_NOT_READY in str(exc) and time.monotonic() < federation_deadline:
                echo("  Lake Formation cannot reach the table buckets yet (this settles within a few minutes). Retrying in 1 minute...")
                _remove_failed(deployer, spec)
                sleep(_FEDERATION_RETRY_SECONDS)
                continue
            database_missing = spec.key == "04" and _DATABASE_NOT_FOUND in str(exc)
            if not database_missing:
                raise
            if time.monotonic() >= deadline:
                raise StackError(
                    f"{exc} The logs database appears only after log data has flowed through the S3 Tables integration. "
                    "Wait for data, then run again with --only 04 (or pass --wait-for-data-minutes)."
                ) from exc
            echo("  The logs database does not exist yet. Waiting 5 minutes for data to arrive, then retrying...")
            _remove_failed(deployer, spec)
            sleep(300)


def _remove_failed(deployer: CfnDeployer, spec: StackSpec) -> None:
    stack = deployer.describe_stack(spec.stack_name)
    if stack and stack["StackStatus"] in {"ROLLBACK_COMPLETE", "CREATE_FAILED"} and deployer.is_owned(stack):
        deployer.delete_stack(spec.stack_name)


def run_destroy(
    opts: ApplyOptions,
    *,
    echo: Callable[[str], None] = print,
    prompt: Callable[[str], str] = input,
    session_factory: Optional[Callable[[], Any]] = None,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Delete the stacks sl2cw created, in reverse order. Preview unless ``opts.apply``."""
    from sl2cw.discovery.client import get_session

    if not _PREFIX_RE.match(opts.stack_prefix or ""):
        echo("--stack-prefix must start with a letter and use only letters, digits and hyphens (31 characters at most).")
        return 2
    try:
        session = session_factory() if session_factory else get_session(opts.region, opts.profile)
    except Exception as exc:  # noqa: BLE001
        echo(f"Could not create an AWS session: {exc}")
        return 2
    region = getattr(session, "region_name", None) or opts.region
    if not region:
        echo("No AWS region. Pass --region, set AWS_REGION, or configure a default region.")
        return 2
    account, checks = run_preflight(session, opts.stack_prefix, needs_lake_formation=False)
    _print_checks(echo, [c for c in checks if c.name in {"AWS credentials", "CloudFormation access"}])
    if account is None or any(c.status == FAIL and c.name in {"AWS credentials", "CloudFormation access"} for c in checks):
        echo("Prerequisites are not met. Nothing was changed.")
        return 2

    deployer = CfnDeployer(session.client("cloudformation"), echo=echo, sleep=sleep)
    found: list[str] = []
    foreign: list[str] = []
    try:
        for key in sorted(_TEMPLATES, reverse=True):
            name = f"{opts.stack_prefix}-{_TEMPLATES[key][0]}"
            stack = deployer.describe_stack(name)
            if not stack:
                continue
            (found if deployer.is_owned(stack) else foreign).append(name)
    except StackError as exc:
        echo(str(exc))
        return 1
    for name in foreign:
        echo(f"Leaving {name} alone: it was not created by sl2cw.")
    if not found:
        echo(f"No sl2cw stacks found in {account} / {region} with the prefix {opts.stack_prefix}.")
        return 0
    echo("")
    echo("These stacks would be deleted, in this order:")
    for name in found:
        echo(f"  {name}")
    echo("")
    echo("Deleting the rules stops new telemetry collection. Resources the rules created in member accounts, such as")
    echo("VPC flow logs and the log groups that received data, are not deleted and must be removed separately.")
    echo("Security Lake is not touched.")
    if not opts.apply:
        echo(f"\nThis was a preview. To delete, run again with --apply --confirm-account {account}")
        return 0
    if not _confirm(opts, account, region, echo, prompt, action="DELETE CloudFormation stacks", where=None):
        echo("Confirmation did not match. Nothing was deleted.")
        return 2
    try:
        for name in found:
            echo(f"- deleting {name}")
            try:
                deployer.delete_stack(name)
            except StackError as exc:
                echo(f"  FAILED: {exc}")
                return 1
    except KeyboardInterrupt:
        echo("Interrupted. A deletion that already started keeps running in CloudFormation.")
        return 130
    echo("Done.")
    return 0
