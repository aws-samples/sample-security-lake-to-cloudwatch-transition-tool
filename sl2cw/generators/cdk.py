"""CDK TypeScript generator using ObservabilityAdmin constructs."""

from __future__ import annotations

from typing import Optional

from sl2cw.generators.base import IaCGenerator
from sl2cw.generators.sanitize import ts_safe, safe_resource_name
from sl2cw.planning.models import IaCFile, GenerationPlan, TelemetryRegionScope
from sl2cw.generators.serialize import to_ts
from sl2cw.generators.telemetry_rules import build_telemetry_rules


def _safe_id(name: str) -> str:
    return "".join(c if c.isalnum() else "" for c in name)


class CDKGenerator(IaCGenerator):

    def generate_telemetry_enablement(self, plan: GenerationPlan) -> IaCFile:
        lines = [
            "import * as cdk from 'aws-cdk-lib';",
            "import * as observabilityadmin from 'aws-cdk-lib/aws-observabilityadmin';",
            "import { Construct } from 'constructs';",
            "",
            "export class TelemetryEnablementStack extends cdk.Stack {",
            "  constructor(scope: Construct, id: string, props?: cdk.StackProps) {",
            "    super(scope, id, props);",
            "",
        ]

        for rule in build_telemetry_rules(plan):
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

            var_name = f"telemetry{_safe_id(rule['primary_source'])}"
            if len(rule["sources"]) > 1:
                lines.append(f"    // Merged from Security Lake sources: {', '.join(rule['sources'])}")
            lines.append(f"    new observabilityadmin.CfnOrganizationTelemetryRule(this, '{ts_safe(var_name)}', {{")
            lines.append(f"      ruleName: '{ts_safe(rule['rule_name'])}',")
            lines.append(f"      rule: {to_ts(body, 3)},")
            lines.append(f"    }});")
            lines.append("")

        lines.append("  }")
        lines.append("}")
        lines.append("")

        content = "\n".join(lines)
        return IaCFile(filename="01-telemetry-enablement.ts", content=content, deployment_order=1)

    def generate_centralization_rules(self, plan: GenerationPlan) -> IaCFile:
        all_regions = sorted({sm.region for sm in plan.source_mappings})
        dest_account = plan.options.destination_account_id
        dest_region = plan.options.destination_region
        scope = plan.options.scope or "*"
        has_eks = any(sm.source_name == "EKS_AUDIT" for sm in plan.source_mappings)

        lines = [
            "import * as cdk from 'aws-cdk-lib';",
            "import * as observabilityadmin from 'aws-cdk-lib/aws-observabilityadmin';",
            "import { Construct } from 'constructs';",
            "",
        ]

        if dest_account and dest_region:
            lines.extend([
                "export class CentralizationRulesStack extends cdk.Stack {",
                "  constructor(scope: Construct, id: string, props?: cdk.StackProps) {",
                "    super(scope, id, props);",
                "",
            ])
        else:
            fields = []
            if not dest_account:
                fields.append("  destinationAccountId: string;")
            if not dest_region:
                fields.append("  destinationRegion: string;")
            lines.extend(["interface CentralizationProps extends cdk.StackProps {", *fields, "}", ""])
            lines.extend([
                "export class CentralizationRulesStack extends cdk.Stack {",
                "  constructor(scope: Construct, id: string, props: CentralizationProps) {",
                "    super(scope, id, props);",
                "",
            ])

        acct = f"'{ts_safe(dest_account)}'" if dest_account else "props.destinationAccountId"
        reg = f"'{ts_safe(dest_region)}'" if dest_region else "props.destinationRegion"
        regions_ts = to_ts(all_regions)

        def rule(var: str, name: str, criteria: str, dest_extra: list[str]) -> list[str]:
            out = [
                f"    new observabilityadmin.CfnOrganizationCentralizationRule(this, '{var}', {{",
                f"      ruleName: '{name}',",
                "      rule: {",
                "        source: {",
                f"          scope: '{ts_safe(scope)}',",
                f"          regions: {regions_ts},",
                "          sourceLogsConfiguration: {",
                "            encryptedLogGroupStrategy: 'SKIP',",
                f"            logGroupSelectionCriteria: \"{criteria}\",",
                "          },",
                "        },",
                "        destination: {",
                f"          account: {acct},",
                f"          region: {reg},",
                *dest_extra,
                "        },",
                "      },",
                "    });",
                "",
            ]
            return out

        if all_regions:
            lines.extend(rule(
                "centralizeAll", "sl2cw-centralize-all",
                "LogGroupName LIKE '%' AND LogGroupName NOT LIKE '/aws/eks/%'" if has_eks else "LogGroupName LIKE '%'",
                [],
            ))
            if has_eks:
                lines.extend(rule(
                    "centralizeEks", "sl2cw-centralize-eks",
                    "LogGroupName LIKE '/aws/eks/%'",
                    [
                        "          destinationLogsConfiguration: {",
                        "            logGroupNameConfiguration: { logGroupNamePattern: 'centralized/eks-audit' },",
                        "          },",
                    ],
                ))
        else:
            lines.append("    // No centralization rule generated: no source regions found.")
            lines.append("")

        lines.append("  }")
        lines.append("}")
        lines.append("")

        content = "\n".join(lines)
        return IaCFile(filename="02-centralization-rules.ts", content=content, deployment_order=2)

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
            "import * as cdk from 'aws-cdk-lib';",
            "import * as observabilityadmin from 'aws-cdk-lib/aws-observabilityadmin';",
            "import { Construct } from 'constructs';",
            "",
            "interface OCSFProps extends cdk.StackProps {",
            "  pipelineRoleArn: string;",
            "}",
            "",
            "export class OCSFPipelinesStack extends cdk.Stack {",
            "  constructor(scope: Construct, id: string, props: OCSFProps) {",
            "    super(scope, id, props);",
            "",
        ]

        seen: set[str] = set()
        for sm, version_num in ocsf_sources:
            if sm.source_name in seen:
                continue
            seen.add(sm.source_name)
            var_name = f"ocsf{_safe_id(sm.source_name)}"
            pipeline_name = f"sl2cw-ocsf-{sm.source_name.lower().replace('_', '-')}"
            source_key = sm.source_name.lower().replace("_", "-")

            # Build the pipeline YAML as a multi-line template literal (backtick string)
            # Real newlines are preserved in TypeScript template literals
            body_lines = [
                "pipeline:",
                "  source:",
                "    cloudwatch_logs:",
                "      log_event_metadata:",
                f'        data_source_name: "{source_key}"',
                '        data_source_type: "default"',
                "      aws:",
                "        sts_role_arn: ${props.pipelineRoleArn}",
                "  processor:",
                "    - ocsf:",
                f'        version: "{version_num}"',
                f'        mapping_version: "{version_num}.0"',
                "        schema:",
                f"          {source_key}:",
                "  sink:",
                "    - cloudwatch_logs:",
                '        log_group: "@original"',
            ]

            lines.append(f"    new observabilityadmin.CfnTelemetryPipelines(this, '{var_name}', {{")
            lines.append(f"      name: '{pipeline_name}',")
            lines.append(f"      configuration: {{")
            lines.append(f"        body: `")
            for bl in body_lines:
                lines.append(bl)
            lines.append(f"`,")
            lines.append(f"      }},")
            lines.append(f"    }});")
            lines.append("")

        lines.append("  }")
        lines.append("}")
        lines.append("")

        content = "\n".join(lines)
        return IaCFile(filename="03-ocsf-transformers.ts", content=content, deployment_order=3)

    def generate_s3_tables_query_access(self, plan: GenerationPlan) -> Optional[IaCFile]:
        # Lake Formation query access for S3 Tables (the S3 Tables integration, the
        # Lake Formation registration with federation, and per-subscriber grants) is
        # only generated for CloudFormation. Returning None avoids an empty stack.
        return None

    def generate_subscription_filters(self, plan: GenerationPlan) -> Optional[IaCFile]:
        kinesis_subs = [sm for sm in plan.subscriber_mappings if sm.delivery_mechanism in ("KINESIS_STREAMS", "KINESIS_FIREHOSE")]
        if not kinesis_subs:
            return None

        # Build per-subscriber props interface
        props_fields = []
        for sub in kinesis_subs:
            suffix = _safe_id(sub.subscriber_name)
            props_fields.append(f"  /** ARN of the delivery stream for subscriber '{sub.subscriber_name}' */")
            props_fields.append(f"  destinationArn{suffix}: string;")
            props_fields.append(f"  /** IAM role ARN for subscriber '{sub.subscriber_name}' */")
            props_fields.append(f"  roleArn{suffix}: string;")

        lines = [
            "import * as cdk from 'aws-cdk-lib';",
            "import * as logs from 'aws-cdk-lib/aws-logs';",
            "import { Construct } from 'constructs';",
            "",
            "interface SubscriptionProps extends cdk.StackProps {",
        ]
        lines.extend(props_fields)
        lines.extend([
            "}",
            "",
            "export class SubscriptionFiltersStack extends cdk.Stack {",
            "  constructor(scope: Construct, id: string, props: SubscriptionProps) {",
            "    super(scope, id, props);",
            "",
        ])

        for sub in kinesis_subs:
            suffix = _safe_id(sub.subscriber_name)
            for lg in sub.source_log_groups:
                var_name = f"sub{_safe_id(sub.subscriber_name)}{_safe_id(lg)}"
                lines.append(f"    // Subscriber: {sub.subscriber_name} (principal: {sub.principal})")
                lines.append(f"    new logs.CfnSubscriptionFilter(this, '{var_name}', {{")
                lines.append(f"      logGroupName: '{lg}',")
                lines.append(f"      filterName: 'sl2cw-{_safe_id(sub.subscriber_name).lower()}',")
                lines.append(f"      filterPattern: '',")
                lines.append(f"      destinationArn: props.destinationArn{suffix},")
                lines.append(f"      roleArn: props.roleArn{suffix},")
                lines.append(f"    }});")
                lines.append("")

        lines.append("  }")
        lines.append("}")
        lines.append("")

        content = "\n".join(lines)
        return IaCFile(filename="05-subscription-filters.ts", content=content, deployment_order=5)
