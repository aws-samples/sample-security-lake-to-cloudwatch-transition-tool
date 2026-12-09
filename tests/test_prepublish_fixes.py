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


def test_terraform_and_cdk_skip_lake_formation_stubs():
    plan = _plan(with_lf_subscriber=True)
    assert TerraformGenerator().generate_s3_tables_query_access(plan) is None
    assert CDKGenerator().generate_s3_tables_query_access(plan) is None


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
