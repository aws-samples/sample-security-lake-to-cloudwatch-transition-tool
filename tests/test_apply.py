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
    """A tiny CloudFormation: change sets, stacks, tags, events, and scripted failures."""

    def __init__(self) -> None:
        self.stacks: dict[str, str] = {}
        self.tags: dict[str, list] = {}
        self.change_sets: dict[str, dict] = {}  # id -> request
        self.executed: list[str] = []
        self.deleted: list[str] = []
        self.created_params: dict[str, dict] = {}
        self.fail_create: dict[str, list[str]] = {}  # stack -> failure reasons, one per attempt
        self.no_changes: set[str] = set()
        self.events: dict[str, list[dict]] = {}
        self.raise_on: dict[str, Exception] = {}  # operation name -> exception to raise
        self.stale_polls: dict[str, int] = {}  # stack -> polls that still show the old status after execute
        self._pending_stale: dict[str, tuple[int, str]] = {}
        self._executed_ids: dict[str, str] = {}  # change set id -> EXECUTE_COMPLETE | EXECUTE_FAILED

    def seed(self, name: str, status: str, owned: bool = True) -> None:
        self.stacks[name] = status
        self.tags[name] = [{"Key": "created-by", "Value": "sl2cw"}] if owned else []

    def _maybe_raise(self, op: str) -> None:
        if op in self.raise_on:
            raise self.raise_on[op]

    def describe_stacks(self, StackName: str):
        self._maybe_raise("describe_stacks")
        if StackName not in self.stacks:
            raise _err("ValidationError", f"Stack with id {StackName} does not exist")
        status = self.stacks[StackName]
        if StackName in self._pending_stale:
            left, old = self._pending_stale[StackName]
            if left > 0:
                self._pending_stale[StackName] = (left - 1, old)
                status = old
        return {"Stacks": [{"StackStatus": status, "Tags": self.tags.get(StackName, [])}]}

    def validate_template(self, TemplateBody: str):
        import re

        return {"Parameters": [{"ParameterKey": m} for m in re.findall(r"^  ((?:DestinationArn|RoleArn|DestinationAccountId|DestinationRegion)\w*):", TemplateBody, re.M)]}

    def create_change_set(self, **kw):
        self._maybe_raise("create_change_set")
        name, stack = kw["ChangeSetName"], kw["StackName"]
        if kw["ChangeSetType"] == "CREATE" and stack not in self.stacks:
            self.stacks[stack] = "REVIEW_IN_PROGRESS"
            self.tags[stack] = list(kw.get("Tags", []))
        csid = f"arn:aws:cloudformation:us-east-1:{ACCOUNT}:changeSet/{name}/abc"
        self.change_sets[csid] = kw
        self.created_params[stack] = {p["ParameterKey"]: p["ParameterValue"] for p in kw["Parameters"]}
        return {"Id": csid, "StackId": f"arn:stack/{stack}"}

    def describe_change_set(self, ChangeSetName: str, StackName: Optional[str] = None):
        self._maybe_raise("describe_change_set")
        if ChangeSetName not in self.change_sets:
            raise _err("ChangeSetNotFound", f"ChangeSet [{ChangeSetName}] does not exist")
        kw = self.change_sets[ChangeSetName]
        stack = kw["StackName"]
        if ChangeSetName in self._executed_ids:
            if self._pending_stale.get(stack, (0, ""))[0] > 0:  # still running: the stack has not caught up yet
                return {"Status": "CREATE_COMPLETE", "ExecutionStatus": "EXECUTE_IN_PROGRESS", "Changes": []}
            return {"Status": "CREATE_COMPLETE", "ExecutionStatus": self._executed_ids[ChangeSetName], "Changes": []}
        if stack in self.no_changes and kw["ChangeSetType"] == "UPDATE":
            return {"Status": "FAILED", "StatusReason": "The submitted information didn't contain changes."}
        return {
            "Status": "CREATE_COMPLETE",
            "ExecutionStatus": "AVAILABLE",
            "Changes": [{"ResourceChange": {"Action": "Add", "LogicalResourceId": "Thing", "ResourceType": "AWS::X::Y"}}],
        }

    def delete_change_set(self, ChangeSetName: str, StackName: Optional[str] = None):
        self.change_sets.pop(ChangeSetName, None)

    def execute_change_set(self, ChangeSetName: str, StackName: Optional[str] = None):
        self._maybe_raise("execute_change_set")
        stack = self.change_sets[ChangeSetName]["StackName"]
        self.executed.append(stack)
        old = self.stacks.get(stack, "")
        reasons = self.fail_create.get(stack)
        if reasons:
            reason = reasons.pop(0)
            self.stacks[stack] = "ROLLBACK_COMPLETE" if old in ("", "REVIEW_IN_PROGRESS") else "UPDATE_ROLLBACK_COMPLETE"
            self.events[stack] = [{"ResourceStatus": "CREATE_FAILED", "LogicalResourceId": "R", "ResourceStatusReason": reason}]
            self._executed_ids[ChangeSetName] = "EXECUTE_FAILED"
        else:
            self.stacks[stack] = "CREATE_COMPLETE" if old in ("", "REVIEW_IN_PROGRESS") else "UPDATE_COMPLETE"
            self._executed_ids[ChangeSetName] = "EXECUTE_COMPLETE"
        if stack in self.stale_polls:
            self._pending_stale[stack] = (self.stale_polls[stack], old)

    def describe_stack_events(self, StackName: str):
        return {"StackEvents": self.events.get(StackName, [])}

    def delete_stack(self, StackName: str):
        self._maybe_raise("delete_stack")
        self.deleted.append(StackName)
        self.stacks.pop(StackName, None)
        self.tags.pop(StackName, None)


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
    cfn.seed("sl2cw-telemetry", "CREATE_COMPLETE")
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
        cfn.seed(f"sl2cw-{n}", "CREATE_COMPLETE")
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
    cfn.seed("s", "UPDATE_IN_PROGRESS")
    d = CfnDeployer(cfn, sleep=lambda _s: None)
    with pytest.raises(StackError, match="busy"):
        d.create_change_set(StackSpec("01", "x", "s", "{}"))


def test_update_rollback_failed_gives_guidance():
    cfn = FakeCfn()
    cfn.seed("s", "UPDATE_ROLLBACK_FAILED")
    d = CfnDeployer(cfn, sleep=lambda _s: None)
    with pytest.raises(StackError, match="Continue the rollback"):
        d.create_change_set(StackSpec("01", "x", "s", "{}"))


# --- review findings -----------------------------------------------------------


def test_whitespace_scope_is_not_a_scope():
    opts = ApplyOptions(scope="   ")
    assert opts.scope is None
    assert "Choose where" in validate_options(opts)
    cfn = FakeCfn()
    code, out = _run(ApplyOptions(scope="  \t "), cfn)
    assert code == 2 and not cfn.change_sets


def test_empty_only_is_refused():
    assert "--only needs" in validate_options(ApplyOptions(scope="x", only=[]))


@pytest.mark.parametrize("prefix", ["", "1abc", "a b", "-x", "a" * 40, "ok_underscore"])
def test_invalid_stack_prefix_is_refused(prefix):
    assert "--stack-prefix" in validate_options(ApplyOptions(scope="x", stack_prefix=prefix))
    out: list[str] = []
    assert run_destroy(ApplyOptions(stack_prefix=prefix), echo=out.append, session_factory=lambda: FakeSession(FakeCfn())) == 2


def test_confirm_account_is_trimmed():
    assert ApplyOptions(scope="x", confirm_account=f"  {ACCOUNT}\n").confirm_account == ACCOUNT


def test_preview_never_deletes_an_existing_failed_stack():
    cfn = FakeCfn()
    cfn.seed("sl2cw-telemetry", "ROLLBACK_COMPLETE")
    code, out = _run(_opts(only=["01"]), cfn)
    assert code == 0 and "replace" in out
    assert cfn.deleted == [] and cfn.stacks["sl2cw-telemetry"] == "ROLLBACK_COMPLETE"


def test_apply_replaces_a_failed_stack_that_sl2cw_created():
    cfn = FakeCfn()
    cfn.seed("sl2cw-telemetry", "ROLLBACK_COMPLETE")
    code, out = _run(_opts(apply=True, confirm_account=ACCOUNT, only=["01"]), cfn)
    assert code == 0, out
    assert cfn.deleted == ["sl2cw-telemetry"] and cfn.executed == ["sl2cw-telemetry"]


def test_a_foreign_stack_with_the_same_name_is_never_changed():
    cfn = FakeCfn()
    cfn.seed("sl2cw-telemetry", "CREATE_COMPLETE", owned=False)
    code, out = _run(_opts(apply=True, confirm_account=ACCOUNT, only=["01"]), cfn)
    assert code == 1 and "not created by sl2cw" in out
    assert cfn.executed == [] and cfn.deleted == []
    cfn2 = FakeCfn()
    cfn2.seed("sl2cw-telemetry", "ROLLBACK_COMPLETE", owned=False)
    code, out = _run(_opts(apply=True, confirm_account=ACCOUNT, only=["01"]), cfn2)
    assert code == 1 and cfn2.deleted == []


def test_a_pending_stack_from_another_run_is_not_deleted_by_preview():
    cfn = FakeCfn()
    cfn.seed("sl2cw-telemetry", "REVIEW_IN_PROGRESS", owned=False)
    code, _ = _run(_opts(only=["01"]), cfn)
    assert code == 0
    assert cfn.deleted == [] and "sl2cw-telemetry" in cfn.stacks  # we did not create it, so we do not remove it


def test_destroy_only_deletes_stacks_sl2cw_created():
    cfn = FakeCfn()
    cfn.seed("sl2cw-telemetry", "CREATE_COMPLETE")
    cfn.seed("sl2cw-centralization", "CREATE_COMPLETE", owned=False)
    out: list[str] = []
    code = run_destroy(
        ApplyOptions(apply=True, confirm_account=ACCOUNT), echo=out.append, session_factory=lambda: FakeSession(cfn), sleep=lambda _s: None
    )
    assert code == 0
    assert cfn.deleted == ["sl2cw-telemetry"]
    assert "Leaving sl2cw-centralization alone" in "\n".join(out)


def test_destroy_confirmation_does_not_talk_about_rule_scope():
    cfn = FakeCfn()
    cfn.seed("sl2cw-telemetry", "CREATE_COMPLETE")
    out: list[str] = []
    run_destroy(ApplyOptions(apply=True, confirm_account="nope"), echo=out.append, session_factory=lambda: FakeSession(cfn))
    text = "\n".join(out)
    assert "Rules apply to" not in text and "WHOLE ORGANIZATION" not in text and "DELETE CloudFormation stacks" in text


def test_destroy_without_a_region_is_refused():
    session = FakeSession(FakeCfn())
    session.region_name = None
    out: list[str] = []
    assert run_destroy(ApplyOptions(), echo=out.append, session_factory=lambda: session) == 2
    assert "No AWS region" in "\n".join(out)


def test_stale_stack_status_after_execute_is_not_mistaken_for_the_result():
    # After ExecuteChangeSet an updated stack can still report its old terminal status for a while.
    for old in ("UPDATE_ROLLBACK_COMPLETE", "UPDATE_COMPLETE"):
        cfn = FakeCfn()
        cfn.seed("s", old)
        cfn.stale_polls["s"] = 3
        d = CfnDeployer(cfn, sleep=lambda _s: None)
        spec = StackSpec("01", "x", "s", "{}")
        info = d.create_change_set(spec)
        assert d.execute(spec, info) == "UPDATE_COMPLETE"


def test_failed_update_is_reported_with_reasons():
    cfn = FakeCfn()
    cfn.seed("s", "UPDATE_COMPLETE")
    cfn.fail_create["s"] = ["boom"]
    d = CfnDeployer(cfn, sleep=lambda _s: None)
    spec = StackSpec("01", "x", "s", "{}")
    with pytest.raises(StackError, match="boom"):
        d.execute(spec, d.create_change_set(spec))


def test_cloudformation_api_errors_become_readable_messages_not_tracebacks():
    cfn = FakeCfn()
    cfn.raise_on["create_change_set"] = _err("AccessDenied", "not allowed to call CreateChangeSet")
    code, out = _run(_opts(only=["01"]), cfn)
    assert code == 1 and "AccessDenied" in out and "Traceback" not in out
    # destroy: a failing delete is reported, not raised
    cfn2 = FakeCfn()
    cfn2.seed("sl2cw-telemetry", "CREATE_COMPLETE")
    cfn2.raise_on["delete_stack"] = _err("ValidationError", "Stack is protected from termination")
    out2: list[str] = []
    code2 = run_destroy(
        ApplyOptions(apply=True, confirm_account=ACCOUNT), echo=out2.append, session_factory=lambda: FakeSession(cfn2), sleep=lambda _s: None
    )
    assert code2 == 1 and "FAILED" in "\n".join(out2)


def test_unmatched_subscriber_name_stops_the_run():
    cfn = FakeCfn()
    subs = {"Tap Tset": ("arn:aws:kinesis:us-east-1:1:stream/s", "arn:aws:iam::1:role/r")}  # typo
    code, out = _run(_opts(apply=True, confirm_account=ACCOUNT, subscribers=subs), cfn, report=_report(with_kinesis=True))
    assert code == 2 and "Tap Tset" in out
    assert not cfn.change_sets


def test_skipped_templates_are_listed_at_the_end():
    cfn = FakeCfn()
    code, out = _run(_opts(apply=True, confirm_account=ACCOUNT), cfn, report=_report(with_kinesis=True))
    assert code == 0
    assert out.rstrip().split("Done. Next steps:")[0].count("Skipped:") >= 1
    assert "05" in out.split("Skipped:")[-1]


def test_interrupt_during_preview_removes_the_preview_artifacts():
    cfn = FakeCfn()
    real = cfn.describe_change_set
    calls = {"n": 0}

    def flaky(ChangeSetName, StackName=None):
        calls["n"] += 1
        if calls["n"] == 2:  # while previewing the second stack
            raise KeyboardInterrupt
        return real(ChangeSetName, StackName)

    cfn.describe_change_set = flaky  # type: ignore[method-assign]
    code, out = _run(_opts(), cfn)
    assert code == 130 and "Interrupted" in out
    assert not cfn.stacks  # no empty stacks left behind


def test_internal_scope_mismatch_never_deploys(monkeypatch):
    # If planning ever dropped the scope, the run must stop rather than deploy for the whole organization.
    import sl2cw.planning.mapper as mapper

    real = mapper.build_plan

    def drop_scope(report, options):
        plan = real(report, options)
        plan.options.scope = None
        return plan

    monkeypatch.setattr(mapper, "build_plan", drop_scope)
    cfn = FakeCfn()
    code, out = _run(_opts(apply=True, confirm_account=ACCOUNT), cfn)
    assert code == 2 and "scope in the plan does not match" in out
    assert not cfn.change_sets


def test_template_04_retries_while_lake_formation_federation_settles():
    cfn = FakeCfn()
    cfn.fail_create["sl2cw-s3-tables-access"] = ["The security token included in the request is invalid. (Error Code: FederationSourceException)"]
    code, out = _run(_opts(apply=True, confirm_account=ACCOUNT, only=["04"]), cfn, report=_report(with_lf=True))
    assert code == 0, out
    assert "cannot reach the table buckets yet" in out
    assert cfn.executed.count("sl2cw-s3-tables-access") == 2


def test_federation_retry_gives_up_after_a_few_minutes(monkeypatch):
    cfn = FakeCfn()
    cfn.fail_create["sl2cw-s3-tables-access"] = ["FederationSourceException"] * 50
    clock = {"t": 1000.0}
    monkeypatch.setattr("sl2cw.apply.runner.time.monotonic", lambda: clock["t"])
    out: list[str] = []
    code = run_apply(
        _opts(apply=True, confirm_account=ACCOUNT, only=["04"]),
        echo=out.append,
        prompt=lambda _p: "",
        session_factory=lambda: FakeSession(cfn),
        discover=lambda o, e: _report(with_lf=True),
        sleep=lambda s: clock.__setitem__("t", clock["t"] + s),
    )
    assert code == 1
    assert 3 <= cfn.executed.count("sl2cw-s3-tables-access") <= 7  # about five minutes of one-minute retries
