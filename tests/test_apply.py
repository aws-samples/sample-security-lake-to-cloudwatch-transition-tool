"""Tests for sl2cw apply and destroy, using in-memory fakes for AWS."""

from __future__ import annotations

from typing import Any, Optional

import pytest
from botocore.exceptions import ClientError

from sl2cw.apply import runner
from sl2cw.apply.cfn import CfnDeployer, StackError, StackSpec
from sl2cw.apply.preflight import FAIL, OK, WARN, check_organization_access, check_telemetry_evaluation, run_preflight
from sl2cw.apply.runner import ApplyOptions, parse_subscriber_args, run_apply, run_destroy, validate_options
from sl2cw.discovery.models import (
    DataLakeRegion,
    DataLakeSource,
    DiscoveryReport,
    EncryptionConfig,
    EncryptionType,
    LifecycleConfig,
    ReplicationConfig,
    SourceStatus,
    Subscriber,
    SubscriberAccessType,
)

ACCOUNT = "111122223333"


def _err(code: str, msg: str = "boom") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": msg}}, "Op")


# --- fakes ------------------------------------------------------------------


class FakeCfn:
    """A tiny CloudFormation: change sets, stacks, events, and scripted failures."""

    def __init__(self) -> None:
        self.stacks: dict[str, str] = {}
        self.change_sets: dict[tuple[str, str], dict] = {}
        self.executed: list[str] = []
        self.deleted: list[str] = []
        self.created_params: dict[str, dict] = {}
        self.fail_create: dict[str, list[str]] = {}  # stack -> list of failure reasons (one per attempt)
        self.no_changes: set[str] = set()
        self.events: dict[str, list[dict]] = {}

    def describe_stacks(self, StackName: str):
        if StackName not in self.stacks:
            raise _err("ValidationError", f"Stack {StackName} does not exist")
        return {"Stacks": [{"StackStatus": self.stacks[StackName]}]}

    def validate_template(self, TemplateBody: str):
        import re

        return {"Parameters": [{"ParameterKey": m} for m in re.findall(r"^  ((?:DestinationArn|RoleArn|DestinationAccountId|DestinationRegion)\w*):", TemplateBody, re.M)]}

    def create_change_set(self, **kw):
        name, stack = kw["ChangeSetName"], kw["StackName"]
        if kw["ChangeSetType"] == "CREATE":
            self.stacks[stack] = "REVIEW_IN_PROGRESS"
        self.change_sets[(stack, name)] = kw
        self.created_params[stack] = {p["ParameterKey"]: p["ParameterValue"] for p in kw["Parameters"]}

    def describe_change_set(self, StackName: str, ChangeSetName: str):
        kw = self.change_sets[(StackName, ChangeSetName)]
        if StackName in self.no_changes and kw["ChangeSetType"] == "UPDATE":
            return {"Status": "FAILED", "StatusReason": "The submitted information didn't contain changes."}
        return {"Status": "CREATE_COMPLETE", "Changes": [{"ResourceChange": {"Action": "Add", "LogicalResourceId": "Thing", "ResourceType": "AWS::X::Y"}}]}

    def delete_change_set(self, StackName: str, ChangeSetName: str):
        self.change_sets.pop((StackName, ChangeSetName), None)

    def execute_change_set(self, StackName: str, ChangeSetName: str):
        self.executed.append(StackName)
        reasons = self.fail_create.get(StackName)
        if reasons:
            reason = reasons.pop(0)
            self.stacks[StackName] = "ROLLBACK_COMPLETE"
            self.events[StackName] = [{"ResourceStatus": "CREATE_FAILED", "LogicalResourceId": "R", "ResourceStatusReason": reason}]
        else:
            self.stacks[StackName] = "CREATE_COMPLETE"

    def describe_stack_events(self, StackName: str):
        return {"StackEvents": self.events.get(StackName, [])}

    def delete_stack(self, StackName: str):
        self.deleted.append(StackName)
        self.stacks.pop(StackName, None)


class FakeSession:
    def __init__(self, cfn: FakeCfn, *, delegated_admin: bool = True, evaluation: str = "RUNNING", lf_version: str = "4") -> None:
        self.cfn = cfn
        self.region_name = "us-east-1"
        self.delegated_admin = delegated_admin
        self.evaluation = evaluation
        self.lf_version = lf_version

    def client(self, name: str):
        outer = self

        class _Sts:
            def get_caller_identity(self):
                return {"Account": ACCOUNT, "Arn": f"arn:aws:sts::{ACCOUNT}:assumed-role/Admin/x"}

        class _Obs:
            def list_centralization_rules_for_organization(self):
                if not outer.delegated_admin:
                    raise _err("UnauthorizedException")
                return {"CentralizationRuleSummaries": []}

            def get_telemetry_evaluation_status_for_organization(self):
                return {"Status": outer.evaluation}

        class _Lf:
            def get_data_lake_settings(self):
                return {"DataLakeSettings": {"Parameters": {"CROSS_ACCOUNT_VERSION": outer.lf_version}}}

        return {"sts": _Sts(), "observabilityadmin": _Obs(), "lakeformation": _Lf(), "cloudformation": self.cfn}[name]


def _report(with_kinesis: bool = False, with_lf: bool = False) -> DiscoveryReport:
    subs = []
    if with_kinesis:
        subs.append(Subscriber(subscriber_id="s1", subscriber_name="Tap Test", principal=ACCOUNT, access_type=SubscriberAccessType.S3, source_types=["CLOUD_TRAIL_MGMT"], region="us-east-1"))
    if with_lf:
        subs.append(Subscriber(subscriber_id="s2", subscriber_name="Detective", principal=ACCOUNT, access_type=SubscriberAccessType.LAKEFORMATION, source_types=["VPC_FLOW"], region="us-east-1"))
    return DiscoveryReport(
        generated_at="2026-01-01T00:00:00+00:00",
        account_id=ACCOUNT,
        identity_arn=f"arn:aws:iam::{ACCOUNT}:role/x",
        region="us-east-1",
        data_lakes=[DataLakeRegion(region="us-east-1", s3_bucket_arn="arn:aws:s3:::b", encryption=EncryptionConfig(type=EncryptionType.S3_MANAGED_KEY), lifecycle=LifecycleConfig(expiration_days=90), replication=ReplicationConfig())],
        sources=[
            DataLakeSource(source_name=n, source_version="2.0", account_id=ACCOUNT, region="us-east-1", status=SourceStatus.ACTIVE)
            for n in ("VPC_FLOW", "CLOUD_TRAIL_MGMT", "ROUTE53")
        ],
        subscribers=subs,
        org_accounts=[],
        org_units=[],
    )


def _run(opts: ApplyOptions, cfn: FakeCfn, report: Optional[DiscoveryReport] = None, **session_kw):
    out: list[str] = []
    session = FakeSession(cfn, **session_kw)
    code = run_apply(
        opts,
        echo=out.append,
        prompt=lambda _p: "",
        session_factory=lambda: session,
        discover=lambda o, e: report or _report(),
        sleep=lambda _s: None,
    )
    return code, "\n".join(out)


def _opts(**kw: Any) -> ApplyOptions:
    base: dict[str, Any] = dict(scope="AccountId = '999999999999'")
    base.update(kw)
    return ApplyOptions(**base)


# --- option validation --------------------------------------------------------


def test_scope_or_whole_organization_is_required():
    assert "Choose where" in validate_options(ApplyOptions())
    assert validate_options(ApplyOptions(whole_organization=True)) is None
    assert "not both" in validate_options(ApplyOptions(scope="x", whole_organization=True))
    assert "Unknown template" in validate_options(ApplyOptions(scope="x", only=["09"]))


def test_parse_subscriber_args():
    assert parse_subscriber_args(["Tap Test=arn:aws:kinesis:us-east-1:1:stream/s,arn:aws:iam::1:role/r"]) == {
        "Tap Test": ("arn:aws:kinesis:us-east-1:1:stream/s", "arn:aws:iam::1:role/r")
    }
    with pytest.raises(ValueError):
        parse_subscriber_args(["no-equals"])
    with pytest.raises(ValueError):
        parse_subscriber_args(["name=onlyone"])


# --- preflight ---------------------------------------------------------------


def test_not_delegated_admin_is_a_failure_with_a_fix():
    check = check_organization_access(FakeSession(FakeCfn(), delegated_admin=False))
    assert check.status == FAIL and "delegated administrator" in check.fix.lower()


@pytest.mark.parametrize(
    "status,expected",
    [("RUNNING", OK), ("NOT_STARTED", FAIL), ("FAILED_START", FAIL), ("STARTING", WARN)],
)
def test_telemetry_evaluation_statuses(status, expected):
    assert check_telemetry_evaluation(FakeSession(FakeCfn(), evaluation=status)).status == expected


def test_failed_start_hint_mentions_running_it_again():
    assert "again" in check_telemetry_evaluation(FakeSession(FakeCfn(), evaluation="FAILED_START")).fix


def test_preflight_stops_when_not_authorized_and_changes_nothing():
    cfn = FakeCfn()
    code, out = _run(_opts(), cfn, delegated_admin=False)
    assert code == 2 and "Nothing was changed" in out
    assert not cfn.change_sets and not cfn.executed and not cfn.stacks


def test_preflight_lake_formation_version_is_a_warning_only():
    _, checks = run_preflight(FakeSession(FakeCfn(), lf_version="2"), "sl2cw", needs_lake_formation=True)
    lf = [c for c in checks if "Lake Formation" in c.name][0]
    assert lf.status == WARN


# --- preview ------------------------------------------------------------------


def test_preview_deploys_nothing_and_leaves_no_stacks():
    cfn = FakeCfn()
    code, out = _run(_opts(), cfn)
    assert code == 0
    assert "This was a preview" in out and f"--confirm-account {ACCOUNT}" in out
    assert not cfn.executed
    assert not cfn.stacks and not cfn.change_sets  # preview artifacts are removed
    assert "sl2cw-telemetry" in out and "sl2cw-centralization" in out


def test_missing_scope_blocks_everything():
    cfn = FakeCfn()
    code, out = _run(ApplyOptions(), cfn)
    assert code == 2 and "Choose where" in out
    assert not cfn.change_sets


# --- apply --------------------------------------------------------------------


def test_apply_with_wrong_confirmation_deploys_nothing():
    cfn = FakeCfn()
    code, out = _run(_opts(apply=True, confirm_account="000000000000"), cfn)
    assert code == 2 and "Confirmation did not match" in out
    assert not cfn.executed


def test_apply_deploys_in_template_order_with_the_destination_set():
    cfn = FakeCfn()
    code, out = _run(_opts(apply=True, confirm_account=ACCOUNT), cfn, report=_report(with_lf=True))
    assert code == 0, out
    assert cfn.executed == ["sl2cw-telemetry", "sl2cw-centralization", "sl2cw-s3-tables-access"]
    assert cfn.created_params["sl2cw-s3-tables-access"] == {"DestinationAccountId": ACCOUNT}
    # The centralization template carries the destination, so it takes no parameters.
    assert cfn.created_params["sl2cw-centralization"] == {}


def test_apply_stops_at_the_first_failure():
    cfn = FakeCfn()
    cfn.fail_create["sl2cw-centralization"] = ["Invalid scope selection criteria"]
    code, out = _run(_opts(apply=True, confirm_account=ACCOUNT), cfn, report=_report(with_lf=True))
    assert code == 1
    assert "Invalid scope selection criteria" in out
    assert cfn.executed == ["sl2cw-telemetry", "sl2cw-centralization"]  # nothing after the failure
    assert "Already deployed: sl2cw-telemetry" in out


def test_unchanged_stack_is_reported_as_unchanged():
    cfn = FakeCfn()
    cfn.stacks["sl2cw-telemetry"] = "CREATE_COMPLETE"
    cfn.no_changes.add("sl2cw-telemetry")
    code, out = _run(_opts(apply=True, confirm_account=ACCOUNT, only=["01"]), cfn)
    assert code == 0
    assert "UNCHANGED" in out and cfn.executed == []


def test_only_selects_templates():
    cfn = FakeCfn()
    code, _ = _run(_opts(apply=True, confirm_account=ACCOUNT, only=["02"]), cfn)
    assert code == 0 and cfn.executed == ["sl2cw-centralization"]


def test_template_04_waits_for_data_and_retries():
    cfn = FakeCfn()
    cfn.fail_create["sl2cw-s3-tables-access"] = ["Database not found. (Service: AWSLakeFormation)"]
    code, out = _run(
        _opts(apply=True, confirm_account=ACCOUNT, only=["04"], wait_for_data_minutes=30), cfn, report=_report(with_lf=True)
    )
    assert code == 0, out
    assert "logs database does not exist yet" in out
    assert cfn.executed.count("sl2cw-s3-tables-access") == 2
    assert "sl2cw-s3-tables-access" in cfn.deleted  # the failed first attempt was cleaned up


def test_template_04_without_waiting_explains_what_to_do():
    cfn = FakeCfn()
    cfn.fail_create["sl2cw-s3-tables-access"] = ["Database not found."]
    code, out = _run(_opts(apply=True, confirm_account=ACCOUNT, only=["04"]), cfn, report=_report(with_lf=True))
    assert code == 1 and "--only 04" in out


def test_template_05_is_skipped_until_subscriber_values_are_given():
    cfn = FakeCfn()
    code, out = _run(_opts(apply=True, confirm_account=ACCOUNT, only=["05"]), cfn, report=_report(with_kinesis=True))
    assert "Skipping template 05" in out and "Tap Test" in out
    assert code == 2 and not cfn.executed  # nothing selected


def test_template_05_uses_subscriber_values():
    cfn = FakeCfn()
    subs = {"Tap Test": ("arn:aws:kinesis:us-east-1:111122223333:stream/s", "arn:aws:iam::111122223333:role/r")}
    code, out = _run(_opts(apply=True, confirm_account=ACCOUNT, only=["05"], subscribers=subs), cfn, report=_report(with_kinesis=True))
    assert code == 0, out
    assert cfn.created_params["sl2cw-subscription-filters"] == {
        "DestinationArnTapTest": "arn:aws:kinesis:us-east-1:111122223333:stream/s",
        "RoleArnTapTest": "arn:aws:iam::111122223333:role/r",
    }


def test_incomplete_discovery_stops_before_any_change():
    from sl2cw.discovery.models import DiscoveryWarning

    report = _report()
    report.warnings = [DiscoveryWarning(api_call="securitylake:ListSubscribers", message="denied", severity="error")]
    cfn = FakeCfn()
    code, out = _run(_opts(apply=True, confirm_account=ACCOUNT), cfn, report=report)
    assert code == 2 and "Discovery was incomplete" in out
    assert not cfn.change_sets


# --- destroy ------------------------------------------------------------------


def test_destroy_previews_then_deletes_in_reverse_order():
    cfn = FakeCfn()
    for n in ("telemetry", "centralization", "s3-tables-access"):
        cfn.stacks[f"sl2cw-{n}"] = "CREATE_COMPLETE"
    out: list[str] = []

    def go(**kw):
        return run_destroy(ApplyOptions(**kw), echo=out.append, prompt=lambda _p: "", session_factory=lambda: FakeSession(cfn), sleep=lambda _s: None)

    assert go() == 0 and not cfn.deleted and "This was a preview" in "\n".join(out)
    assert go(apply=True, confirm_account="wrong") == 2 and not cfn.deleted
    assert go(apply=True, confirm_account=ACCOUNT) == 0
    assert cfn.deleted == ["sl2cw-s3-tables-access", "sl2cw-centralization", "sl2cw-telemetry"]
    assert "not deleted" in "\n".join(out)  # warns about flow logs and log groups left behind


# --- CfnDeployer edge cases ---------------------------------------------------


def test_busy_stack_is_refused():
    cfn = FakeCfn()
    cfn.stacks["s"] = "UPDATE_IN_PROGRESS"
    d = CfnDeployer(cfn, sleep=lambda _s: None)
    with pytest.raises(StackError, match="busy"):
        d.create_change_set(StackSpec("01", "x", "s", "{}"))


def test_update_rollback_failed_gives_guidance():
    cfn = FakeCfn()
    cfn.stacks["s"] = "UPDATE_ROLLBACK_FAILED"
    d = CfnDeployer(cfn, sleep=lambda _s: None)
    with pytest.raises(StackError, match="Continue the rollback"):
        d.create_change_set(StackSpec("01", "x", "s", "{}"))
