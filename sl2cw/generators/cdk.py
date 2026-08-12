"""CDK TypeScript generator using ObservabilityAdmin constructs."""

from __future__ import annotations

from typing import Optional

from sl2cw.generators.base import IaCGenerator
from sl2cw.generators.sanitize import ts_safe, safe_resource_name
from sl2cw.planning.models import IaCFile, GenerationPlan, TelemetryRegionScope
from sl2cw.data_sources import SOURCE_TO_TELEMETRY as _SOURCE_TO_TELEMETRY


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
            var_name = f"telemetry{_safe_id(primary_source)}"
            rule_name = f"sl2cw-telemetry-{primary_source.lower().replace('_', '-')}"
            tst = mapping["TelemetrySourceTypes"]
            tst_str = ", ".join(f"'{t}'" for t in tst) if tst else ""

            # Build region scope properties
            if plan.options.telemetry_region_scope == TelemetryRegionScope.ALL_REGIONS:
                region_props = "        allRegions: true,"
            else:
                selected = plan.options.telemetry_selected_regions
                if not selected:
                    selected = sorted({s.region for s in plan.source_mappings if s.source_name in sources_in_rule})
                regions_arr = ", ".join(f"'{r}'" for r in sorted(selected))
                region_props = f"        allRegions: false,\n        regions: [{regions_arr}],"

            if len(sources_in_rule) > 1:
                lines.append(f"    // Merged from Security Lake sources: {', '.join(sources_in_rule)}")
            lines.append(f"    new observabilityadmin.CfnOrganizationTelemetryRule(this, '{ts_safe(var_name)}', {{")
            lines.append(f"      ruleName: '{ts_safe(rule_name)}',")
            lines.append(f"      rule: {{")
            lines.append(f"        resourceType: '{ts_safe(mapping['ResourceType'])}',")
            lines.append(f"        telemetryType: '{ts_safe(mapping['TelemetryType'])}',")
            if tst_str:
                lines.append(f"        telemetrySourceTypes: [{tst_str}],")
            lines.append(region_props)
            lines.append(f"      }},")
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
            lines.extend([
                "interface CentralizationProps extends cdk.StackProps {",
                f"  {'destinationAccountId: string;' if not dest_account else ''}",
                f"  {'destinationRegion: string;' if not dest_region else ''}",
                "}",
                "",
                "export class CentralizationRulesStack extends cdk.Stack {",
                "  constructor(scope: Construct, id: string, props: CentralizationProps) {",
                "    super(scope, id, props);",
                "",
            ])

        regions_str = ", ".join(f"'{r}'" for r in all_regions)
        acct = f"'{dest_account}'" if dest_account else "props.destinationAccountId"
        reg = f"'{dest_region}'" if dest_region else "props.destinationRegion"

        lines.append(f"    new observabilityadmin.CfnOrganizationCentralizationRule(this, 'centralizeAll', {{")
        lines.append(f"      ruleName: 'sl2cw-centralize-all',")
        lines.append(f"      rule: {{")
        lines.append(f"        source: {{ regions: [{regions_str}] }},")
        lines.append(f"        destination: {{")
        lines.append(f"          account: {acct},")
        lines.append(f"          region: {reg},")
        lines.append(f"        }},")
        lines.append(f"      }},")
        lines.append(f"    }});")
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
        lf_subs = [sm for sm in plan.subscriber_mappings if sm.delivery_mechanism == "S3_TABLES"]
        if not lf_subs:
            return None

        lines = [
            "import * as cdk from 'aws-cdk-lib';",
            "import { Construct } from 'constructs';",
            "",
            "export class S3TablesQueryAccessStack extends cdk.Stack {",
            "  constructor(scope: Construct, id: string, props?: cdk.StackProps) {",
            "    super(scope, id, props);",
            "",
        ]

        for sub in lf_subs:
            lines.append(f"    // Subscriber: {sub.subscriber_name} (principal: {sub.principal})")
            lines.append(f"    // TODO: Create S3 Table Bucket and Lake Formation permissions")
            lines.append("")

        lines.append("  }")
        lines.append("}")
        lines.append("")

        content = "\n".join(lines)
        return IaCFile(filename="04-s3-tables-and-query-access.ts", content=content, deployment_order=4)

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
