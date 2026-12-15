"""Regression tests for the pre-publish fixes: Host check, scope option, Terraform and
CDK output, and timeout handling during discovery."""

from __future__ import annotations

import asyncio
import re
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from sl2cw.generators.cdk import CDKGenerator
from sl2cw.generators.cloudformation import CloudFormationGenerator
from sl2cw.generators.terraform import TerraformGenerator
from sl2cw.planning.models import (
    GenerationPlan,
    OCSFVersion,
    PlanOptions,
    RetentionMapping,
    SourceMapping,
    SubscriberMapping,
)
from sl2cw.server import create_app


def _plan(scope: str | None = None, with_lf_subscriber: bool = False) -> GenerationPlan:
    sources = [
        SourceMapping(
            source_name=name,
            source_version="2.0",
            account_id="111122223333",
            region="us-east-1",
            log_group_name="x",
            telemetry_config={},
            centralization_rule={},
        )
        for name in ("VPC_FLOW", "ROUTE53", "CLOUD_TRAIL_MGMT", "EKS_AUDIT", "WAF")
    ]
    subs = []
    if with_lf_subscriber:
        subs.append(
            SubscriberMapping(
                subscriber_id="s1",
                subscriber_name="Detective",
                principal="111122223333",
                access_type="LAKEFORMATION",
                delivery_mechanism="S3_TABLES",
                source_log_groups=[],
            )
        )
    return GenerationPlan(
        generated_at="2026-01-01T00:00:00+00:00",
        options=PlanOptions(scope=scope),
        source_mappings=sources,
        retention_mappings=[RetentionMapping(original_days=90, mapped_days=90)],
        encryption_mappings=[],
        subscriber_mappings=subs,
    )


# --- Host header check ------------------------------------------------------


def test_host_header_must_be_loopback():
    client = TestClient(create_app())
    assert client.get("/api/session-token", headers={"Host": "localhost:3000"}).status_code == 200
    assert client.get("/api/session-token", headers={"Host": "127.0.0.1:3000"}).status_code == 200
    assert client.get("/api/session-token", headers={"Host": "evil.example.com"}).status_code == 400


# --- Scope option -----------------------------------------------------------


def test_scope_is_emitted_in_all_formats():
    plan = _plan(scope="AccountId = '123456789012'")
    cfn = CloudFormationGenerator()
    assert "Scope: \"AccountId = '123456789012'\"" in cfn.generate_telemetry_enablement(plan).content
    assert "Scope: \"AccountId = '123456789012'\"" in cfn.generate_centralization_rules(plan).content
    tf = TerraformGenerator()
    assert "AccountId = '123456789012'" in tf.generate_telemetry_enablement(plan).content
    assert "AccountId = '123456789012'" in tf.generate_centralization_rules(plan).content
    cdk = CDKGenerator()
    assert "AccountId = \\'123456789012\\'" in cdk.generate_telemetry_enablement(plan).content
    assert "AccountId = \\'123456789012\\'" in cdk.generate_centralization_rules(plan).content


def test_default_scope_is_whole_organization():
    plan = _plan()
    assert "Scope: '*'" in CloudFormationGenerator().generate_centralization_rules(plan).content
    assert "Scope" not in CloudFormationGenerator().generate_telemetry_enablement(plan).content


# --- Terraform --------------------------------------------------------------


def test_terraform_rules_use_object_syntax_and_keep_vpc_and_route53_apart():
    content = TerraformGenerator().generate_telemetry_enablement(_plan()).content
    assert "  rule = {" in content
    assert "rule {" not in content.replace("rule = {", "")
    assert content.count("awscc_observabilityadmin_organization_telemetry_rule") == 5
    assert "ROUTE53_RESOLVER_QUERY_LOGS" in content
    assert "/aws/vpc/flow" in content  # the VPC flow rule is separate from Route 53
    assert "retention_in_days = 90" in content
    # The flow log format is a literal, so HCL interpolation must be escaped.
    assert "$${account-id}" in content


def test_terraform_declares_each_variable_once():
    plan = _plan(with_lf_subscriber=True)
    files = TerraformGenerator().generate_all(plan)
    declared = re.findall(r'^variable "([^"]+)"', "\n".join(f.content for f in files), re.M)
    assert len(declared) == len(set(declared)), declared


def test_terraform_and_cdk_deploy_lake_formation_and_ocsf_from_the_cloudformation_templates():
    plan = _plan(with_lf_subscriber=True)
    plan.options.ocsf_version = OCSFVersion.V1_5
    for gen, ext in ((TerraformGenerator(), "tf"), (CDKGenerator(), "ts")):
        files = {f.filename: f.content for f in gen.generate_all(plan)}
        assert "03-ocsf-transformers.cfn.yaml" in files
        assert "04-s3-tables-and-query-access.cfn.yaml" in files
        assert f"03-ocsf-transformers.{ext}" in files
        assert f"04-s3-tables-and-query-access.{ext}" in files
        # The companion file is the CloudFormation output, byte for byte.
        cfn = CloudFormationGenerator()
        assert files["03-ocsf-transformers.cfn.yaml"] == cfn.generate_ocsf_transformers(plan).content
        assert files["04-s3-tables-and-query-access.cfn.yaml"] == cfn.generate_s3_tables_query_access(plan).content
    tf_04 = TerraformGenerator().generate_s3_tables_query_access(plan).content
    assert "aws_cloudformation_stack" in tf_04 and "depends_on" in tf_04
    assert "CfnInclude" in CDKGenerator().generate_s3_tables_query_access(plan).content


def test_terraform_and_cdk_omit_lake_formation_and_ocsf_when_not_needed():
    plan = _plan()
    for gen in (TerraformGenerator(), CDKGenerator()):
        assert gen.generate_s3_tables_query_access(plan) is None
        assert gen.generate_ocsf_transformers(plan) is None
        assert not [f for f in gen.generate_all(plan) if f.filename.endswith(".cfn.yaml")]


# --- CDK --------------------------------------------------------------------


def test_cdk_keeps_vpc_flow_and_route53_apart_and_sets_destination():
    content = CDKGenerator().generate_telemetry_enablement(_plan()).content
    assert content.count("CfnOrganizationTelemetryRule(") == 5
    assert "ROUTE53_RESOLVER_QUERY_LOGS" in content
    assert "/aws/vpc/flow" in content  # the VPC flow rule is separate from Route 53
    assert "retentionInDays: 90" in content
    assert "vpcFlowLogParameters" in content
    assert "equalTo" in content  # CDK name for the CloudTrail field selector


def test_cdk_centralization_has_separate_eks_rule():
    content = CDKGenerator().generate_centralization_rules(_plan()).content
    assert "centralizeEks" in content
    assert "centralized/eks-audit" in content


# --- Discovery timeout ------------------------------------------------------


def test_timeout_is_reported_as_an_error_on_the_canonical_api_call():
    from sl2cw.discovery.runner import run_discovery

    session = MagicMock()
    session.region_name = "us-east-1"

    async def _run():
        with patch("sl2cw.discovery.runner.get_session", return_value=session), patch(
            "sl2cw.discovery.runner.get_client", side_effect=lambda svc, sess: MagicMock()
        ):
            events = []
            async for event in run_discovery(timeout_seconds=-1):
                events.append(event)
            return events

    report = asyncio.run(_run())[-1].report
    by_call = {w.api_call: w.severity for w in report.warnings}
    assert by_call.get("securitylake:ListLogSources") == "error"
    assert by_call.get("securitylake:ListSubscribers") == "error"


# --- Update check fetches https only ---------------------------------------


def test_update_check_refuses_non_https_urls():
    from sl2cw.utils.check_updates import _fetch_page

    assert _fetch_page("file:///etc/passwd") is None
    assert _fetch_page("http://example.com/") is None


# --- Scope validation -------------------------------------------------------


def test_scope_is_trimmed_and_validated():
    import pytest
    from pydantic import ValidationError

    assert PlanOptions(scope="  AccountId = '1'  ").scope == "AccountId = '1'"
    assert PlanOptions(scope="   ").scope is None
    with pytest.raises(ValidationError):
        PlanOptions(scope="x" * 513)
    with pytest.raises(ValidationError):
        PlanOptions(scope="a\nb")


def test_scope_with_quotes_cannot_break_out_of_generated_code():
    nasty = "AccountId = '1' \" ${var.x} `x` \\"
    plan = _plan(scope=nasty)
    cfn = CloudFormationGenerator().generate_telemetry_enablement(plan).content
    tf = TerraformGenerator().generate_telemetry_enablement(plan).content
    ts = CDKGenerator().generate_telemetry_enablement(plan).content
    assert "${var.x}" not in tf.replace("$${var.x}", "")  # HCL interpolation is escaped
    assert "`x`" not in ts.replace("\\`x\\`", "")      # backticks are escaped in TypeScript
    import yaml
    parsed = yaml.safe_load(cfn)
    scopes = {r["Properties"]["Rule"]["Scope"] for r in parsed["Resources"].values()}
    assert scopes == {nasty}


# --- Subscription filters: injection and identifier collisions ---------------


def _load_cfn_yaml(text: str):
    """Parse CloudFormation YAML, ignoring intrinsic function tags such as !Ref."""
    import yaml

    class _Loader(yaml.SafeLoader):
        pass

    _Loader.add_multi_constructor("!", lambda loader, suffix, node: None)
    return yaml.load(text, Loader=_Loader)  # noqa: S506 - SafeLoader subclass


def _kinesis_plan(names_and_groups):
    plan = _plan()
    plan.subscriber_mappings = [
        SubscriberMapping(
            subscriber_id=f"s{i}",
            subscriber_name=name,
            principal="111122223333",
            access_type="S3",
            delivery_mechanism="KINESIS_STREAMS",
            source_log_groups=groups,
        )
        for i, (name, groups) in enumerate(names_and_groups)
    ]
    return plan


def test_subscriber_names_and_log_groups_cannot_break_out_of_generated_code():
    nasty_name = 'x\nresource "null_resource" "pwn" {}\n// */ end'
    nasty_group = 'a"b${x}`y`'
    plan = _kinesis_plan([(nasty_name, [nasty_group])])
    tf = TerraformGenerator().generate_subscription_filters(plan).content
    ts = CDKGenerator().generate_subscription_filters(plan).content
    cfn = CloudFormationGenerator().generate_subscription_filters(plan).content
    # The collapsed name may appear inside a one-line comment, but never as a statement.
    assert not [line for line in tf.splitlines() if line.lstrip().startswith('resource "null_resource"')]
    assert "${x}" not in tf.replace("$${x}", "")
    for line in ts.splitlines():
        stripped = line.lstrip()
        if 'null_resource' in line:
            assert stripped.startswith(("//", "/**")), line  # only ever inside a one-line comment
        if stripped.startswith("/**"):
            assert line.count("*/") == 1, line  # a name cannot close the doc comment early
    assert "`y`" not in ts.replace("\\`y\\`", "")
    _load_cfn_yaml(cfn)  # still valid YAML


def test_subscriber_identifiers_stay_unique_when_names_collide():
    plan = _kinesis_plan([("a-b", ["/aws/x"]), ("a_b", ["/aws/x"]), ("a-b", ["aws-x", "/aws/x"])])
    tf = TerraformGenerator().generate_subscription_filters(plan).content
    declared = re.findall(r'^variable "([^"]+)"', tf, re.M)
    resources = re.findall(r'^resource "[^"]+" "([^"]+)"', tf, re.M)
    assert len(declared) == len(set(declared)) and len(resources) == len(set(resources))
    ts = CDKGenerator().generate_subscription_filters(plan).content
    construct_ids = re.findall(r"CfnSubscriptionFilter\(this, '([^']+)'", ts)
    assert len(construct_ids) == len(set(construct_ids)) == 4
    props = re.findall(r"^  (destinationArn\w+|roleArn\w+): string;", ts, re.M)
    assert len(props) == len(set(props))
    parsed = _load_cfn_yaml(CloudFormationGenerator().generate_subscription_filters(plan).content)
    assert len(parsed["Parameters"]) == 6


def test_terraform_references_always_resolve():
    for lf, dest in ((True, True), (True, False), (False, True)):
        plan = _plan(with_lf_subscriber=lf)
        plan.options.ocsf_version = OCSFVersion.V1_5
        if not dest:
            plan.options.destination_account_id = None
        for sources in (plan.source_mappings, []):
            plan.source_mappings = sources
            files = TerraformGenerator().generate_all(plan)
            text = "\n".join(f.content for f in files if f.filename.endswith(".tf"))
            declared = set(re.findall(r'^resource "([^"]+)" "([^"]+)"', text, re.M))
            referenced = set(re.findall(r"\b((?:awscc|aws)_[a-z0-9_]+)\.([a-z0-9_]+)\b", text))
            for ref in referenced:
                if ref[0] in {"awscc_observabilityadmin_organization_centralization_rule", "awscc_observabilityadmin_s3_table_integration", "aws_iam_role"}:
                    assert ref in declared, (lf, dest, bool(sources), ref)


def test_cloudformation_templates_are_ascii_only():
    # CloudFormation stores non-ASCII characters as "?" in the template it returns, which makes
    # Terraform (aws_cloudformation_stack) show a permanent diff on the next plan.
    gen = CloudFormationGenerator()
    plan = _plan(with_lf_subscriber=True)
    files = [
        gen.generate_telemetry_enablement(plan),
        gen.generate_centralization_rules(plan),
        gen.generate_ocsf_transformers(plan),
        gen.generate_s3_tables_query_access(plan),
        gen.generate_subscription_filters(plan),
    ]
    produced = [f for f in files if f is not None]
    assert len(produced) >= 3
    for f in produced:
        assert f.content.isascii(), f"{f.filename} contains non-ASCII characters"


def test_terraform_s3_table_integration_waits_for_its_role_policy():
    plan = _plan(with_lf_subscriber=True)
    tf = TerraformGenerator().generate_centralization_rules(plan).content
    assert "depends_on = [aws_iam_role_policy.s3_table_integration]" in tf


def test_s3_tables_template_fits_cloudformation_limits_and_skips_own_account_grants():
    plan = _plan(with_lf_subscriber=True)
    content = CloudFormationGenerator().generate_s3_tables_query_access(plan).content
    parsed = _load_cfn_yaml(content)
    assert len(parsed["Description"]) <= 1024
    grants = {k: v for k, v in parsed["Resources"].items() if v["Type"] == "AWS::LakeFormation::Permissions"}
    assert grants
    for logical_id, res in grants.items():
        assert res["Condition"] in parsed["Conditions"]
