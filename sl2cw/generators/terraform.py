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
from sl2cw.generators.sanitize import hcl_safe, one_line, safe_resource_name, unique_id
from sl2cw.planning.models import IaCFile, GenerationPlan, TelemetryRegionScope
from sl2cw.data_sources import SOURCE_TO_CW_DATA_SOURCE as _SOURCE_TO_CW
from sl2cw.generators.serialize import to_hcl
from sl2cw.generators.telemetry_rules import build_telemetry_rules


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

        for rule in build_telemetry_rules(plan):
            res_name = f"telemetry_{_safe_id(rule['primary_source'])}"
            body: dict = {
                "ResourceType": rule["ResourceType"],
                "TelemetryType": rule["TelemetryType"],
            }
            if rule["TelemetrySourceTypes"]:
                body["TelemetrySourceTypes"] = rule["TelemetrySourceTypes"]
            if rule["Destination"]:
                body["DestinationConfiguration"] = rule["Destination"]
            if rule["AllRegions"]:
                body["AllRegions"] = True
            elif rule["Regions"]:
                body["AllRegions"] = False
                body["Regions"] = rule["Regions"]
            if rule["Scope"]:
                body["Scope"] = rule["Scope"]

            if len(rule["sources"]) > 1:
                lines.append(f'# Merged from Security Lake sources: {", ".join(rule["sources"])}')
            lines.append(f'resource "awscc_observabilityadmin_organization_telemetry_rule" "{res_name}" {{')
            lines.append(f'  rule_name = "{hcl_safe(rule["rule_name"])}"')
            lines.append(f'  rule = {to_hcl(body, 1)}')
            lines.append('}')
            lines.append('')

        content = "\n".join(lines) + "\n"
        return IaCFile(filename="01-telemetry-enablement.tf", content=content, deployment_order=1)

    def generate_centralization_rules(self, plan: GenerationPlan) -> IaCFile:
        all_regions = sorted({sm.region for sm in plan.source_mappings})
        dest_account = plan.options.destination_account_id
        dest_region = plan.options.destination_region
        scope = plan.options.scope or "*"
        has_eks = any(sm.source_name == "EKS_AUDIT" for sm in plan.source_mappings)
        has_lf_subs = any(sm.delivery_mechanism == "S3_TABLES" for sm in plan.subscriber_mappings)

        lines = [
            '# Organization Centralization Rules',
            '#',
            '# Uses awscc provider (AWS Cloud Control).',
            '# The destination_account_id variable declared here is also used by',
            '# 04-s3-tables-and-query-access.tf (Terraform loads all files in one module).',
            '',
        ]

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

        acct = f'"{hcl_safe(dest_account)}"' if dest_account else "var.destination_account_id"
        acct_in_str = hcl_safe(dest_account) if dest_account else "${var.destination_account_id}"
        reg = f'"{hcl_safe(dest_region)}"' if dest_region else "var.destination_region"

        def rule_block(name: str, criteria: str, extra_dest: str = "") -> list[str]:
            regions_hcl = to_hcl(all_regions)
            out = [
                f'resource "awscc_observabilityadmin_organization_centralization_rule" "{name}" {{',
                f'  rule_name = "sl2cw-centralize-{"eks" if name.endswith("eks") else "all"}"',
                '  rule = {',
                '    source = {',
                f'      scope   = "{hcl_safe(scope)}"',
                f'      regions = {regions_hcl}',
                '      source_logs_configuration = {',
                '        encrypted_log_group_strategy = "SKIP"',
                f'        log_group_selection_criteria = "{hcl_safe(criteria)}"',
                '      }',
                '    }',
                '    destination = {',
                f'      account = {acct}',
                f'      region  = {reg}',
            ]
            if extra_dest:
                out.append(extra_dest)
            out.extend(['    }', '  }', '}', ''])
            return out

        if all_regions:
            lines.extend(rule_block(
                "centralize_all",
                "LogGroupName LIKE '%' AND LogGroupName NOT LIKE '/aws/eks/%'" if has_eks else "LogGroupName LIKE '%'",
            ))
            if has_eks:
                lines.extend(rule_block(
                    "centralize_eks",
                    "LogGroupName LIKE '/aws/eks/%'",
                    '      destination_logs_configuration = {\n'
                    '        log_group_name_configuration = {\n'
                    '          log_group_name_pattern = "centralized/eks-audit"\n'
                    '        }\n'
                    '      }',
                ))
            if has_lf_subs:
                log_sources: list[tuple[str, str]] = []
                seen: set[tuple[str, str]] = set()
                for sm in plan.source_mappings:
                    cw = _SOURCE_TO_CW.get(sm.source_name)
                    if not cw or not cw.get("name") or not cw.get("type"):
                        continue
                    k = (cw["name"], cw["type"])
                    if k not in seen:
                        seen.add(k)
                        log_sources.append(k)
                lines.extend([
                    '# S3 Tables integration for Lake Formation subscribers.',
                    'resource "aws_iam_role" "s3_table_integration" {',
                    '  name = "sl2cw-s3-table-integration"',
                    '  assume_role_policy = jsonencode({',
                    '    Version = "2012-10-17"',
                    '    Statement = [{',
                    '      Effect    = "Allow"',
                    '      Principal = { Service = "logs.amazonaws.com" }',
                    '      Action    = "sts:AssumeRole"',
                    f'      Condition = {{ StringEquals = {{ "aws:SourceAccount" = {acct} }} }}',
                    '    }]',
                    '  })',
                    '}',
                    '',
                    'resource "aws_iam_role_policy" "s3_table_integration" {',
                    '  name = "S3TableWrite"',
                    '  role = aws_iam_role.s3_table_integration.id',
                    '  policy = jsonencode({',
                    '    Version = "2012-10-17"',
                    '    Statement = [{',
                    '      Effect    = "Allow"',
                    '      Action    = "logs:integrateWithS3Table"',
                    f'      Resource  = "arn:aws:logs:*:{acct_in_str}:log-group:*"',
                    f'      Condition = {{ StringEquals = {{ "aws:ResourceAccount" = {acct} }} }}',
                    '    }]',
                    '  })',
                    '}',
                    '',
                    'resource "awscc_observabilityadmin_s3_table_integration" "this" {',
                    '  encryption = { sse_algorithm = "AES256" }',
                    '  role_arn   = aws_iam_role.s3_table_integration.arn',
                    '  depends_on = [aws_iam_role_policy.s3_table_integration]',
                ])
                if log_sources:
                    items = ", ".join(f'{{ name = "{hcl_safe(n)}", type = "{hcl_safe(t)}" }}' for n, t in log_sources)
                    lines.append(f'  log_sources = [{items}]')
                lines.extend(['}', ''])
        else:
            lines.append('# No centralization rule generated: no source regions found.')
            lines.append('')

        content = "\n".join(lines) + "\n"
        return IaCFile(filename="02-centralization-rules.tf", content=content, deployment_order=2)

    # OCSF pipelines and Lake Formation query access have no Terraform provider
    # resource (the awscc provider has no telemetry pipelines resource, and the
    # Lake Formation registration for the system-managed S3 Tables catalog is only
    # modeled in CloudFormation). They are deployed with aws_cloudformation_stack
    # from the CloudFormation templates, which are shipped next to the .tf files.

    def generate_all(self, plan: GenerationPlan) -> list[IaCFile]:
        files = super().generate_all(plan)
        files.extend(self._companion_templates(plan))
        return files

    def _companion_templates(self, plan: GenerationPlan) -> list[IaCFile]:
        from sl2cw.generators.cloudformation import CloudFormationGenerator

        cfn = CloudFormationGenerator()
        out: list[IaCFile] = []
        ocsf = cfn.generate_ocsf_transformers(plan)
        if ocsf:
            out.append(IaCFile(filename="03-ocsf-transformers.cfn.yaml", content=ocsf.content, deployment_order=3))
        lf = cfn.generate_s3_tables_query_access(plan)
        if lf:
            out.append(IaCFile(filename="04-s3-tables-and-query-access.cfn.yaml", content=lf.content, deployment_order=4))
        return out

    def generate_ocsf_transformers(self, plan: GenerationPlan) -> Optional[IaCFile]:
        from sl2cw.generators.cloudformation import CloudFormationGenerator

        if CloudFormationGenerator().generate_ocsf_transformers(plan) is None:
            return None
        deps = ""
        if sorted({sm.region for sm in plan.source_mappings}):
            deps = '  depends_on    = [awscc_observabilityadmin_organization_centralization_rule.centralize_all]\n'
        content = (
            '# OCSF telemetry pipelines, deployed from the CloudFormation template shipped next to\n'
            '# this file (the awscc provider has no telemetry pipelines resource).\n'
            'resource "aws_cloudformation_stack" "ocsf_pipelines" {\n'
            '  name          = "sl2cw-ocsf-pipelines"\n'
            '  capabilities  = ["CAPABILITY_IAM"]\n'
            '  template_body = file("${path.module}/03-ocsf-transformers.cfn.yaml")\n'
            f'{deps}'
            '}\n'
        )
        return IaCFile(filename="03-ocsf-transformers.tf", content=content, deployment_order=3)

    def generate_s3_tables_query_access(self, plan: GenerationPlan) -> Optional[IaCFile]:
        from sl2cw.generators.cloudformation import CloudFormationGenerator

        if CloudFormationGenerator().generate_s3_tables_query_access(plan) is None:
            return None
        dest_account = plan.options.destination_account_id
        acct = f'"{hcl_safe(dest_account)}"' if dest_account else "var.destination_account_id"
        # The S3 Tables integration resource lives in 02 and is only generated when there are
        # source regions, so only depend on it in that case.
        integration_dep = (
            '  depends_on = [awscc_observabilityadmin_s3_table_integration.this]\n'
            if sorted({sm.region for sm in plan.source_mappings}) else ''
        )
        content = (
            '# Lake Formation query access for S3 Tables, deployed from the CloudFormation template\n'
            '# shipped next to this file. Deploy it only after log data has flowed through the\n'
            '# S3 Tables integration in 02-centralization-rules.tf: the "logs" database it grants on\n'
            '# does not exist until then, and the first apply will fail with "Database not found".\n'
            '# Lake Formation permission version 4 or higher is required.\n'
            'resource "aws_cloudformation_stack" "s3_tables_query_access" {\n'
            '  name          = "sl2cw-s3-tables-query-access"\n'
            '  capabilities  = ["CAPABILITY_NAMED_IAM"]\n'
            '  template_body = file("${path.module}/04-s3-tables-and-query-access.cfn.yaml")\n'
            '  parameters = {\n'
            f'    DestinationAccountId = {acct}\n'
            '  }\n'
            f'{integration_dep}'
            '}\n'
        )
        return IaCFile(filename="04-s3-tables-and-query-access.tf", content=content, deployment_order=4)

    def generate_subscription_filters(self, plan: GenerationPlan) -> Optional[IaCFile]:
        kinesis_subs = [sm for sm in plan.subscriber_mappings if sm.delivery_mechanism in ("KINESIS_STREAMS", "KINESIS_FIREHOSE")]
        if not kinesis_subs:
            return None

        lines = [
            '# Subscription Filters for Kinesis delivery',
            '',
        ]

        # Identifiers drop characters Terraform does not allow, so two subscriber names can
        # map to the same identifier; make each one unique.
        used_suffixes: set[str] = set()
        suffixes = [unique_id(_safe_id(sub.subscriber_name).lower(), used_suffixes) for sub in kinesis_subs]

        for sub, suffix in zip(kinesis_subs, suffixes):
            mechanism_label = (
                "Kinesis Data Stream" if sub.delivery_mechanism == "KINESIS_STREAMS"
                else "Kinesis Firehose delivery stream"
            )
            name = hcl_safe(one_line(sub.subscriber_name)).replace("'", "")
            lines.append(f'variable "destination_arn_{suffix}" {{')
            lines.append(f'  type        = string')
            lines.append(f'  description = "ARN of the {mechanism_label} for subscriber \'{name}\'."')
            lines.append(f'}}')
            lines.append(f'')
            lines.append(f'variable "role_arn_{suffix}" {{')
            lines.append(f'  type        = string')
            lines.append(f'  description = "IAM role ARN for CloudWatch Logs to put records for subscriber \'{name}\'."')
            lines.append(f'}}')
            lines.append(f'')

        used_resources: set[str] = set()
        for sub, suffix in zip(kinesis_subs, suffixes):
            for lg in sub.source_log_groups:
                res_name = unique_id(f"sub_{_safe_id(sub.subscriber_name)}_{_safe_id(lg)}", used_resources)
                lines.append(f'# Subscriber: {one_line(sub.subscriber_name)} (principal: {one_line(sub.principal)})')
                lines.append(f'resource "aws_cloudwatch_log_subscription_filter" "{res_name}" {{')
                lines.append(f'  log_group_name  = "{hcl_safe(lg)}"')
                lines.append(f'  name            = "sl2cw-{suffix}"')
                lines.append(f'  filter_pattern  = ""')
                lines.append(f'  destination_arn = var.destination_arn_{suffix}')
                lines.append(f'  role_arn        = var.role_arn_{suffix}')
                lines.append(f'}}')
                lines.append('')

        content = "\n".join(lines) + "\n"
        return IaCFile(filename="05-subscription-filters.tf", content=content, deployment_order=5)
