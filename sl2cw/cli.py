"""Typer CLI entry point for sl2cw."""

from __future__ import annotations

import asyncio
import os
import pathlib
import sys
import webbrowser
from enum import Enum
from typing import Optional

import typer

app = typer.Typer(
    name="sl2cw",
    help="Generate, and optionally deploy, CloudWatch Logs configuration from an existing Amazon Security Lake setup",
    add_completion=False,
    invoke_without_command=True,
)

discover_app = typer.Typer(help="Run the discovery pipeline.")
app.add_typer(discover_app, name="discover")


class FormatChoice(str, Enum):
    cloudformation = "cloudformation"
    cdk = "cdk"
    terraform = "terraform"


class OCSFVersionChoice(str, Enum):
    v1_5 = "v1.5"


# ---------------------------------------------------------------------------
# check-updates command — compare local mappings against AWS docs
# ---------------------------------------------------------------------------


@app.command("check-updates")
def check_updates(
    timeout: int = typer.Option(15, "--timeout", help="HTTP timeout in seconds for fetching AWS docs."),
    auto_add: bool = typer.Option(False, "--auto-add", help="Automatically add skeleton entries for new data sources."),
) -> None:
    """Check AWS documentation for new data sources not yet supported by this tool."""
    from sl2cw.utils.check_updates import check_for_updates, TELEMETRY_RULES_DOC_URL

    typer.echo("Checking AWS documentation for latest supported data sources...")
    typer.echo(f"  Source: {TELEMETRY_RULES_DOC_URL}")
    typer.echo("")

    result = check_for_updates(timeout=timeout)

    if not result.success:
        typer.echo(f"  ⚠ {result.error}", err=True)
        raise typer.Exit(code=1)

    if result.is_current:
        typer.echo("  ✓ All mappings are up to date. No new data sources found.")
        raise typer.Exit(code=0)

    # Report differences
    if result.new_data_sources:
        typer.echo("  ⚠ New data sources found in AWS docs (not yet supported by this tool):")
        for ds in result.new_data_sources:
            typer.echo(f"    + {ds}")
        typer.echo("")

    if result.new_resource_types:
        typer.echo("  ⚠ New ResourceType values in the API (not yet in this tool):")
        for rt in result.new_resource_types:
            typer.echo(f"    + {rt}")
        typer.echo("")

    # Auto-add if requested
    if auto_add and result.new_data_sources:
        from sl2cw.utils.auto_add_sources import auto_add_new_sources

        typer.echo("  Adding skeleton entries to sl2cw/data_sources.py...")
        added = auto_add_new_sources(dry_run=False)
        if added:
            typer.echo(f"  ✓ Added {len(added)} new source(s). Edit data_sources.py to complete the TODO fields.")
            for name in added:
                typer.echo(f"    → {name}")
        else:
            typer.echo("  No sources were added.")
        typer.echo("")
    elif result.new_data_sources and not auto_add:
        typer.echo("  Tip: Run with --auto-add to add skeleton entries automatically.")
        typer.echo("  Action: Update the mappings in sl2cw/data_sources.py to support the new data sources.")
        typer.echo("  Docs:   https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/telemetry-config-rules.html")

    raise typer.Exit(code=2)


# ---------------------------------------------------------------------------
# Default command — start web server and open browser
# ---------------------------------------------------------------------------


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    profile: Optional[str] = typer.Option(
        None, "--profile", help="AWS named profile from ~/.aws/credentials or ~/.aws/config.",
        envvar="AWS_PROFILE",
    ),
    port: int = typer.Option(
        3000, "--port", help="Port to run the web server on.",
        envvar="SL2CW_PORT",
    ),
    no_check_updates: bool = typer.Option(
        False, "--no-check-updates", help="Disable the startup check for new data sources.",
    ),
) -> None:
    """Start the sl2cw web server and open the browser.

    By default, the server runs on port 3000. Use --port or the SL2CW_PORT
    environment variable to specify a different port.
    """
    if ctx.invoked_subcommand is not None:
        return

    # M-10: Set env var if opt-out flag is provided
    if no_check_updates:
        os.environ["_SL2CW_NO_CHECK_UPDATES"] = "1"

    if profile:
        os.environ["AWS_PROFILE"] = profile

    import uvicorn

    # M-3: Set the internal port env var so the server can build CORS origins
    # Must be set BEFORE importing sl2cw.server (which calls create_app() at import time)
    os.environ["_SL2CW_INTERNAL_PORT"] = str(port)

    from sl2cw.server import app as fastapi_app  # noqa: F401

    # Pre-validate credentials before starting the server
    from sl2cw.discovery.client import CredentialError, get_session, validate_credentials
    try:
        session = get_session(None, profile)
        identity = validate_credentials(session)
        typer.echo(
            f"  AWS credentials valid — Account: {identity['account_id']}  "
            f"ARN: {identity['arn']}  Region: {identity['region']}"
        )
    except CredentialError as exc:
        typer.echo(
            f"Error: AWS credential validation failed: {exc}\n\n"
            f"Ensure valid credentials are configured in ~/.aws/credentials or via environment variables.\n"
            f"You can also specify a profile with --profile <name>.",
            err=True,
        )
        raise typer.Exit(code=1)
    except Exception as exc:
        typer.echo(
            f"Error: Unexpected failure during credential validation: {exc}\n\n"
            f"Ensure valid credentials are configured in ~/.aws/credentials or via environment variables.\n"
            f"You can also specify a profile with --profile <name>.",
            err=True,
        )
        raise typer.Exit(code=1)

    # Check if port is available before starting
    import socket
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("localhost", port))
    except OSError:
        typer.echo(
            f"Error: Port {port} is already in use.\n\n"
            f"Either stop the process using port {port}, or specify a different port:\n"
            f"  sl2cw --port <number>\n"
            f"  SL2CW_PORT=<number> sl2cw",
            err=True,
        )
        raise typer.Exit(code=1)
    finally:
        sock.close()

    host = "localhost"
    url = f"http://{host}:{port}"

    typer.echo(f"Starting sl2cw on {url} ...")

    # Open browser after a short delay so the server has time to bind.
    def _open_browser() -> None:
        import time
        time.sleep(1.0)
        webbrowser.open(url)

    import threading
    threading.Thread(target=_open_browser, daemon=True).start()

    uvicorn.run(
        "sl2cw.server:app",
        host=host,
        port=port,
        log_level="info",
    )


# ---------------------------------------------------------------------------
# apply and destroy commands: deploy from the CloudWatch delegated administrator
# ---------------------------------------------------------------------------


def _apply_options(**kw):
    from sl2cw.apply.runner import ApplyOptions, parse_subscriber_args

    subs = parse_subscriber_args(kw.pop("subscriber", []) or [])
    only = kw.pop("only", None)
    return ApplyOptions(only=[x.strip() for x in only.split(",") if x.strip()] if only is not None else None, subscribers=subs, **kw)


@app.command("apply")
def apply_cmd(
    profile: Optional[str] = typer.Option(None, "--profile", help="AWS named profile."),
    region: Optional[str] = typer.Option(None, "--region", help="Region to deploy to. This is also the centralization destination region."),
    scope: Optional[str] = typer.Option(None, "--scope", help="Limit the rules, for example \"AccountId = '123456789012'\"."),
    whole_organization: bool = typer.Option(False, "--whole-organization", help="Apply the rules to every account in the organization."),
    ocsf_version: Optional[OCSFVersionChoice] = typer.Option(None, "--ocsf-version", help="Add OCSF pipelines (v1.5)."),
    do_apply: bool = typer.Option(False, "--apply", help="Create or update the stacks. Without this, only a preview is shown."),
    confirm_account: Optional[str] = typer.Option(None, "--confirm-account", help="Account ID to confirm with --apply (for non-interactive use)."),
    only: Optional[str] = typer.Option(None, "--only", help="Comma-separated template numbers to deploy, for example 01,02."),
    subscriber: Optional[list[str]] = typer.Option(None, "--subscriber", help="NAME=DESTINATION_ARN,ROLE_ARN for a Kinesis subscriber (template 05). Repeatable."),
    wait_for_data_minutes: int = typer.Option(0, "--wait-for-data-minutes", help="For template 04, retry for this long while the logs database does not exist yet."),
    allow_incomplete: bool = typer.Option(False, "--allow-incomplete", help="Continue even if discovery was incomplete."),
    stack_prefix: str = typer.Option("sl2cw", "--stack-prefix", help="Prefix for the CloudFormation stack names."),
) -> None:
    """Preview, then deploy, the CloudWatch configuration from the delegated administrator account.

    Run this from the account that is the CloudWatch delegated administrator for the organization
    and the Security Lake delegated administrator. Without --apply it only previews.
    """
    from sl2cw.apply.runner import run_apply

    try:
        opts = _apply_options(
            profile=profile, region=region, scope=scope, whole_organization=whole_organization,
            ocsf_version=ocsf_version.value if ocsf_version else None, apply=do_apply, confirm_account=confirm_account,
            only=only, subscriber=subscriber, wait_for_data_minutes=wait_for_data_minutes,
            allow_incomplete=allow_incomplete, stack_prefix=stack_prefix,
        )
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=2)
    raise typer.Exit(code=run_apply(opts, echo=typer.echo, prompt=typer.prompt))


@app.command("destroy")
def destroy_cmd(
    profile: Optional[str] = typer.Option(None, "--profile", help="AWS named profile."),
    region: Optional[str] = typer.Option(None, "--region", help="Region the stacks were deployed to."),
    do_apply: bool = typer.Option(False, "--apply", help="Delete the stacks. Without this, only a preview is shown."),
    confirm_account: Optional[str] = typer.Option(None, "--confirm-account", help="Account ID to confirm with --apply."),
    stack_prefix: str = typer.Option("sl2cw", "--stack-prefix", help="Prefix of the CloudFormation stacks to remove."),
) -> None:
    """Remove the stacks created by 'sl2cw apply'. Security Lake is not touched."""
    from sl2cw.apply.runner import ApplyOptions, run_destroy

    opts = ApplyOptions(profile=profile, region=region, apply=do_apply, confirm_account=confirm_account, stack_prefix=stack_prefix)
    raise typer.Exit(code=run_destroy(opts, echo=typer.echo, prompt=typer.prompt))


# ---------------------------------------------------------------------------
# discover subcommand — headless pipeline
# ---------------------------------------------------------------------------


@discover_app.callback(invoke_without_command=True)
def discover(
    ctx: typer.Context,
    headless: bool = typer.Option(False, "--headless", help="Run pipeline without web server."),
    format: FormatChoice = typer.Option(
        FormatChoice.cloudformation, "--format", help="IaC output format."
    ),
    output: pathlib.Path = typer.Option(
        pathlib.Path("./sl2cw-output"),
        "--output",
        help="Directory to write the ZIP and IaC files.",
    ),
    ocsf_version: Optional[OCSFVersionChoice] = typer.Option(
        None, "--ocsf-version", help="OCSF schema version (v1.1 or v1.5); omit to disable."
    ),
    region: Optional[str] = typer.Option(
        None, "--region", help="Override the default AWS region."
    ),
    profile: Optional[str] = typer.Option(
        None, "--profile", help="AWS named profile from ~/.aws/credentials or ~/.aws/config."
    ),
    redact: bool = typer.Option(
        False, "--redact", help="Redact sensitive fields (account IDs, ARNs) in exported JSON."
    ),
    max_accounts: int = typer.Option(
        1000, "--max-accounts", help="Maximum number of organization accounts to list (used for the destination account choices)."
    ),
    discovery_timeout: int = typer.Option(
        300, "--discovery-timeout", help="Discovery timeout in seconds."
    ),
    scope: Optional[str] = typer.Option(
        None,
        "--scope",
        help=(
            "Limit telemetry and centralization rules to part of the organization, "
            "for example \"AccountId = '123456789012'\". Default: the whole organization."
        ),
    ),
) -> None:
    """Run the full discovery and generation pipeline in headless mode."""
    if not headless:
        typer.echo(
            "Use --headless to run the pipeline without the web server, "
            "or run 'sl2cw' (no subcommand) to start the web UI.",
            err=True,
        )
        raise typer.Exit(code=2)

    try:
        exit_code = asyncio.run(
            _run_headless(format, output, ocsf_version, region, profile, redact, max_accounts, discovery_timeout, scope)
        )
    except KeyboardInterrupt:
        typer.echo("Interrupted.", err=True)
        exit_code = 1

    raise typer.Exit(code=exit_code)


async def _run_headless(
    format: FormatChoice,
    output: pathlib.Path,
    ocsf_version: Optional[OCSFVersionChoice],
    region: Optional[str],
    profile: Optional[str],
    redact: bool = False,
    max_accounts: int = 1000,
    discovery_timeout: int = 300,
    scope: Optional[str] = None,
) -> int:
    """Execute the full pipeline and return an exit code (0/1/2)."""
    import botocore.exceptions

    from sl2cw.discovery.client import CredentialError, get_session, validate_credentials
    from sl2cw.discovery.runner import run_discovery
    from sl2cw.generators.cdk import CDKGenerator
    from sl2cw.generators.cloudformation import CloudFormationGenerator
    from sl2cw.generators.packager import package_zip, zip_filename
    from sl2cw.generators.terraform import TerraformGenerator
    from sl2cw.planning.mapper import build_plan
    from sl2cw.planning.models import IaCFormat, OCSFVersion, PlanOptions

    # ------------------------------------------------------------------
    # Step 1: Validate credentials
    # ------------------------------------------------------------------
    typer.echo("Validating AWS credentials...")
    try:
        session = get_session(region, profile)
        identity = validate_credentials(session)
        typer.echo(
            f"  Account: {identity['account_id']}  ARN: {identity['arn']}  Region: {identity['region']}"
        )
    except CredentialError as exc:
        typer.echo(f"Credential validation failed: {exc}", err=True)
        return 2
    except Exception as exc:
        typer.echo(f"Unexpected error during credential validation: {exc}", err=True)
        return 2

    # ------------------------------------------------------------------
    # Step 2: Run discovery
    # ------------------------------------------------------------------
    typer.echo("Running discovery...")
    discovery_report = None
    try:
        async for event in run_discovery(
            region_override=region,
            profile=profile,
            max_accounts=max_accounts,
            timeout_seconds=discovery_timeout,
        ):
            if event.report is not None:
                discovery_report = event.report
                typer.echo(
                    f"  Discovery complete: {len(discovery_report.data_lakes)} data lake(s), "
                    f"{len(discovery_report.sources)} source(s), "
                    f"{len(discovery_report.subscribers)} subscriber(s)."
                )
            elif event.status == "error":
                typer.echo(f"  [warning] Step '{event.step}' failed: {event.message}", err=True)
            else:
                typer.echo(f"  [{event.completed}/{event.total}] {event.step}")
    except botocore.exceptions.ClientError as exc:
        code = exc.response["Error"]["Code"]
        msg = exc.response["Error"]["Message"]
        typer.echo(f"AWS API error during discovery ({code}): {msg}", err=True)
        return 1
    except Exception as exc:
        typer.echo(f"Discovery failed: {exc}", err=True)
        return 1

    if discovery_report is None:
        typer.echo("Discovery did not produce a report.", err=True)
        return 1

    # ------------------------------------------------------------------
    # Step 3: Build plan
    # ------------------------------------------------------------------
    typer.echo("Building generation plan...")
    try:
        iac_format = IaCFormat(format.value)
        ocsf_ver: Optional[OCSFVersion] = None
        if ocsf_version is not None:
            ocsf_ver = OCSFVersion(ocsf_version.value)

        options = PlanOptions(
            iac_format=iac_format,
            ocsf_version=ocsf_ver,
            region_override=region,
            scope=scope,
        )
        plan = build_plan(discovery_report, options)
        typer.echo(
            f"  Plan built: {len(plan.source_mappings)} source mapping(s), "
            f"{len(plan.warnings)} warning(s)."
        )
    except Exception as exc:
        typer.echo(f"Planning failed: {exc}", err=True)
        return 1

    # ------------------------------------------------------------------
    # Step 4: Generate IaC
    # ------------------------------------------------------------------
    typer.echo(f"Generating IaC ({format.value})...")
    try:
        if iac_format == IaCFormat.CDK:
            generator = CDKGenerator()
        elif iac_format == IaCFormat.TERRAFORM:
            generator = TerraformGenerator()
        else:
            generator = CloudFormationGenerator()

        iac_files = generator.generate_all(plan)
        typer.echo(f"  Generated {len(iac_files)} IaC file(s).")
    except Exception as exc:
        typer.echo(f"IaC generation failed: {exc}", err=True)
        return 1

    # ------------------------------------------------------------------
    # Step 5: Package ZIP and write to --output
    # ------------------------------------------------------------------
    typer.echo(f"Packaging ZIP to '{output}'...")
    try:
        output.mkdir(parents=True, exist_ok=True)
        zip_bytes = package_zip(plan, iac_files, discovery_report, redact=redact)
        fname = zip_filename(plan.generated_at)
        zip_path = output / fname
        zip_path.write_bytes(zip_bytes)
        typer.echo(f"  Written: {zip_path}")
    except Exception as exc:
        typer.echo(f"ZIP packaging failed: {exc}", err=True)
        return 1

    # ------------------------------------------------------------------
    # Step 6: Print summary to stdout
    # ------------------------------------------------------------------
    _print_summary(plan, iac_files, zip_path)

    # Check for critical incomplete discovery warnings — exit non-zero so
    # CI/CD pipelines don't silently deploy an incomplete output.
    critical_warnings = [w for w in plan.warnings if w.category == "incomplete_discovery"]
    if critical_warnings:
        typer.echo("", err=True)
        typer.echo("⚠ WARNING: Discovery was incomplete. The output may be missing critical data.", err=True)
        for w in critical_warnings:
            typer.echo(f"  {w.message}", err=True)
        typer.echo("", err=True)
        typer.echo(
            "The ZIP was still generated for inspection, but deploying it as-is could "
            "result in lost subscribers or sources. Fix the access issues and re-run.",
            err=True,
        )
        return 2

    return 0


def _print_summary(plan, iac_files, zip_path: pathlib.Path) -> None:
    """Print a human-readable summary of the generated package to stdout."""
    typer.echo("")
    typer.echo("=" * 60)
    typer.echo("sl2cw Output Package Summary")
    typer.echo("=" * 60)
    typer.echo(f"Generated at : {plan.generated_at}")
    typer.echo(f"IaC format   : {plan.options.iac_format.value}")
    ocsf = plan.options.ocsf_version.value if plan.options.ocsf_version else "disabled"
    typer.echo(f"OCSF version : {ocsf}")
    typer.echo(f"Output ZIP   : {zip_path}")
    typer.echo("")
    typer.echo("IaC files:")
    for f in sorted(iac_files, key=lambda x: x.deployment_order):
        typer.echo(f"  {f.deployment_order:02d}. {f.filename}")
    if plan.warnings:
        typer.echo("")
        typer.echo(f"Warnings ({len(plan.warnings)}):")
        for w in plan.warnings:
            resource = f" [{w.affected_resource}]" if w.affected_resource else ""
            typer.echo(f"  [{w.category}]{resource} {w.message}")
    typer.echo("=" * 60)
