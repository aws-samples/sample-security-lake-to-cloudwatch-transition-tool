"""CDK TypeScript generator using ObservabilityAdmin constructs."""

from __future__ import annotations

from typing import Optional

from sl2cw.generators.base import IaCGenerator
from sl2cw.generators.sanitize import one_line, ts_safe, safe_resource_name, unique_id
from sl2cw.planning.models import IaCFile, GenerationPlan, TelemetryRegionScope
from sl2cw.data_sources import SOURCE_TO_CW_DATA_SOURCE as _SOURCE_TO_CW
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
            "import * as iam from 'aws-cdk-lib/aws-iam';",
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
            if any(sm.delivery_mechanism == "S3_TABLES" for sm in plan.subscriber_mappings):
                log_sources: list[dict] = []
                seen: set[tuple[str, str]] = set()
                for sm in plan.source_mappings:
                    cw = _SOURCE_TO_CW.get(sm.source_name)
                    if not cw or not cw.get("name") or not cw.get("type"):
                        continue
                    key = (cw["name"], cw["type"])
                    if key not in seen:
                        seen.add(key)
                        log_sources.append({"Name": cw["name"], "Type": cw["type"]})
                lines.extend([
                    "    // S3 Tables integration for Lake Formation subscribers.",
                    "    const s3TableRole = new iam.Role(this, 'S3TableIntegrationRole', {",
                    f"      assumedBy: new iam.ServicePrincipal('logs.amazonaws.com', {{ conditions: {{ StringEquals: {{ 'aws:SourceAccount': {acct} }} }} }}),",
                    "      inlinePolicies: {",
                    "        S3TableWrite: new iam.PolicyDocument({",
                    "          statements: [new iam.PolicyStatement({",
                    "            actions: ['logs:integrateWithS3Table'],",
                    f"            resources: [`arn:aws:logs:${{cdk.Aws.REGION}}:${{{acct}}}:log-group:*`],",
                    f"            conditions: {{ StringEquals: {{ 'aws:ResourceAccount': {acct} }} }},",
                    "          })],",
                    "        }),",
                    "      },",
                    "    });",
                    "",
                    "    new observabilityadmin.CfnS3TableIntegration(this, 'S3TableIntegration', {",
                    "      encryption: { sseAlgorithm: 'AES256' },",
                    "      roleArn: s3TableRole.roleArn,",
                    f"      logSources: {to_ts(log_sources, 3)},",
                    "    });",
                    "",
                ])
        else:
            lines.append("    // No centralization rule generated: no source regions found.")
            lines.append("")

        lines.append("  }")
        lines.append("}")
        lines.append("")

        content = "\n".join(lines)
        return IaCFile(filename="02-centralization-rules.ts", content=content, deployment_order=2)

    # OCSF pipelines and Lake Formation query access are included from the CloudFormation
    # templates shipped next to the .ts files (CfnInclude), so they match the CloudFormation
    # output exactly.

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
        lines = [
            "import * as cdk from 'aws-cdk-lib';",
            "import * as cfninc from 'aws-cdk-lib/cloudformation-include';",
            "import * as path from 'path';",
            "import { Construct } from 'constructs';",
            "",
            "// OCSF telemetry pipelines, included from the CloudFormation template shipped next to",
            "// this file. Deploy after 02-centralization-rules.",
            "export class OCSFPipelinesStack extends cdk.Stack {",
            "  constructor(scope: Construct, id: string, props?: cdk.StackProps) {",
            "    super(scope, id, props);",
            "",
            "    new cfninc.CfnInclude(this, 'OcsfPipelines', {",
            "      templateFile: path.join(__dirname, '03-ocsf-transformers.cfn.yaml'),",
            "    });",
            "  }",
            "}",
            "",
        ]
        return IaCFile(filename="03-ocsf-transformers.ts", content="\n".join(lines), deployment_order=3)

    def generate_s3_tables_query_access(self, plan: GenerationPlan) -> Optional[IaCFile]:
        from sl2cw.generators.cloudformation import CloudFormationGenerator

        if CloudFormationGenerator().generate_s3_tables_query_access(plan) is None:
            return None
        dest_account = plan.options.destination_account_id
        acct = f"'{ts_safe(dest_account)}'" if dest_account else "props.destinationAccountId"
        lines = [
            "import * as cdk from 'aws-cdk-lib';",
            "import * as cfninc from 'aws-cdk-lib/cloudformation-include';",
            "import * as path from 'path';",
            "import { Construct } from 'constructs';",
            "",
        ]
        if dest_account:
            lines.extend([
                "// Lake Formation query access for S3 Tables, included from the CloudFormation template",
                "// shipped next to this file. Deploy only after log data has flowed through the S3 Tables",
                "// integration in 02-centralization-rules: the 'logs' database it grants on does not exist",
                "// until then. Lake Formation permission version 4 or higher is required.",
                "export class S3TablesQueryAccessStack extends cdk.Stack {",
                "  constructor(scope: Construct, id: string, props?: cdk.StackProps) {",
                "    super(scope, id, props);",
            ])
        else:
            lines.extend([
                "interface S3TablesQueryAccessProps extends cdk.StackProps {",
                "  destinationAccountId: string;",
                "}",
                "",
                "// Lake Formation query access for S3 Tables, included from the CloudFormation template",
                "// shipped next to this file. Deploy only after log data has flowed through the S3 Tables",
                "// integration in 02-centralization-rules: the 'logs' database it grants on does not exist",
                "// until then. Lake Formation permission version 4 or higher is required.",
                "export class S3TablesQueryAccessStack extends cdk.Stack {",
                "  constructor(scope: Construct, id: string, props: S3TablesQueryAccessProps) {",
                "    super(scope, id, props);",
            ])
        lines.extend([
            "",
            "    new cfninc.CfnInclude(this, 'S3TablesQueryAccess', {",
            "      templateFile: path.join(__dirname, '04-s3-tables-and-query-access.cfn.yaml'),",
            f"      parameters: {{ DestinationAccountId: {acct} }},",
            "    });",
            "  }",
            "}",
            "",
        ])
        return IaCFile(filename="04-s3-tables-and-query-access.ts", content="\n".join(lines), deployment_order=4)

    def generate_subscription_filters(self, plan: GenerationPlan) -> Optional[IaCFile]:
        kinesis_subs = [sm for sm in plan.subscriber_mappings if sm.delivery_mechanism in ("KINESIS_STREAMS", "KINESIS_FIREHOSE")]
        if not kinesis_subs:
            return None

        # Identifiers drop characters TypeScript and CDK do not allow, so two subscriber
        # names can map to the same identifier; make each one unique.
        used_suffixes: set[str] = set()
        suffixes = [unique_id(_safe_id(sub.subscriber_name), used_suffixes) for sub in kinesis_subs]

        props_fields = []
        for sub, suffix in zip(kinesis_subs, suffixes):
            name = one_line(sub.subscriber_name)
            props_fields.append(f"  /** ARN of the delivery stream for subscriber '{name}' */")
            props_fields.append(f"  destinationArn{suffix}: string;")
            props_fields.append(f"  /** IAM role ARN for subscriber '{name}' */")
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

        used_ids: set[str] = set()
        for sub, suffix in zip(kinesis_subs, suffixes):
            for lg in sub.source_log_groups:
                var_name = unique_id(f"sub{suffix}{_safe_id(lg)}", used_ids)
                lines.append(f"    // Subscriber: {one_line(sub.subscriber_name)} (principal: {one_line(sub.principal)})")
                lines.append(f"    new logs.CfnSubscriptionFilter(this, '{var_name}', {{")
                lines.append(f"      logGroupName: '{ts_safe(lg)}',")
                lines.append(f"      filterName: 'sl2cw-{suffix.lower()}',")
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
