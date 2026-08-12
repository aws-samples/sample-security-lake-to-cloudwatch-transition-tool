"""Bug 27: EKS_AUDIT centralization rule uses static LogGroupNamePattern;
subscription filter targets the static name (not the invalid {cluster-name}).

Tests:
- EKS centralization rule emits static LogGroupNamePattern with no braces and no 'aws/' prefix
- Default centralization rule excludes EKS log groups (no double-centralization)
- EKS subscription filter targets the static centralized name (zero {cluster-name})
- Non-EKS sources unchanged
"""

import pytest

from sl2cw.generators.cloudformation import CloudFormationGenerator, EKS_CENTRALIZED_LOG_GROUP_NAME
from sl2cw.planning.models import (
    IaCFormat,
    GenerationPlan,
    PlanOptions,
    RetentionMapping,
    SourceMapping,
    SubscriberMapping,
)


def _make_plan(source_names: list[str], subscriber_sources: list[list[str]]) -> GenerationPlan:
    """Build a minimal plan with given sources and subscribers."""
    from sl2cw.data_sources import SOURCE_LOG_GROUPS

    source_mappings = [
        SourceMapping(
            source_name=name,
            source_version="2.0",
            account_id="111111111111",
            region="us-west-2",
            log_group_name=SOURCE_LOG_GROUPS.get(name, f"/aws/{name.lower()}"),
            telemetry_config={},
            centralization_rule={},
        )
        for name in source_names
    ]
    subscriber_mappings = [
        SubscriberMapping(
            subscriber_id=f"sub-{i}",
            subscriber_name=f"test-subscriber-{i}",
            principal="222222222222",
            access_type="S3",
            delivery_mechanism="KINESIS_STREAMS",
            source_log_groups=[SOURCE_LOG_GROUPS[s] for s in sources],
        )
        for i, sources in enumerate(subscriber_sources)
    ]
    return GenerationPlan(
        generated_at="2026-01-01T00:00:00Z",
        options=PlanOptions(
            iac_format=IaCFormat.CLOUDFORMATION,
            destination_account_id="333333333333",
            destination_region="us-east-1",
        ),
        source_mappings=source_mappings,
        retention_mappings=[RetentionMapping(original_days=90, mapped_days=90)],
        encryption_mappings=[],
        subscriber_mappings=subscriber_mappings,
        warnings=[],
        prerequisites=[],
    )


class TestEksCentralizationRuleConstant:
    """The static name constant is valid and easily changeable."""

    def test_constant_has_no_braces(self):
        assert "{" not in EKS_CENTRALIZED_LOG_GROUP_NAME
        assert "}" not in EKS_CENTRALIZED_LOG_GROUP_NAME

    def test_constant_does_not_start_with_aws_prefix(self):
        assert not EKS_CENTRALIZED_LOG_GROUP_NAME.lower().startswith("aws/")

    def test_constant_matches_valid_cw_log_group_name_chars(self):
        import re
        # CW Logs name pattern: [\.\-_/#A-Za-z0-9]+
        assert re.fullmatch(r"[\.\-_/#A-Za-z0-9]+", EKS_CENTRALIZED_LOG_GROUP_NAME)


class TestEksCentralizationRule:
    """Template 02 generates a dedicated EKS rule with static LogGroupNamePattern."""

    def test_eks_rule_emitted_with_static_pattern(self):
        plan = _make_plan(["EKS_AUDIT", "VPC_FLOW"], [])
        gen = CloudFormationGenerator()
        result = gen.generate_centralization_rules(plan)

        assert "CentralizationRuleEks" in result.content
        assert "sl2cw-centralize-eks" in result.content
        assert f"LogGroupNamePattern: {EKS_CENTRALIZED_LOG_GROUP_NAME}" in result.content

    def test_eks_rule_pattern_has_no_braces(self):
        plan = _make_plan(["EKS_AUDIT"], [])
        gen = CloudFormationGenerator()
        result = gen.generate_centralization_rules(plan)

        # Extract lines containing LogGroupNamePattern
        pattern_lines = [l for l in result.content.splitlines() if "LogGroupNamePattern" in l]
        assert len(pattern_lines) == 1
        assert "{" not in pattern_lines[0]
        assert "}" not in pattern_lines[0]

    def test_eks_rule_not_emitted_when_no_eks_sources(self):
        plan = _make_plan(["VPC_FLOW", "ROUTE53"], [])
        gen = CloudFormationGenerator()
        result = gen.generate_centralization_rules(plan)

        assert "CentralizationRuleEks" not in result.content
        assert "LogGroupNamePattern" not in result.content


class TestDefaultRuleExcludesEks:
    """The default centralization rule does NOT also match EKS log groups."""

    def test_default_rule_excludes_eks_prefix(self):
        plan = _make_plan(["EKS_AUDIT", "VPC_FLOW"], [])
        gen = CloudFormationGenerator()
        result = gen.generate_centralization_rules(plan)

        # The default rule's LogGroupSelectionCriteria must exclude /aws/eks/
        lines = result.content.splitlines()
        default_criteria = [l for l in lines if "LogGroupName LIKE '%'" in l and "NOT LIKE" in l]
        assert len(default_criteria) == 1, "Default rule must have NOT LIKE clause for EKS"
        assert "/aws/eks/" in default_criteria[0]

    def test_no_overlap_between_rules(self):
        """EKS rule selects '/aws/eks/%', default excludes it — no overlap."""
        plan = _make_plan(["EKS_AUDIT", "VPC_FLOW", "ROUTE53"], [])
        gen = CloudFormationGenerator()
        result = gen.generate_centralization_rules(plan)

        # EKS rule selects only EKS
        assert "LogGroupName LIKE '/aws/eks/%'" in result.content
        # Default rule excludes EKS
        assert "NOT LIKE '/aws/eks/%'" in result.content


class TestEksSubscriptionFilterTarget:
    """Template 05 subscription filters for EKS target the static name."""

    def test_eks_filter_targets_static_name(self):
        plan = _make_plan(["EKS_AUDIT"], [["EKS_AUDIT"]])
        gen = CloudFormationGenerator()
        result = gen.generate_subscription_filters(plan)

        assert result is not None
        assert EKS_CENTRALIZED_LOG_GROUP_NAME in result.content

    def test_eks_filter_has_zero_cluster_name_occurrences(self):
        plan = _make_plan(["EKS_AUDIT"], [["EKS_AUDIT"]])
        gen = CloudFormationGenerator()
        result = gen.generate_subscription_filters(plan)

        assert result is not None
        assert "{cluster-name}" not in result.content
        assert "{" not in result.content
        assert "}" not in result.content

    def test_non_eks_filters_unchanged(self):
        plan = _make_plan(
            ["VPC_FLOW", "ROUTE53", "EKS_AUDIT"],
            [["VPC_FLOW"], ["ROUTE53"], ["EKS_AUDIT"]],
        )
        gen = CloudFormationGenerator()
        result = gen.generate_subscription_filters(plan)

        assert result is not None
        # Non-EKS log groups appear as-is
        assert "/aws/vpc/flow" in result.content
        assert "/aws/route53/queryresolver" in result.content
        # EKS uses static name
        assert EKS_CENTRALIZED_LOG_GROUP_NAME in result.content
        # No braces anywhere
        assert "{" not in result.content
        assert "}" not in result.content

    def test_mixed_subscriber_eks_and_non_eks(self):
        """A subscriber with both EKS and non-EKS sources gets correct targets."""
        from sl2cw.data_sources import SOURCE_LOG_GROUPS

        plan = GenerationPlan(
            generated_at="2026-01-01T00:00:00Z",
            options=PlanOptions(
                iac_format=IaCFormat.CLOUDFORMATION,
                destination_account_id="333333333333",
                destination_region="us-east-1",
            ),
            source_mappings=[
                SourceMapping(source_name="EKS_AUDIT", source_version="2.0", account_id="111111111111",
                              region="us-west-2", log_group_name=SOURCE_LOG_GROUPS["EKS_AUDIT"],
                              telemetry_config={}, centralization_rule={}),
                SourceMapping(source_name="VPC_FLOW", source_version="2.0", account_id="111111111111",
                              region="us-west-2", log_group_name=SOURCE_LOG_GROUPS["VPC_FLOW"],
                              telemetry_config={}, centralization_rule={}),
            ],
            retention_mappings=[],
            encryption_mappings=[],
            subscriber_mappings=[
                SubscriberMapping(
                    subscriber_id="sub-mixed",
                    subscriber_name="mixed-sub",
                    principal="222222222222",
                    access_type="S3",
                    delivery_mechanism="KINESIS_STREAMS",
                    source_log_groups=[SOURCE_LOG_GROUPS["EKS_AUDIT"], SOURCE_LOG_GROUPS["VPC_FLOW"]],
                ),
            ],
            warnings=[],
            prerequisites=[],
        )
        gen = CloudFormationGenerator()
        result = gen.generate_subscription_filters(plan)

        assert result is not None
        assert "/aws/vpc/flow" in result.content
        assert EKS_CENTRALIZED_LOG_GROUP_NAME in result.content
        assert "{cluster-name}" not in result.content
