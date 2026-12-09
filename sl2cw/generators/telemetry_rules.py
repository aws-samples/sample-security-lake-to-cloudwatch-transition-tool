"""Shared builder for organization telemetry rules.

The CloudFormation generator builds its rules inline. The Terraform and CDK
generators use this helper so that all three formats produce the same rules,
destination configuration and region scope.
"""

from __future__ import annotations

from typing import Any, Optional

from sl2cw.data_sources import SOURCE_TO_TELEMETRY as _SOURCE_TO_TELEMETRY
from sl2cw.generators.sanitize import safe_resource_name
from sl2cw.planning.models import GenerationPlan, TelemetryRegionScope

VALID_RESOURCE_TYPES = {
    "AWS::EC2::VPC",
    "AWS::WAFv2::WebACL",
    "AWS::CloudTrail",
    "AWS::EKS::Cluster",
    "AWS::ElasticLoadBalancingV2::LoadBalancer",
    "AWS::EC2::Instance",
    "AWS::SecurityHub::Hub",
}

VPC_FLOW_LOG_FORMAT = (
    "${account-id} ${action} ${az-id} ${bytes} ${dstaddr} ${dstport} ${end} "
    "${encryption-status} ${flow-direction} ${instance-id} ${interface-id} "
    "${log-status} ${packets} ${pkt-dst-aws-service} ${pkt-dstaddr} "
    "${pkt-src-aws-service} ${pkt-srcaddr} ${protocol} ${region} ${reject-reason} "
    "${resource-id} ${srcaddr} ${start} ${sublocation-id} ${sublocation-type} "
    "${subnet-id} ${tcp-flags} ${traffic-path} ${type} ${version} ${vpc-id}"
)


def _retention_days(plan: GenerationPlan) -> Optional[int]:
    valid = [rm.mapped_days for rm in plan.retention_mappings if rm.mapped_days is not None]
    return max(valid) if valid else None


def _cloudtrail_selectors(sources: list[str]) -> list[dict[str, Any]]:
    selectors: list[dict[str, Any]] = []
    if "CLOUD_TRAIL_MGMT" in sources:
        selectors.append({
            "Name": "ManagementEvents",
            "FieldSelectors": [{"Field": "eventCategory", "Equals": ["Management"]}],
        })
    data_types = []
    if "S3_DATA" in sources:
        data_types.append("AWS::S3::Object")
    if "LAMBDA_EXECUTION" in sources:
        data_types.append("AWS::Lambda::Function")
    for i, rt in enumerate(data_types):
        selectors.append({
            "Name": f"DataEvents{i}",
            "FieldSelectors": [
                {"Field": "eventCategory", "Equals": ["Data"]},
                {"Field": "resources.type", "Equals": [rt]},
            ],
        })
    return selectors


def build_telemetry_rules(plan: GenerationPlan) -> list[dict[str, Any]]:
    """Return one dict per telemetry rule, using CloudFormation property names.

    Keys: sources, primary_source, rule_name, ResourceType, TelemetryType,
    TelemetrySourceTypes, Destination (dict or None), AllRegions (bool),
    Regions (list), Scope (str or None).
    """
    retention = _retention_days(plan)
    rule_map: dict[str, dict[str, Any]] = {}
    rule_sources: dict[str, list[str]] = {}

    for sm in plan.source_mappings:
        mapping = _SOURCE_TO_TELEMETRY.get(sm.source_name)
        if not mapping:
            raise ValueError(
                f"Source '{sm.source_name}' (account={sm.account_id}, region={sm.region}) "
                f"has no telemetry mapping in SOURCE_TO_TELEMETRY. Cannot generate IaC "
                f"without a valid mapping."
            )
        if mapping["ResourceType"] not in VALID_RESOURCE_TYPES:
            continue
        # One rule per (ResourceType, TelemetryType); VPC flow logs and Route 53
        # resolver query logs share a resource type, so they are kept apart by
        # their telemetry source type.
        key = f"{mapping['ResourceType']}|{mapping['TelemetryType']}"
        if mapping["ResourceType"] != "AWS::CloudTrail" and mapping["TelemetrySourceTypes"]:
            key = f"{key}|{mapping['TelemetrySourceTypes'][0]}"
        if key not in rule_map:
            rule_map[key] = {
                "ResourceType": mapping["ResourceType"],
                "TelemetryType": mapping["TelemetryType"],
                "TelemetrySourceTypes": list(mapping["TelemetrySourceTypes"]),
            }
            rule_sources[key] = []
        else:
            for tst in mapping["TelemetrySourceTypes"]:
                if tst not in rule_map[key]["TelemetrySourceTypes"]:
                    rule_map[key]["TelemetrySourceTypes"].append(tst)
        if sm.source_name not in rule_sources[key]:
            rule_sources[key].append(sm.source_name)

    rules: list[dict[str, Any]] = []
    for key, mapping in rule_map.items():
        sources = rule_sources[key]
        primary = sources[0]
        dest: Optional[dict[str, Any]] = None

        def base_dest(pattern: Optional[str] = None) -> dict[str, Any]:
            d: dict[str, Any] = {"DestinationType": "cloud-watch-logs"}
            if pattern:
                d["DestinationPattern"] = pattern
            if retention:
                d["RetentionInDays"] = retention
            return d

        if mapping["ResourceType"] == "AWS::CloudTrail":
            dest = base_dest()
            dest["CloudtrailParameters"] = {"AdvancedEventSelectors": _cloudtrail_selectors(sources)}
        elif "VPC_FLOW" in sources:
            dest = base_dest("/aws/vpc/flow")
            dest["VPCFlowLogParameters"] = {
                "LogFormat": VPC_FLOW_LOG_FORMAT,
                "MaxAggregationInterval": 600,
                "TrafficType": "ALL",
            }
        elif "ROUTE53" in sources:
            dest = base_dest("/aws/route53/queryresolver")
        elif "EKS_AUDIT" in sources:
            dest = base_dest()
        elif "WAF" in sources:
            dest = base_dest("aws-waf-logs-sl2cw")

        if plan.options.telemetry_region_scope == TelemetryRegionScope.ALL_REGIONS:
            all_regions, regions = True, []
        else:
            all_regions = False
            regions = sorted(plan.options.telemetry_selected_regions) or sorted(
                {s.region for s in plan.source_mappings if s.source_name in sources}
            )

        rules.append({
            "sources": sources,
            "primary_source": primary,
            "rule_name": safe_resource_name(f"sl2cw-telemetry-{primary.lower().replace('_', '-')}"),
            "ResourceType": mapping["ResourceType"],
            "TelemetryType": mapping["TelemetryType"],
            "TelemetrySourceTypes": mapping["TelemetrySourceTypes"],
            "Destination": dest,
            "AllRegions": all_regions,
            "Regions": regions,
            "Scope": getattr(plan.options, "scope", None),
        })
    return rules
