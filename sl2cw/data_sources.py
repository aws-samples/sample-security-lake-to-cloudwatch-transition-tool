"""
Single source of truth for all supported data sources.

To add a new data source, add ONE entry to DATA_SOURCES below.
That's it — all generators, the web UI, and the check-updates command read from here.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class DataSourceDefinition:
    """Definition of a supported telemetry data source."""

    # The source name as it appears in Security Lake (e.g., "VPC_FLOW", "CLOUD_TRAIL_MGMT")
    source_name: str

    # Human-readable name as it appears in AWS docs
    display_name: str

    # CloudFormation/API ResourceType value
    resource_type: str

    # TelemetryType: "Logs" or "Metrics"
    telemetry_type: str = "Logs"

    # TelemetrySourceTypes array (may be empty for managed integrations)
    telemetry_source_types: list[str] = field(default_factory=list)

    # Default CloudWatch log group pattern
    log_group_pattern: str = ""

    # CloudWatch @data_source_name and @data_source_type metadata fields
    cw_data_source_name: str = ""
    cw_data_source_type: str = ""

    # Telemetry config blob for the mapper
    telemetry_config: dict = field(default_factory=dict)

    @property
    def is_complete(self) -> bool:
        """Returns True if this source has all required fields filled in (no TODOs)."""
        return (
            bool(self.resource_type)
            and "TODO" not in self.resource_type
            and bool(self.telemetry_config)
            and (self.telemetry_type == "Metrics" or bool(self.log_group_pattern))
        )


# ═══════════════════════════════════════════════════════════════════════════════
# ADD NEW DATA SOURCES HERE — one entry per source, everything else is automatic.
# NOTE: The list itself is intentionally mutable (items are replaced at runtime
# by _load_overrides), even though individual DataSourceDefinition instances are frozen.
# ═══════════════════════════════════════════════════════════════════════════════

DATA_SOURCES: list[DataSourceDefinition] = [
    DataSourceDefinition(
        source_name="VPC_FLOW",
        display_name="Amazon VPC Flow Logs",
        resource_type="AWS::EC2::VPC",
        telemetry_source_types=[],
        log_group_pattern="/aws/vpc/flow",
        cw_data_source_name="amazon_vpc",
        cw_data_source_type="flow",
        telemetry_config={"service": "ec2", "enable_flow_logs": True, "traffic_type": "ALL"},
    ),
    DataSourceDefinition(
        source_name="ROUTE53",
        display_name="Amazon Route 53 Resolver Logs",
        resource_type="AWS::EC2::VPC",
        telemetry_source_types=["ROUTE53_RESOLVER_QUERY_LOGS"],
        log_group_pattern="/aws/route53/queryresolver",
        cw_data_source_name="amazon_route53",
        cw_data_source_type="resolver_query",
        telemetry_config={"service": "route53resolver", "enable_query_logging": True},
    ),
    DataSourceDefinition(
        source_name="CLOUD_TRAIL_MGMT",
        display_name="CloudTrail Logs using service-linked channel",
        resource_type="AWS::CloudTrail",
        telemetry_source_types=[],
        log_group_pattern="aws/cloudtrail/managementevents",
        cw_data_source_name="aws_cloudtrail",
        cw_data_source_type="management",
        telemetry_config={"service": "cloudtrail", "enable_management_events": True, "read_write_type": "All", "use_service_linked_channel": True},
    ),
    DataSourceDefinition(
        source_name="LAMBDA_EXECUTION",
        display_name="CloudTrail Logs using service-linked channel",
        resource_type="AWS::CloudTrail",
        telemetry_source_types=[],
        log_group_pattern="aws/cloudtrail/dataevents",
        cw_data_source_name="aws_cloudtrail",
        cw_data_source_type="data",
        telemetry_config={"service": "cloudtrail", "enable_data_events": True, "resource_type": "AWS::Lambda::Function"},
    ),
    DataSourceDefinition(
        source_name="S3_DATA",
        display_name="CloudTrail S3 Data Events",
        resource_type="AWS::CloudTrail",
        telemetry_source_types=[],
        log_group_pattern="aws/cloudtrail/dataevents",
        cw_data_source_name="aws_cloudtrail",
        cw_data_source_type="data",
        telemetry_config={"service": "cloudtrail", "enable_data_events": True, "resource_type": "AWS::S3::Object"},
    ),
    DataSourceDefinition(
        source_name="EKS_AUDIT",
        display_name="Amazon EKS Control Plane Logs",
        resource_type="AWS::EKS::Cluster",
        telemetry_source_types=["EKS_AUDIT_LOGS"],
        log_group_pattern="/aws/eks/{cluster-name}/cluster",
        cw_data_source_name="amazon_eks",
        cw_data_source_type="audit",
        telemetry_config={"service": "eks", "enable_audit_logs": True},
    ),
    DataSourceDefinition(
        source_name="WAF",
        display_name="AWS WAF Web ACL Logs",
        resource_type="AWS::WAFv2::WebACL",
        telemetry_source_types=[],
        log_group_pattern="aws-waf-logs-sl2cw",
        cw_data_source_name="aws_waf",
        cw_data_source_type="access",
        telemetry_config={"service": "wafv2", "enable_logging": True},
    ),
    DataSourceDefinition(
        source_name="SH_FINDINGS",
        display_name="AWS Security Hub CSPM Findings",
        resource_type="AWS::SecurityHub::Hub",
        telemetry_source_types=[],
        log_group_pattern="aws/securityhub_cspm/findings",
        cw_data_source_name="aws_security_hub_cspm",
        cw_data_source_type="asff_finding",
        telemetry_config={"service": "securityhub", "enable_findings_export": True},
    ),
    DataSourceDefinition(
        source_name="NLB_ACCESS",
        display_name="NLB Access Logs",
        resource_type="AWS::ElasticLoadBalancingV2::LoadBalancer",
        telemetry_source_types=[],
        log_group_pattern="/aws/nlb/access-logs",
        cw_data_source_name="aws_nlb",
        cw_data_source_type="access",
        telemetry_config={"service": "elasticloadbalancingv2", "enable_access_logs": True},
    ),
    # ── Auto-added (TODO: complete configuration) ──
    DataSourceDefinition(
        source_name="BEDROCK_AGENTCORE",
        display_name="Amazon Bedrock AgentCore",
        resource_type="AWS::BedrockAgentCore::Runtime",
        telemetry_source_types=[],  # TODO: set TelemetrySourceTypes
        log_group_pattern="/aws/bedrock/agentcore",
        cw_data_source_name="amazon_bedrock_agentcore",
        cw_data_source_type="runtime_application",
        telemetry_config={},  # TODO: set telemetry config
    ),
    DataSourceDefinition(
        source_name="BEDROCK_AGENTCORE_GATEWAY",
        display_name="Amazon Bedrock Agentcore Gateway",
        resource_type="AWS::BedrockAgentCore::Runtime",
        telemetry_source_types=[],  # TODO: set TelemetrySourceTypes
        log_group_pattern="/aws/bedrock/agentcore",
        cw_data_source_name="amazon_bedrock_agentcore",
        cw_data_source_type="gateway_application",
        telemetry_config={},  # TODO: set telemetry config
    ),
    DataSourceDefinition(
        source_name="BEDROCK_AGENTCORE_MEMORY",
        display_name="Amazon Bedrock Agentcore Memory",
        resource_type="AWS::BedrockAgentCore::Runtime",
        telemetry_source_types=[],  # TODO: set TelemetrySourceTypes
        log_group_pattern="/aws/bedrock/agentcore",
        cw_data_source_name="amazon_bedrock_agentcore",
        cw_data_source_type="memory_application",
        telemetry_config={},  # TODO: set telemetry config
    ),
    DataSourceDefinition(
        source_name="BEDROCK_AGENTCORE_BROWSER",
        display_name="Amazon Bedrock AgentCore Browser",
        resource_type="AWS::BedrockAgentCore::Browser",
        telemetry_source_types=[],  # TODO: set TelemetrySourceTypes
        log_group_pattern="/aws/bedrock/agentcore",
        cw_data_source_name="amazon_bedrock_agentcore",
        cw_data_source_type="browser_usage",
        telemetry_config={},  # TODO: set telemetry config
    ),
    DataSourceDefinition(
        source_name="BEDROCK_AGENTCORE_CODE_INTERPRETER",
        display_name="Amazon Bedrock AgentCore Code Interpreter",
        resource_type="AWS::BedrockAgentCore::CodeInterpreter",
        telemetry_source_types=[],  # TODO: set TelemetrySourceTypes
        log_group_pattern="/aws/bedrock/agentcore",
        cw_data_source_name="amazon_bedrock_agentcore",
        cw_data_source_type="code_interpreter_application",
        telemetry_config={},  # TODO: set telemetry config
    ),
    DataSourceDefinition(
        source_name="BEDROCK_AGENTCORE_WORKLOAD_IDENTITY",
        display_name="Amazon Bedrock Agentcore Workload Identity",
        resource_type="AWS::BedrockAgentCore::Runtime",
        telemetry_source_types=[],  # TODO: set TelemetrySourceTypes
        log_group_pattern="/aws/bedrock/agentcore",
        cw_data_source_name="amazon_bedrock_agentcore",
        cw_data_source_type="identity_workload_application",
        telemetry_config={},  # TODO: set telemetry config
    ),
    DataSourceDefinition(
        source_name="CLOUDFRONT",
        display_name="Amazon CloudFront Distribution",
        resource_type="AWS::CloudFront::Distribution",
        telemetry_source_types=[],
        log_group_pattern="/aws/cloudfront",
        cw_data_source_name="amazon_cloudfront",
        cw_data_source_type="access",
        telemetry_config={"service": "cloudfront", "enable_logging": True},
    ),
    DataSourceDefinition(
        source_name="EC2",
        display_name="Amazon EC2",
        resource_type="AWS::EC2::Instance",
        telemetry_source_types=[],
        log_group_pattern="/aws/ec2",
        cw_data_source_name="amazon_ec2",
        cw_data_source_type="verified_access",
        telemetry_config={"service": "ec2", "enable_logging": True},
    ),
    DataSourceDefinition(
        source_name="SH_FINDINGS_STANDARD",
        display_name="AWS Security Hub Compliance Findings",
        resource_type="AWS::SecurityHub::HubV2",
        telemetry_source_types=[],
        log_group_pattern="aws/securityhub/findings",
        cw_data_source_name="aws_security_hub",
        cw_data_source_type="compliance_finding",
        telemetry_config={"service": "securityhub", "enable_findings_export": True},
    ),

]


# ═══════════════════════════════════════════════════════════════════════════════
# Derived lookups — used by generators, mapper, web UI, and check-updates.
# Do NOT edit below — these are auto-built from DATA_SOURCES above.
# ═══════════════════════════════════════════════════════════════════════════════

# Keyed by source_name for fast lookup (all sources, including incomplete)
DATA_SOURCE_BY_NAME: dict[str, DataSourceDefinition] = {ds.source_name: ds for ds in DATA_SOURCES}

# For generators: ONLY complete sources — source_name -> {"ResourceType": ..., ...}
SOURCE_TO_TELEMETRY: dict[str, dict] = {
    ds.source_name: {
        "ResourceType": ds.resource_type,
        "TelemetryType": ds.telemetry_type,
        "TelemetrySourceTypes": ds.telemetry_source_types,
    }
    for ds in DATA_SOURCES
    if ds.is_complete
}

# For mapper: ONLY complete sources — source_name -> log group pattern
SOURCE_LOG_GROUPS: dict[str, str] = {
    ds.source_name: ds.log_group_pattern
    for ds in DATA_SOURCES
    if ds.is_complete and ds.log_group_pattern
}

# For mapper: ONLY complete sources — source_name -> telemetry config blob
SOURCE_TELEMETRY_CONFIGS: dict[str, dict] = {
    ds.source_name: ds.telemetry_config
    for ds in DATA_SOURCES
    if ds.is_complete
}

# For slot 4 (S3 Tables Integration): log_group_pattern -> {name, type} for LogSources
LOG_GROUP_TO_DATA_SOURCE: dict[str, dict] = {
    ds.log_group_pattern: {"name": ds.cw_data_source_name, "type": ds.cw_data_source_type}
    for ds in DATA_SOURCES
    if ds.is_complete and ds.cw_data_source_name and ds.log_group_pattern
}

# For slot 3 (OCSF pipelines): source_name -> {name, type} for pipeline data_source config
SOURCE_TO_CW_DATA_SOURCE: dict[str, dict] = {
    ds.source_name: {"name": ds.cw_data_source_name, "type": ds.cw_data_source_type}
    for ds in DATA_SOURCES
    if ds.is_complete and ds.cw_data_source_name
}

# For check-updates: set of display names we support (all, including incomplete)
SUPPORTED_DISPLAY_NAMES: set[str] = {ds.display_name for ds in DATA_SOURCES}

# For check-updates: set of resource types we support (all, including incomplete, excluding empty/TODO)
SUPPORTED_RESOURCE_TYPES: set[str] = {ds.resource_type for ds in DATA_SOURCES if ds.resource_type and "TODO" not in ds.resource_type}


# ═══════════════════════════════════════════════════════════════════════════════
# JSON overrides — user edits via the web UI are stored here instead of
# rewriting Python source. This avoids code execution risks from importlib.reload().
# ═══════════════════════════════════════════════════════════════════════════════

import json
import pathlib as _pathlib

OVERRIDES_PATH = _pathlib.Path(__file__).parent / "data_source_overrides.json"


def _load_overrides() -> None:
    """Apply JSON overrides to DATA_SOURCES and rebuild derived dicts."""
    if not OVERRIDES_PATH.exists():
        return

    try:
        overrides = json.loads(OVERRIDES_PATH.read_text())
    except (json.JSONDecodeError, OSError):
        return

    if not isinstance(overrides, dict):
        return

    # Replace entries in DATA_SOURCES with overridden versions
    for i, ds in enumerate(DATA_SOURCES):
        if ds.source_name in overrides:
            updates = overrides[ds.source_name]
            if not isinstance(updates, dict):
                continue
            # Build a new frozen dataclass instance with the overrides applied
            fields = {
                "source_name": ds.source_name,
                "display_name": updates.get("display_name", ds.display_name),
                "resource_type": updates.get("resource_type", ds.resource_type),
                "telemetry_type": updates.get("telemetry_type", ds.telemetry_type),
                "telemetry_source_types": updates.get("telemetry_source_types", ds.telemetry_source_types),
                "log_group_pattern": updates.get("log_group_pattern", ds.log_group_pattern),
                "cw_data_source_name": updates.get("cw_data_source_name", ds.cw_data_source_name),
                "cw_data_source_type": updates.get("cw_data_source_type", ds.cw_data_source_type),
                "telemetry_config": updates.get("telemetry_config", ds.telemetry_config),
            }
            DATA_SOURCES[i] = DataSourceDefinition(**fields)

    # Rebuild all derived dicts
    DATA_SOURCE_BY_NAME.clear()
    DATA_SOURCE_BY_NAME.update({ds.source_name: ds for ds in DATA_SOURCES})

    SOURCE_TO_TELEMETRY.clear()
    SOURCE_TO_TELEMETRY.update({
        ds.source_name: {
            "ResourceType": ds.resource_type,
            "TelemetryType": ds.telemetry_type,
            "TelemetrySourceTypes": ds.telemetry_source_types,
        }
        for ds in DATA_SOURCES
        if ds.is_complete
    })

    SOURCE_LOG_GROUPS.clear()
    SOURCE_LOG_GROUPS.update({
        ds.source_name: ds.log_group_pattern
        for ds in DATA_SOURCES
        if ds.is_complete and ds.log_group_pattern
    })

    SOURCE_TELEMETRY_CONFIGS.clear()
    SOURCE_TELEMETRY_CONFIGS.update({
        ds.source_name: ds.telemetry_config
        for ds in DATA_SOURCES
        if ds.is_complete
    })

    SUPPORTED_DISPLAY_NAMES.clear()
    SUPPORTED_DISPLAY_NAMES.update(ds.display_name for ds in DATA_SOURCES)

    SUPPORTED_RESOURCE_TYPES.clear()
    SUPPORTED_RESOURCE_TYPES.update(
        ds.resource_type for ds in DATA_SOURCES
        if ds.resource_type and "TODO" not in ds.resource_type
    )


_load_overrides()
