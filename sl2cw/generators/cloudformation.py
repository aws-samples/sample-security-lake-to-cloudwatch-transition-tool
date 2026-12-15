"""CloudFormation YAML generator using ObservabilityAdmin resources."""

from __future__ import annotations

import json
from typing import Optional

from sl2cw.generators.base import IaCGenerator
from sl2cw.generators.sanitize import one_line, unique_id, yaml_safe, safe_resource_name
from sl2cw.planning.models import IaCFile, GenerationPlan, TelemetryRegionScope
from sl2cw.data_sources import SOURCE_TO_TELEMETRY as _SOURCE_TO_TELEMETRY, LOG_GROUP_TO_DATA_SOURCE as _LOG_GROUP_TO_DATA_SOURCE, SOURCE_TO_CW_DATA_SOURCE as _SOURCE_TO_CW

# ─── PENDING DECISION (Bug 27) ───────────────────────────────────────────────
# The EKS centralization destination log-group name. A STATIC pattern collapses
# ALL matching EKS source log groups (/aws/eks/*/cluster) into ONE destination
# log group. The naming scheme is an OPEN QUESTION for the broader team.
# CONSTRAINT: must NOT start with 'aws/' (backend rejects reserved prefix).
# Change this single constant to adjust the destination name globally.
EKS_CENTRALIZED_LOG_GROUP_NAME = "centralized/eks-audit"

_VALID_RESOURCE_TYPES = {
    "AWS::EC2::VPC",
    "AWS::WAFv2::WebACL",
    "AWS::CloudTrail",
    "AWS::EKS::Cluster",
    "AWS::ElasticLoadBalancingV2::LoadBalancer",
    "AWS::EC2::Instance",
    "AWS::SecurityHub::Hub",
}

# OCSF schema names for pipeline processor (different from data_source_name)
_OCSF_SCHEMA = {
    "CLOUD_TRAIL_MGMT": "cloud_trail",
    "LAMBDA_EXECUTION": "cloud_trail",
    "S3_DATA": "cloud_trail",
    "VPC_FLOW": "vpc_flow",
    "ROUTE53": "route53_resolver",
    "EKS_AUDIT": "eks_audit",
    "WAF": "aws_waf",
    "SH_FINDINGS": "security_hub_cspm",
}


def _safe_id(name: str) -> str:
    """Convert a string to a safe CloudFormation logical ID."""
    return "".join(c if c.isalnum() else "" for c in name)


class CloudFormationGenerator(IaCGenerator):

    # ── Slot 1: Telemetry Enablement ──────────────────────────────────

    def generate_telemetry_enablement(self, plan: GenerationPlan) -> IaCFile:
        region_desc = (
            "All Regions" if plan.options.telemetry_region_scope == TelemetryRegionScope.ALL_REGIONS
            else "Selected Regions ({})".format(", ".join(plan.options.telemetry_selected_regions))
        )

        # Determine retention for telemetry rule DestinationConfiguration.
        # Use the max mapped_days across all regions to avoid data loss.
        retention_days: Optional[int] = None
        if plan.retention_mappings:
            valid = [rm.mapped_days for rm in plan.retention_mappings if rm.mapped_days is not None]
            retention_days = max(valid) if valid else None
        lines = [
            "AWSTemplateFormatVersion: '2010-09-09'",
            "Description: >-",
            "  Organization Telemetry Rules - enables telemetry collection for each",
            "  Security Lake source type using AWS::ObservabilityAdmin::OrganizationTelemetryRule.",
            f"  Region scope: {region_desc}.",
            "",
            "Resources:",
        ]

        # Deduplicate by ResourceType+TelemetryType - merge TelemetrySourceTypes when
        # multiple Security Lake sources map to the same CW telemetry rule.
        # Example: S3_DATA and LAMBDA_EXECUTION both map to AWS::CloudTrail data events.
        rule_map: dict[str, dict] = {}  # key: "ResourceType|TelemetryType" -> merged mapping
        rule_sources: dict[str, list[str]] = {}  # key -> list of source_names (for comments)

        for sm in plan.source_mappings:
            mapping = _SOURCE_TO_TELEMETRY.get(sm.source_name)
            if not mapping:
                raise ValueError(
                    f"Source '{sm.source_name}' (account={sm.account_id}, region={sm.region}) "
                    f"has no telemetry mapping in SOURCE_TO_TELEMETRY. This source is either "
                    f"unsupported or its data source definition is incomplete. Cannot generate "
                    f"IaC without a valid mapping."
                )
            if mapping["ResourceType"] not in _VALID_RESOURCE_TYPES:
                continue
            key = f"{mapping['ResourceType']}|{mapping['TelemetryType']}"
            # Org-level API enforces one rule per (ResourceType, TelemetryType).
            # VPC_FLOW and ROUTE53 both use AWS::EC2::VPC but the console creates them
            # separately. This is an open question requiring investigation.
            if mapping["ResourceType"] != "AWS::CloudTrail" and mapping["TelemetrySourceTypes"]:
                key = f"{mapping['ResourceType']}|{mapping['TelemetryType']}|{mapping['TelemetrySourceTypes'][0]}"
            if key not in rule_map:
                rule_map[key] = {
                    "ResourceType": mapping["ResourceType"],
                    "TelemetryType": mapping["TelemetryType"],
                    "TelemetrySourceTypes": list(mapping["TelemetrySourceTypes"]),
                }
                rule_sources[key] = []
            else:
                # Merge TelemetrySourceTypes (deduplicated)
                for tst in mapping["TelemetrySourceTypes"]:
                    if tst not in rule_map[key]["TelemetrySourceTypes"]:
                        rule_map[key]["TelemetrySourceTypes"].append(tst)
            if sm.source_name not in rule_sources[key]:
                rule_sources[key].append(sm.source_name)

        resource_count = 0
        for key, mapping in rule_map.items():
            sources_in_rule = rule_sources[key]
            # Use first source name for the logical ID, or a combined name
            primary_source = sources_in_rule[0]
            logical_id = f"TelemetryRule{_safe_id(primary_source)}"
            rule_name = safe_resource_name(f"sl2cw-telemetry-{primary_source.lower().replace('_', '-')}")

            # Add comment if multiple SL sources merged into one rule
            if len(sources_in_rule) > 1:
                lines.append(f"  # Merged from Security Lake sources: {', '.join(sources_in_rule)}")

            lines.append(f"  {logical_id}:")
            lines.append(f"    Type: AWS::ObservabilityAdmin::OrganizationTelemetryRule")
            lines.append(f"    Properties:")
            lines.append(f"      RuleName: {yaml_safe(rule_name)}")
            lines.append(f"      Rule:")
            lines.append(f"        ResourceType: {yaml_safe(mapping['ResourceType'])}")
            lines.append(f"        TelemetryType: {yaml_safe(mapping['TelemetryType'])}")
            if mapping["TelemetrySourceTypes"]:
                lines.append(f"        TelemetrySourceTypes:")
                for tst in mapping["TelemetrySourceTypes"]:
                    lines.append(f"          - {yaml_safe(tst)}")
            # CloudTrail requires DestinationConfiguration with CloudtrailParameters
            if mapping["ResourceType"] == "AWS::CloudTrail":
                lines.append(f"        DestinationConfiguration:")
                lines.append(f"          DestinationType: cloud-watch-logs")
                if retention_days:
                    lines.append(f"          RetentionInDays: {retention_days}")
                lines.append(f"          CloudtrailParameters:")
                lines.append(f"            AdvancedEventSelectors:")
                has_mgmt = "CLOUD_TRAIL_MGMT" in sources_in_rule
                has_data = "LAMBDA_EXECUTION" in sources_in_rule or "S3_DATA" in sources_in_rule
                if has_mgmt:
                    lines.append(f"              - Name: ManagementEvents")
                    lines.append(f"                FieldSelectors:")
                    lines.append(f"                  - Field: eventCategory")
                    lines.append(f"                    Equals:")
                    lines.append(f"                      - Management")
                if has_data:
                    data_resource_types = []
                    if "S3_DATA" in sources_in_rule:
                        data_resource_types.append("AWS::S3::Object")
                    if "LAMBDA_EXECUTION" in sources_in_rule:
                        data_resource_types.append("AWS::Lambda::Function")
                    for i, rt in enumerate(data_resource_types):
                        lines.append(f"              - Name: DataEvents{i}")
                        lines.append(f"                FieldSelectors:")
                        lines.append(f"                  - Field: eventCategory")
                        lines.append(f"                    Equals:")
                        lines.append(f"                      - Data")
                        lines.append(f"                  - Field: resources.type")
                        lines.append(f"                    Equals:")
                        lines.append(f"                      - {rt}")
            # VPC Flow Logs requires DestinationConfiguration with VPCFlowLogParameters
            if "VPC_FLOW" in sources_in_rule:
                lines.append(f"        DestinationConfiguration:")
                lines.append(f"          DestinationType: cloud-watch-logs")
                lines.append(f"          DestinationPattern: /aws/vpc/flow")
                if retention_days:
                    lines.append(f"          RetentionInDays: {retention_days}")
                lines.append(f"          VPCFlowLogParameters:")
                lines.append(f"            LogFormat: '${{account-id}} ${{action}} ${{az-id}} ${{bytes}} ${{dstaddr}} ${{dstport}} ${{end}} ${{encryption-status}} ${{flow-direction}} ${{instance-id}} ${{interface-id}} ${{log-status}} ${{packets}} ${{pkt-dst-aws-service}} ${{pkt-dstaddr}} ${{pkt-src-aws-service}} ${{pkt-srcaddr}} ${{protocol}} ${{region}} ${{reject-reason}} ${{resource-id}} ${{srcaddr}} ${{start}} ${{sublocation-id}} ${{sublocation-type}} ${{subnet-id}} ${{tcp-flags}} ${{traffic-path}} ${{type}} ${{version}} ${{vpc-id}}'")
                lines.append(f"            MaxAggregationInterval: 600")
                lines.append(f"            TrafficType: ALL")
            # Route53 requires DestinationConfiguration
            if "ROUTE53" in sources_in_rule:
                lines.append(f"        DestinationConfiguration:")
                lines.append(f"          DestinationType: cloud-watch-logs")
                lines.append(f"          DestinationPattern: /aws/route53/queryresolver")
                if retention_days:
                    lines.append(f"          RetentionInDays: {retention_days}")
            # EKS requires DestinationConfiguration
            if "EKS_AUDIT" in sources_in_rule:
                lines.append(f"        DestinationConfiguration:")
                lines.append(f"          DestinationType: cloud-watch-logs")
                if retention_days:
                    lines.append(f"          RetentionInDays: {retention_days}")
            # WAF requires DestinationConfiguration
            if "WAF" in sources_in_rule:
                lines.append(f"        DestinationConfiguration:")
                lines.append(f"          DestinationType: cloud-watch-logs")
                lines.append(f"          DestinationPattern: aws-waf-logs-sl2cw")
                if retention_days:
                    lines.append(f"          RetentionInDays: {retention_days}")
            # Region scope
            if plan.options.telemetry_region_scope == TelemetryRegionScope.ALL_REGIONS:
                lines.append(f"        AllRegions: true")
            else:
                lines.append(f"        AllRegions: false")
                if plan.options.telemetry_selected_regions:
                    lines.append(f"        Regions:")
                    for region in sorted(plan.options.telemetry_selected_regions):
                        lines.append(f"          - {yaml_safe(region)}")
                else:
                    # Fall back to regions discovered from all merged sources
                    source_regions = sorted({
                        s.region for s in plan.source_mappings
                        if s.source_name in sources_in_rule
                    })
                    if source_regions:
                        lines.append(f"        Regions:")
                        for region in source_regions:
                            lines.append(f"          - {yaml_safe(region)}")
            if plan.options.scope:
                lines.append(f"        Scope: {json.dumps(plan.options.scope)}")
            lines.append("")
            resource_count += 1

        if resource_count == 0:
            lines.append("  # No telemetry rules generated - no recognized source types found.")
            lines.append("  WaitHandle:")
            lines.append("    Type: AWS::CloudFormation::WaitConditionHandle")
            lines.append("")

        content = "\n".join(lines) + "\n"
        return IaCFile(filename="01-telemetry-enablement.yaml", content=content, deployment_order=1)

    # ── Slot 2: Centralization Rules ──────────────────────────────────

    def generate_centralization_rules(self, plan: GenerationPlan) -> IaCFile:
        # Collect ALL unique source regions across all sources
        all_regions = sorted({sm.region for sm in plan.source_mappings})

        # Use destination from plan options, or fall back to parameters
        dest_account = plan.options.destination_account_id
        dest_region = plan.options.destination_region

        lines = [
            "AWSTemplateFormatVersion: '2010-09-09'",
            "Description: >-",
            "  Single Organization Centralization Rule - centralizes all telemetry data",
            "  from all source regions to a single destination account/region.",
            "",
        ]

        # Only add Parameters if destination wasn't specified in plan options
        has_params = not dest_account or not dest_region
        if has_params:
            lines.append("Parameters:")
            if not dest_account:
                lines.extend([
                    "  DestinationAccountId:",
                    "    Type: String",
                    "    Description: The AWS account ID where centralized logs will be stored.",
                ])
            if not dest_region:
                lines.extend([
                    "  DestinationRegion:",
                    "    Type: String",
                    "    Description: The AWS region where centralized logs will be stored.",
                    "    Default: us-east-1",
                ])
            lines.append("")

        lines.append("Resources:")

        # Check if EKS_AUDIT is present among source mappings
        has_eks = any(sm.source_name == "EKS_AUDIT" for sm in plan.source_mappings)

        if all_regions:
            account_ref = f"'{dest_account}'" if dest_account else "!Ref DestinationAccountId"
            region_ref = f"'{dest_region}'" if dest_region else "!Ref DestinationRegion"

            # Default rule: centralizes all EXCEPT EKS log groups (to avoid double-centralization)
            lines.append("  CentralizationRule:")
            lines.append("    Type: AWS::ObservabilityAdmin::OrganizationCentralizationRule")
            lines.append("    Properties:")
            lines.append("      RuleName: sl2cw-centralize-all")
            lines.append("      Rule:")
            lines.append("        Source:")
            lines.append(f"          Scope: {json.dumps(plan.options.scope) if plan.options.scope else chr(39) + chr(42) + chr(39)}")
            lines.append("          Regions:")
            for r in all_regions:
                lines.append(f"            - {r}")
            lines.append("          SourceLogsConfiguration:")
            lines.append("            EncryptedLogGroupStrategy: SKIP")
            lines.append("            LogGroupSelectionCriteria: \"LogGroupName LIKE '%' AND LogGroupName NOT LIKE '/aws/eks/%'\"")
            lines.append("        Destination:")
            lines.append(f"          Account: {account_ref}")
            lines.append(f"          Region: {region_ref}")
            lines.append("")

            # Dedicated EKS centralization rule: collapses all EKS log groups into ONE
            # static destination via LogGroupNamePattern (live-validated, see
            # centralization-experiment-results-cfn.md).
            if has_eks:
                lines.append("  CentralizationRuleEks:")
                lines.append("    Type: AWS::ObservabilityAdmin::OrganizationCentralizationRule")
                lines.append("    Properties:")
                lines.append("      RuleName: sl2cw-centralize-eks")
                lines.append("      Rule:")
                lines.append("        Source:")
                lines.append(f"          Scope: {json.dumps(plan.options.scope) if plan.options.scope else chr(39) + chr(42) + chr(39)}")
                lines.append("          Regions:")
                for r in all_regions:
                    lines.append(f"            - {r}")
                lines.append("          SourceLogsConfiguration:")
                lines.append("            EncryptedLogGroupStrategy: SKIP")
                lines.append("            LogGroupSelectionCriteria: \"LogGroupName LIKE '/aws/eks/%'\"")
                lines.append("        Destination:")
                lines.append(f"          Account: {account_ref}")
                lines.append(f"          Region: {region_ref}")
                lines.append("          DestinationLogsConfiguration:")
                lines.append("            LogGroupNameConfiguration:")
                lines.append(f"              LogGroupNamePattern: {EKS_CENTRALIZED_LOG_GROUP_NAME}")
                lines.append("")

            # S3 Tables Integration - only when LakeFormation subscribers exist
            has_lf_subs = any(sm.delivery_mechanism == "S3_TABLES" for sm in plan.subscriber_mappings)
            if has_lf_subs:
                account_id_ref = f"'{dest_account}'" if dest_account else "!Ref DestinationAccountId"
                account_id_sub = dest_account or "${DestinationAccountId}"
                lines.append("  # --- S3 Tables Integration (for LakeFormation subscribers) ---")
                lines.append("")
                lines.append("  S3TableIntegrationRole:")
                lines.append("    Type: AWS::IAM::Role")
                lines.append("    Properties:")
                lines.append("      AssumeRolePolicyDocument:")
                lines.append("        Version: '2012-10-17'")
                lines.append("        Statement:")
                lines.append("          - Effect: Allow")
                lines.append("            Principal:")
                lines.append("              Service: logs.amazonaws.com")
                lines.append("            Action: sts:AssumeRole")
                lines.append("            Condition:")
                lines.append("              StringEquals:")
                lines.append(f"                aws:SourceAccount: {account_id_ref}")
                lines.append("      Policies:")
                lines.append("        - PolicyName: S3TableWrite")
                lines.append("          PolicyDocument:")
                lines.append("            Version: '2012-10-17'")
                lines.append("            Statement:")
                lines.append("              - Effect: Allow")
                lines.append("                Action: logs:integrateWithS3Table")
                lines.append(f"                Resource: !Sub 'arn:aws:logs:${{AWS::Region}}:{account_id_sub}:log-group:*'")
                lines.append("                Condition:")
                lines.append("                  StringEquals:")
                lines.append(f"                    aws:ResourceAccount: {account_id_ref}")
                lines.append("")
                lines.append("  S3TableIntegration:")
                lines.append("    Type: AWS::ObservabilityAdmin::S3TableIntegration")
                lines.append("    Properties:")
                lines.append("      Encryption:")
                lines.append("        SseAlgorithm: AES256")
                lines.append("      RoleArn: !GetAtt S3TableIntegrationRole.Arn")
                # LogSources associates each discovered AWS source with the integration so
                # CloudWatch creates the per-source Iceberg table in the `logs` namespace.
                # Without it the integration produces an empty namespace and LakeFormation
                # subscribers get Athena TABLE_NOT_FOUND (table = <Name>__<Type>).
                # DEDUPE by (Name, Type): S3_DATA + LAMBDA_EXECUTION both map to
                # aws_cloudtrail/data, so emit that pair once. SKIP incomplete sources and
                # sources lacking cw_data_source_name/type - SOURCE_TO_CW_DATA_SOURCE only
                # contains complete sources that carry a cw_data_source_name.
                _log_sources: list[tuple[str, str]] = []
                _seen_ls: set[tuple[str, str]] = set()
                for _sm in plan.source_mappings:
                    _cw = _SOURCE_TO_CW.get(_sm.source_name)
                    if not _cw:
                        continue
                    _ls_name = _cw.get("name", "")
                    _ls_type = _cw.get("type", "")
                    if not _ls_name or not _ls_type:
                        continue
                    _ls_key = (_ls_name, _ls_type)
                    if _ls_key in _seen_ls:
                        continue
                    _seen_ls.add(_ls_key)
                    _log_sources.append((_ls_name, _ls_type))
                if _log_sources:
                    lines.append("      LogSources:")
                    for _ls_name, _ls_type in _log_sources:
                        lines.append(f"        - Name: {yaml_safe(_ls_name)}")
                        lines.append(f"          Type: {yaml_safe(_ls_type)}")
                lines.append("")
                lines.append("  # NOTE: the s3tablescatalog Glue federated catalog is auto-created by the")
                lines.append("  # S3 Tables analytics integration above (it materializes the aws-cloudwatch")
                lines.append("  # table bucket, the s3tablescatalog federated catalog, and the logs namespace).")
                lines.append("  # Do NOT create it via AWS::Glue::Catalog - it is system-managed and is")
                lines.append("  # invisible to glue:GetCatalog yet blocks glue:CreateCatalog with")
                lines.append("  # AlreadyExistsException, which fails this stack on deploy.")
                lines.append("")
        else:
            lines.append("  # No centralization rule generated - no source regions found.")
            lines.append("  WaitHandle:")
            lines.append("    Type: AWS::CloudFormation::WaitConditionHandle")
            lines.append("")

        content = "\n".join(lines) + "\n"
        return IaCFile(filename="02-centralization-rules.yaml", content=content, deployment_order=2)

    # ── Slot 3: OCSF Transformers (optional) ──────────────────────────

    def generate_ocsf_transformers(self, plan: GenerationPlan) -> Optional[IaCFile]:
        # Collect sources that have OCSF enabled (per-source config)
        ocsf_sources = []
        for sm in plan.source_mappings:
            version = plan.options.ocsf_per_source.get(sm.source_name)
            if not version and plan.options.ocsf_version:
                version = plan.options.ocsf_version.value
            if version:
                ocsf_sources.append((sm, version.replace("v", "")))

        if not ocsf_sources:
            return None

        lines = [
            "AWSTemplateFormatVersion: '2010-09-09'",
            "Description: >-",
            "  OCSF Telemetry Pipelines - one pipeline per unique (data_source_name, data_source_type)",
            "  pair. Multiple SL sources sharing the same CW data source share one pipeline.",
            "",
            "Resources:",
            "",
            "  PipelineRole:",
            "    Type: AWS::IAM::Role",
            "    Properties:",
            "      AssumeRolePolicyDocument:",
            "        Version: '2012-10-17'",
            "        Statement:",
            "          - Effect: Allow",
            "            Principal:",
            "              Service: logs.amazonaws.com",
            "            Action: sts:AssumeRole",
            "            Condition:",
            "              StringEquals:",
            "                aws:SourceAccount: !Ref AWS::AccountId",
            "      Policies:",
            "        - PolicyName: PipelineProcessing",
            "          PolicyDocument:",
            "            Version: '2012-10-17'",
            "            Statement:",
            "              - Effect: Allow",
            "                Action: logs:processWithPipeline",
            "                Resource: !Sub 'arn:aws:logs:${AWS::Region}:${AWS::AccountId}:log-group:*'",
            "",
        ]

        # Deduplicate by (data_source_name, data_source_type) - the service enforces
        # at most one pipeline per this pair. E.g. S3_DATA and LAMBDA_EXECUTION both
        # map to (aws_cloudtrail, data) and must share a single pipeline.
        seen_ds: set[tuple[str, str]] = set()
        for sm, version_num in ocsf_sources:
            cw_ds = _SOURCE_TO_CW.get(sm.source_name, {})
            ds_name = cw_ds.get("name", sm.source_name.lower().replace("_", "-"))
            ds_type = cw_ds.get("type", "default")

            ds_key = (ds_name, ds_type)
            if ds_key in seen_ds:
                continue
            seen_ds.add(ds_key)

            ocsf_schema = _OCSF_SCHEMA.get(sm.source_name, ds_name)
            # Pipeline Name max 28 chars.
            _name_abbrevs = {
                ("aws_cloudtrail", "management"): "ct-mgmt",
                ("aws_cloudtrail", "data"): "ct-data",
                ("amazon_vpc", "flow"): "vpc",
                ("amazon_route53", "resolver_query"): "r53",
                ("amazon_eks", "audit"): "eks",
                ("aws_waf", "access"): "waf",
                ("aws_security_hub_cspm", "asff_finding"): "sh-cspm",
            }
            name_suffix = _name_abbrevs.get(ds_key, ds_name[:12])
            pipeline_name = f"sl2cw-ocsf-{name_suffix}"
            logical_id = f"OCSFPipeline{_safe_id(ds_name)}{_safe_id(ds_type)}"

            body_lines = [
                "pipeline:",
                "  source:",
                "    cloudwatch_logs:",
                "      aws:",
                "        sts_role_arn: \"${PipelineRole.Arn}\"",
                "      log_event_metadata:",
                f'        data_source_name: "{ds_name}"',
                f'        data_source_type: "{ds_type}"',
                "  processor:",
                "    - ocsf:",
            ]
            # SH CSPM requires version 1.1 with no mapping_version; all others use 1.5
            if ds_name == "aws_security_hub_cspm":
                body_lines += [
                    "        schema:",
                    f"          {ocsf_schema}:",
                    '        version: "1.1"',
                ]
            else:
                body_lines += [
                    '        version: "1.5"',
                    '        mapping_version: "1.5.0"',
                    "        schema:",
                    f"          {ocsf_schema}:",
                ]
            body_lines += [
                "  sink:",
                "    - cloudwatch_logs:",
                '        log_group: "@original"',
            ]

            lines.append(f"  {logical_id}:")
            lines.append(f"    Type: AWS::ObservabilityAdmin::TelemetryPipelines")
            lines.append(f"    DependsOn: PipelineRole")
            lines.append(f"    Properties:")
            lines.append(f"      Name: {pipeline_name}")
            lines.append(f"      Configuration:")
            lines.append(f"        Body: !Sub |")
            for bl in body_lines:
                lines.append(f"          {bl}")
            lines.append("")

        content = "\n".join(lines) + "\n"
        return IaCFile(filename="03-ocsf-transformers.yaml", content=content, deployment_order=3)

    # ── Slot 4: S3 Tables + Query Access (optional) ───────────────────

    def generate_s3_tables_query_access(self, plan: GenerationPlan) -> Optional[IaCFile]:
        lf_subs = [sm for sm in plan.subscriber_mappings if sm.delivery_mechanism == "S3_TABLES"]
        if not lf_subs:
            return None

        lines = [
            "AWSTemplateFormatVersion: '2010-09-09'",
            "Description: >-",
            "  S3 Tables query access: registers the S3 Tables bucket with Lake Formation and",
            "  grants SELECT+DESCRIBE to Lake Formation subscribers. See the notes below.",
            "",
            "# PREREQUISITES:",
            "# 1. Deploy template 02 (S3 Tables Integration) first.",
            "# 2. This template registers the table buckets with Lake Formation and then creates the",
            "#    s3tablescatalog federated catalog in the AWS Glue Data Catalog (the order matters).",
            "#    If you already turned on the S3 Tables integration with AWS analytics services",
            "#    (S3 console, Table buckets, Enable integration) the catalog exists: deploy with",
            "#    CreateS3TablesCatalog=false.",
            "# 3. Wait for CloudWatch to write data through the integration - the 'logs'",
            "#    database in the s3tablescatalog/aws-cloudwatch catalog is created only",
            "#    after data flows through the S3 Tables Integration. This may take several",
            "#    minutes after telemetry enablement (template 01) is active.",
            "# 4. Verify the database exists: run 'SHOW DATABASES IN s3tablescatalog/aws-cloudwatch'",
            "#    in Athena before deploying this template.",
            "# Grants are skipped for a subscriber whose account is the destination account:",
            "# Lake Formation does not allow granting to the account that owns the catalog.",
            "",
            "Parameters:",
            "  DestinationAccountId:",
            "    Type: String",
            "    Description: The AWS account ID where centralized logs are stored.",
            "  CreateS3TablesCatalog:",
            "    Type: String",
            "    Default: 'true'",
            "    AllowedValues: ['true', 'false']",
            "    Description: Create the s3tablescatalog federated catalog. Use false if it already exists.",
            "",
            "Resources:",
            "  # IAM role for LakeFormation to access S3 Tables",
            "  S3TablesLakeFormationRole:",
            "    Type: AWS::IAM::Role",
            "    Properties:",
            "      RoleName: !Sub 'sl2cw-s3tables-lf-${AWS::AccountId}-${AWS::Region}'",
            "      AssumeRolePolicyDocument:",
            "        Version: '2012-10-17'",
            "        Statement:",
            "          - Effect: Allow",
            "            Principal:",
            "              Service: lakeformation.amazonaws.com",
            "            Action:",
            "              - sts:AssumeRole",
            "              - sts:SetContext",
            "              - sts:SetSourceIdentity",
            "            Condition:",
            "              StringEquals:",
            "                aws:SourceAccount: !Ref AWS::AccountId",
            "      Policies:",
            "        - PolicyName: S3TablesAccess",
            "          PolicyDocument:",
            "            Version: '2012-10-17'",
            "            Statement:",
            "              # NOTE: s3tables:ListTableBuckets does not support resource-level",
            "              # permissions (AWS requires Resource: '*' for list operations).",
            "              # The role's trust policy already restricts assumption to this account.",
            "              - Effect: Allow",
            "                Action:",
            "                  - s3tables:ListTableBuckets",
            "                Resource: '*'",
            "              - Effect: Allow",
            "                Action:",
            "                  - s3tables:GetTableBucket",
            "                  - s3tables:GetNamespace",
            "                  - s3tables:ListNamespaces",
            "                  - s3tables:GetTable",
            "                  - s3tables:ListTables",
            "                  - s3tables:GetTableMetadataLocation",
            "                  - s3tables:GetTableData",
            "                Resource:",
            "                  - !Sub 'arn:aws:s3tables:${AWS::Region}:${AWS::AccountId}:bucket/aws-cloudwatch'",
            "                  - !Sub 'arn:aws:s3tables:${AWS::Region}:${AWS::AccountId}:bucket/aws-cloudwatch/*'",
            "",
            "  # Register S3 Tables bucket with LakeFormation for federated access",
            "  S3TablesLakeFormationResource:",
            "    Type: AWS::LakeFormation::Resource",
            "    DependsOn: S3TablesLakeFormationRole",
            "    Properties:",
            "      ResourceArn: !Sub 'arn:aws:s3tables:${AWS::Region}:${AWS::AccountId}:bucket/*'",
            "      RoleArn: !GetAtt S3TablesLakeFormationRole.Arn",
            "      UseServiceLinkedRole: false",
            "      WithFederation: true",
            "",
            "  # Federated catalog for the table buckets. It must be created after the Lake Formation",
            "  # registration above, otherwise queries fail with a federation error.",
            "  S3TablesCatalog:",
            "    Type: AWS::Glue::Catalog",
            "    Condition: CreateCatalog",
            "    DependsOn: S3TablesLakeFormationResource",
            "    Properties:",
            "      Name: s3tablescatalog",
            "      FederatedCatalog:",
            "        Identifier: !Sub 'arn:aws:s3tables:${AWS::Region}:${AWS::AccountId}:bucket/*'",
            "        ConnectionName: aws:s3tables",
            "      CreateTableDefaultPermissions: []",
            "      CreateDatabaseDefaultPermissions: []",
            "",
        ]

        # Generate LakeFormation permission grants per subscriber
        used_grant_ids: set[str] = set()
        conditions: list[str] = []
        for sub in lf_subs:
            logical_id = unique_id(f"LakeFormationGrant{_safe_id(sub.subscriber_name)}", used_grant_ids)
            principal_parts = sub.principal.split(":")
            subscriber_account_id = principal_parts[4] if len(principal_parts) >= 5 else sub.principal
            principal_literal = one_line(subscriber_account_id).replace("'", "''")
            condition_id = f"{logical_id}Applies"
            conditions.append(f"  {condition_id}: !Not [!Equals [!Ref DestinationAccountId, '{principal_literal}']]")
            lines.append(f"  {logical_id}:")
            lines.append(f"    # Subscriber: {one_line(sub.subscriber_name)}")
            lines.append(f"    Condition: {condition_id}")
            lines.append(f"    DependsOn: [S3TablesLakeFormationResource, S3TablesCatalog]")
            lines.append(f"    Type: AWS::LakeFormation::Permissions")
            lines.append(f"    Properties:")
            lines.append(f"      DataLakePrincipal:")
            lines.append(f"        DataLakePrincipalIdentifier: '{principal_literal}'")
            lines.append(f"      Resource:")
            lines.append(f"        TableResource:")
            lines.append(f"          CatalogId: !Sub '${{DestinationAccountId}}:s3tablescatalog/aws-cloudwatch'")
            lines.append(f"          DatabaseName: logs")
            lines.append(f"          TableWildcard: {{}}")
            lines.append(f"      Permissions:")
            lines.append(f"        - SELECT")
            lines.append(f"        - DESCRIBE")
            lines.append(f"      PermissionsWithGrantOption:")
            lines.append(f"        - SELECT")
            lines.append(f"        - DESCRIBE")
            lines.append("")

        at = lines.index("Resources:")
        lines[at:at] = ["Conditions:", "  CreateCatalog: !Equals [!Ref CreateS3TablesCatalog, 'true']", *conditions, ""]
        content = "\n".join(lines) + "\n"
        return IaCFile(filename="04-s3-tables-and-query-access.yaml", content=content, deployment_order=4)

    # ── Slot 5: Subscription Filters (optional) ──────────────────────

    def generate_subscription_filters(self, plan: GenerationPlan) -> Optional[IaCFile]:
        kinesis_subs = [
            sm for sm in plan.subscriber_mappings
            if sm.delivery_mechanism in ("KINESIS_STREAMS", "KINESIS_FIREHOSE")
        ]
        if not kinesis_subs:
            return None

        lines = [
            "AWSTemplateFormatVersion: '2010-09-09'",
            "Description: CloudWatch Logs subscription filters for Kinesis delivery (S3 subscribers).",
            "",
            "Parameters:",
        ]

        # Note: Log groups are created by telemetry rules (template 01).
        # Template 05 must be deployed AFTER template 01 has propagated.
        # EKS_AUDIT: subscription filter targets the static centralized log group name
        # (not the per-cluster /aws/eks/{cluster-name}/cluster pattern which is invalid).

        eks_source_pattern = "/aws/eks/{cluster-name}/cluster"

        # Identifiers drop characters CloudFormation does not allow, so two subscriber names
        # can map to the same identifier; make each one unique.
        used_suffixes: set[str] = set()
        suffix_by_id = {id(sub): unique_id(_safe_id(sub.subscriber_name), used_suffixes) for sub in kinesis_subs}

        # Generate a DestinationArn and RoleArn parameter per subscriber
        for sub in kinesis_subs:
            param_suffix = suffix_by_id[id(sub)]
            mechanism_label = (
                "Kinesis Data Stream" if sub.delivery_mechanism == "KINESIS_STREAMS"
                else "Kinesis Firehose delivery stream"
            )
            lines.append(f"  DestinationArn{param_suffix}:")
            lines.append(f"    Type: String")
            lines.append(f"    Description: >-")
            lines.append(f"      ARN of the {mechanism_label} for subscriber '{one_line(sub.subscriber_name)}'.")
            lines.append(f"  RoleArn{param_suffix}:")
            lines.append(f"    Type: String")
            lines.append(f"    Description: >-")
            lines.append(f"      IAM role ARN that CloudWatch Logs assumes to put records for subscriber '{one_line(sub.subscriber_name)}'.")

        lines.append("")
        lines.append("Resources:")

        # Track how many subscription filters target each log group.
        # CloudWatch Logs hard limit is 2 subscription filters per log group (cannot be increased).
        CW_SUBSCRIPTION_FILTER_LIMIT = 2
        log_group_filter_count: dict[str, int] = {}

        used_logical_ids: set[str] = set()
        for sub in kinesis_subs:
            param_suffix = suffix_by_id[id(sub)]
            for lg in sub.source_log_groups:
                # Replace the EKS placeholder with the static centralized name
                target_lg = EKS_CENTRALIZED_LOG_GROUP_NAME if lg == eks_source_pattern else lg
                logical_id = unique_id(f"SubFilter{param_suffix}{_safe_id(target_lg)}", used_logical_ids)

                current_count = log_group_filter_count.get(target_lg, 0)
                exceeded = current_count >= CW_SUBSCRIPTION_FILTER_LIMIT

                # Build the resource body once, then emit active or commented
                body = [
                    f"{logical_id}:",
                    f"  # Subscriber: {one_line(sub.subscriber_name)}",
                ]
                if sub.subscriber_description:
                    body.append(f"  # Description: {one_line(sub.subscriber_description)}")
                body.extend([
                    f"  Type: AWS::Logs::SubscriptionFilter",
                    f"  Properties:",
                    f"    LogGroupName: {yaml_safe(target_lg)}",
                    f"    FilterName: {yaml_safe('sl2cw-' + param_suffix.lower())}",
                    f"    FilterPattern: ''",
                    f"    DestinationArn: !Ref DestinationArn{param_suffix}",
                    f"    RoleArn: !Ref RoleArn{param_suffix}",
                ])

                if exceeded:
                    lines.append(f"  # --- LIMIT EXCEEDED: {target_lg} already has {current_count} subscription filter(s) ---")
                    lines.append(f"  # CloudWatch Logs supports a maximum of 2 subscription filters per log group.")
                    lines.append(f"  # This is a hard limit and cannot be increased.")
                    lines.append(f"  # To deliver to this subscriber, consolidate behind a shared Kinesis stream")
                    lines.append(f"  # with fan-out, or use an account-level subscription filter.")
                    lines.append(f"  #")
                    lines.extend(f"  # {line}" for line in body)
                else:
                    lines.extend(f"  {line}" for line in body)

                lines.append("")
                log_group_filter_count[target_lg] = current_count + 1

        content = "\n".join(lines) + "\n"
        return IaCFile(filename="05-subscription-filters.yaml", content=content, deployment_order=5)
