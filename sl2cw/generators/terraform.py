"""Terraform HCL generator using AWS Cloud Control (awscc) provider for ObservabilityAdmin resources.

NOTE: As of May 2026, the hashicorp/aws provider does NOT have native resources for
ObservabilityAdmin (telemetry rules, centralization rules, telemetry pipelines).
See: https://github.com/hashicorp/terraform-provider-aws/issues/47085

This generator uses the awscc provider which wraps CloudFormation resource types
directly, providing full coverage of AWS::ObservabilityAdmin::* resources.
"""

from __future__ import annotations

from typing import Optional

from sl2cw.generators.base import IaCGenerator
from sl2cw.generators.sanitize import hcl_safe, safe_resource_name
from sl2cw.planning.models import IaCFile, GenerationPlan, TelemetryRegionScope
from sl2cw.data_sources import SOURCE_TO_TELEMETRY as _SOURCE_TO_TELEMETRY


def _safe_id(name: str) -> str:
    return "".join(c if c.isalnum() or c == "_" else "_" for c in name).lower()


class TerraformGenerator(IaCGenerator):

    def generate_telemetry_enablement(self, plan: GenerationPlan) -> IaCFile:
        lines = [
            '# Organization Telemetry Rules',
            '# Enables telemetry collection for each Security Lake source type.',
            '#',
            '# IMPORTANT: Uses the awscc provider (AWS Cloud Control) because the hashicorp/aws',
            '# provider does not yet support ObservabilityAdmin resources.',
            '# See: https://github.com/hashicorp/terraform-provider-aws/issues/47085',
            '',
            'terraform {',
            '  required_providers {',
            '    awscc = {',
            '      source  = "hashicorp/awscc"',
            '      version = ">= 1.0"',
            '    }',
            '  }',
            '}',
            '',
        ]

        # Merge sources that share the same ResourceType+TelemetryType into one rule
        rule_map: dict[str, dict] = {}
        rule_sources: dict[str, list[str]] = {}

        for sm in plan.source_mappings:
            mapping = _SOURCE_TO_TELEMETRY.get(sm.source_name)
            if not mapping:
                raise ValueError(
                    f"Source '{sm.source_name}' (account={sm.account_id}, region={sm.region}) "
                    f"has no telemetry mapping in SOURCE_TO_TELEMETRY. This source is either "
                    f"unsupported or its data source definition is incomplete. Cannot generate "
                    f"IaC without a valid mapping."
                )
            key = f"{mapping['ResourceType']}|{mapping['TelemetryType']}"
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

        for key, mapping in rule_map.items():
            sources_in_rule = rule_sources[key]
            primary_source = sources_in_rule[0]
            res_name = f"telemetry_{_safe_id(primary_source)}"
            rule_name = f"sl2cw-telemetry-{primary_source.lower().replace('_', '-')}"
            tst = mapping["TelemetrySourceTypes"]

            if len(sources_in_rule) > 1:
                lines.append(f'# Merged from Security Lake sources: {", ".join(sources_in_rule)}')
            lines.append(f'resource "awscc_observabilityadmin_organization_telemetry_rule" "{res_name}" {{')
            lines.append(f'  rule_name = "{hcl_safe(rule_name)}"')
            lines.append(f'  rule {{')
            lines.append(f'    resource_type = "{hcl_safe(mapping["ResourceType"])}"')
            lines.append(f'    telemetry_type = "{hcl_safe(mapping["TelemetryType"])}"')
            if tst:
                tst_str = ", ".join(f'"{hcl_safe(t)}"' for t in tst)
                lines.append(f'    telemetry_source_types = [{tst_str}]')
            # Region scope
            if plan.options.telemetry_region_scope == TelemetryRegionScope.ALL_REGIONS:
                lines.append(f'    all_regions = true')
            else:
                lines.append(f'    all_regions = false')
                if plan.options.telemetry_selected_regions:
                    regions_str = ", ".join(f'"{hcl_safe(r)}"' for r in sorted(plan.options.telemetry_selected_regions))
                    lines.append(f'    regions = [{regions_str}]')
                else:
                    source_regions = sorted({s.region for s in plan.source_mappings if s.source_name in sources_in_rule})
                    if source_regions:
                        regions_str = ", ".join(f'"{hcl_safe(r)}"' for r in source_regions)
                        lines.append(f'    regions = [{regions_str}]')
            lines.append(f'  }}')
            lines.append(f'}}')
            lines.append('')

        content = "\n".join(lines) + "\n"
        return IaCFile(filename="01-telemetry-enablement.tf", content=content, deployment_order=1)

    def generate_centralization_rules(self, plan: GenerationPlan) -> IaCFile:
        all_regions = sorted({sm.region for sm in plan.source_mappings})
        dest_account = plan.options.destination_account_id
        dest_region = plan.options.destination_region

        lines = [
            '# Single Organization Centralization Rule',
            '#',
            '# Uses awscc provider (AWS Cloud Control).',
            '',
        ]

        if not dest_account or not dest_region:
            if not dest_account:
                lines.extend([
                    'variable "destination_account_id" {',
                    '  type        = string',
                    '  description = "The AWS account ID where centralized logs will be stored."',
                    '}',
                    '',
                ])
            if not dest_region:
                lines.extend([
                    'variable "destination_region" {',
                    '  type        = string',
                    '  description = "The AWS region where centralized logs will be stored."',
                    '  default     = "us-east-1"',
                    '}',
                    '',
                ])

        regions_str = ", ".join(f'"{r}"' for r in all_regions)
        acct = f'"{dest_account}"' if dest_account else "var.destination_account_id"
        reg = f'"{dest_region}"' if dest_region else "var.destination_region"

        lines.append('resource "awscc_observabilityadmin_organization_centralization_rule" "centralize_all" {')
        lines.append('  rule_name = "sl2cw-centralize-all"')
        lines.append('  rule {')
        lines.append('    source {')
        lines.append(f'      regions = [{regions_str}]')
        lines.append('    }')
        lines.append('    destination {')
        lines.append(f'      account = {acct}')
        lines.append(f'      region  = {reg}')
        lines.append('    }')
        lines.append('  }')
        lines.append('}')
        lines.append('')

        content = "\n".join(lines) + "\n"
        return IaCFile(filename="02-centralization-rules.tf", content=content, deployment_order=2)

    def generate_ocsf_transformers(self, plan: GenerationPlan) -> Optional[IaCFile]:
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
            '# OCSF Telemetry Pipelines — one per source with OCSF transformation',
            '#',
            '# Uses awscc provider (AWS Cloud Control).',
            '',
            'variable "pipeline_role_arn" {',
            '  type        = string',
            '  description = "IAM role ARN the pipeline assumes to read from CloudWatch Logs."',
            '}',
            '',
        ]

        seen: set[str] = set()
        for sm, version_num in ocsf_sources:
            if sm.source_name in seen:
                continue
            seen.add(sm.source_name)
            res_name = f"ocsf_{_safe_id(sm.source_name)}"
            pipeline_name = f"sl2cw-ocsf-{sm.source_name.lower().replace('_', '-')}"
            source_key = sm.source_name.lower().replace("_", "-")

            lines.append(f'resource "awscc_observabilityadmin_telemetry_pipelines" "{res_name}" {{')
            lines.append(f'  name = "{pipeline_name}"')
            lines.append(f'  configuration {{')
            lines.append(f'    body = <<-EOT')
            lines.append(f'pipeline:')
            lines.append(f'  source:')
            lines.append(f'    cloudwatch_logs:')
            lines.append(f'      log_event_metadata:')
            lines.append(f'        data_source_name: "{source_key}"')
            lines.append(f'        data_source_type: "default"')
            lines.append(f'      aws:')
            lines.append(f'        sts_role_arn: "${{var.pipeline_role_arn}}"')
            lines.append(f'  processor:')
            lines.append(f'    - ocsf:')
            lines.append(f'        version: "{version_num}"')
            lines.append(f'        mapping_version: "{version_num}.0"')
            lines.append(f'        schema:')
            lines.append(f'          {source_key}:')
            lines.append(f'  sink:')
            lines.append(f'    - cloudwatch_logs:')
            lines.append(f'        log_group: "@original"')
            lines.append(f'EOT')
            lines.append(f'  }}')
            lines.append(f'}}')
            lines.append('')

        content = "\n".join(lines) + "\n"
        return IaCFile(filename="03-ocsf-transformers.tf", content=content, deployment_order=3)

    def generate_s3_tables_query_access(self, plan: GenerationPlan) -> Optional[IaCFile]:
        lf_subs = [sm for sm in plan.subscriber_mappings if sm.delivery_mechanism == "S3_TABLES"]
        if not lf_subs:
            return None

        # Determine the destination account for bucket naming uniqueness
        dest_account = plan.options.destination_account_id

        lines = [
            '# S3 Tables and Lake Formation query access',
            '',
        ]

        if not dest_account:
            lines.extend([
                'variable "destination_account_id" {',
                '  type        = string',
                '  description = "AWS account ID where centralized logs are stored. Used for unique bucket naming."',
                '}',
                '',
            ])

        for sub in lf_subs:
            res_name = f"s3_table_{_safe_id(sub.subscriber_name)}"
            # Include account ID in bucket name for global uniqueness
            if dest_account:
                bucket_name = f"sl2cw-{dest_account}-{_safe_id(sub.subscriber_name).lower()}"
                lines.append(f'# Subscriber: {sub.subscriber_name} (principal: {sub.principal})')
                lines.append(f'resource "aws_s3tables_table_bucket" "{res_name}" {{')
                lines.append(f'  name = "{bucket_name}"')
                lines.append(f'}}')
            else:
                lines.append(f'# Subscriber: {sub.subscriber_name} (principal: {sub.principal})')
                lines.append(f'resource "aws_s3tables_table_bucket" "{res_name}" {{')
                lines.append(f'  name = "sl2cw-${{var.destination_account_id}}-{_safe_id(sub.subscriber_name).lower()}"')
                lines.append(f'}}')
            lines.append('')

        content = "\n".join(lines) + "\n"
        return IaCFile(filename="04-s3-tables-and-query-access.tf", content=content, deployment_order=4)

    def generate_subscription_filters(self, plan: GenerationPlan) -> Optional[IaCFile]:
        kinesis_subs = [sm for sm in plan.subscriber_mappings if sm.delivery_mechanism in ("KINESIS_STREAMS", "KINESIS_FIREHOSE")]
        if not kinesis_subs:
            return None

        lines = [
            '# Subscription Filters for Kinesis delivery',
            '',
        ]

        # Generate a variable pair per subscriber
        for sub in kinesis_subs:
            suffix = _safe_id(sub.subscriber_name).lower()
            mechanism_label = (
                "Kinesis Data Stream" if sub.delivery_mechanism == "KINESIS_STREAMS"
                else "Kinesis Firehose delivery stream"
            )
            lines.append(f'variable "destination_arn_{suffix}" {{')
            lines.append(f'  type        = string')
            lines.append(f'  description = "ARN of the {mechanism_label} for subscriber \'{sub.subscriber_name}\'."')
            lines.append(f'}}')
            lines.append(f'')
            lines.append(f'variable "role_arn_{suffix}" {{')
            lines.append(f'  type        = string')
            lines.append(f'  description = "IAM role ARN for CloudWatch Logs to put records for subscriber \'{sub.subscriber_name}\'."')
            lines.append(f'}}')
            lines.append(f'')

        for sub in kinesis_subs:
            suffix = _safe_id(sub.subscriber_name).lower()
            for lg in sub.source_log_groups:
                res_name = f"sub_{_safe_id(sub.subscriber_name)}_{_safe_id(lg)}"
                lines.append(f'# Subscriber: {sub.subscriber_name} (principal: {sub.principal})')
                lines.append(f'resource "aws_cloudwatch_log_subscription_filter" "{res_name}" {{')
                lines.append(f'  log_group_name  = "{lg}"')
                lines.append(f'  name            = "sl2cw-{_safe_id(sub.subscriber_name)}"')
                lines.append(f'  filter_pattern  = ""')
                lines.append(f'  destination_arn = var.destination_arn_{suffix}')
                lines.append(f'  role_arn        = var.role_arn_{suffix}')
                lines.append(f'}}')
                lines.append('')

        content = "\n".join(lines) + "\n"
        return IaCFile(filename="05-subscription-filters.tf", content=content, deployment_order=5)

