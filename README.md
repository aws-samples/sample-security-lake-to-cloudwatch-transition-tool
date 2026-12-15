# sl2cw: CloudWatch collection setup for Amazon Security Lake users

Amazon Security Lake continues to be available. This sample is for customers who want to bring the same AWS security and log data into Amazon CloudWatch, for example to analyze it alongside operational telemetry in CloudWatch unified data store. It reads your existing Security Lake configuration and generates sample Infrastructure-as-Code (IaC) templates for an equivalent Amazon CloudWatch Logs centralization setup, so you can transition at your own pace. You can run both side by side while you validate, and decide later what to keep. It runs entirely on your local machine using your existing AWS credentials, with no cloud infrastructure required.

Running both at once means you pay ingestion on both services during the overlap. Start with a limited scope (see `--scope`), validate the data and your downstream consumers, then expand.

Discovery, planning and file generation are strictly **read-only** and never create, modify, or delete any resources in your AWS environment. The only commands that change anything are `sl2cw apply --apply` and `sl2cw destroy --apply`, described below.

> **Scope:** sl2cw supports **AWS-native log sources** (VPC Flow Logs, CloudTrail management and data events, Route 53, EKS Audit, WAF, Security Hub, NLB, CloudFront, EC2). Custom log sources added to Security Lake are detected during discovery but are not supported for IaC generation.

The four-phase flow is: **DISCOVER → PLAN → GENERATE → EXPORT**

---

## Quickstart

> **Note:** sl2cw is not yet published to PyPI. Install it directly from this repository.

```bash
# Install from source (Python dependencies only)
pip install -e .

# Or use the Makefile, which also builds the React frontend first
make install
```

Then launch the web UI:

```bash
sl2cw
```

This starts the web UI on `http://localhost:3000` and opens it in your default browser. Follow the three-step wizard to discover your Security Lake configuration, review the generated plan, and download the IaC package.

### Building the frontend

The React frontend must be built before the web UI will load. If you have Node.js installed:

```bash
make build
```

This runs `vite build` inside `sl2cw/web/` and then reinstalls the package so the built assets are included.

---

## Headless CLI Usage

Run sl2cw without a browser for CI/CD pipelines and scripting workflows:

```bash
# CloudFormation output (default)
sl2cw discover --headless --format cloudformation --output ./output

# Terraform output with OCSF v1.5 transformation enabled
sl2cw discover --headless --format terraform --ocsf-version v1.5 --output ./output

# Override the AWS region and use a named profile
sl2cw discover --headless --region us-west-2 --profile prod-account --output ./output

# Redact account IDs and ARNs in the exported JSON files
sl2cw discover --headless --redact --output ./output
```

**Available flags for `sl2cw discover --headless`:**

| Flag | Values | Default | Description |
|---|---|---|---|
| `--profile` | AWS profile name | *(default profile)* | Use a named profile from `~/.aws/credentials` |
| `--headless` | — | false | Skip web server, run pipeline directly |
| `--format` | `cloudformation`, `cdk`, `terraform` | `cloudformation` | IaC output format |
| `--output` | path | `./sl2cw-output` | Directory for the output ZIP and files |
| `--ocsf-version` | `v1.5` | *(disabled)* | Enable OCSF transformation at the specified version |
| `--region` | AWS region | *(from credential chain)* | Override the default AWS region |
| `--redact` | — | false | Redact sensitive fields (account IDs, ARNs) in exported JSON |
| `--max-accounts` | integer | `1000` | Maximum number of organization accounts to list (used for the destination account choices; discovery still covers every account Security Lake reports) |
| `--discovery-timeout` | seconds | `300` | Discovery timeout in seconds. A timeout is reported as incomplete discovery and the command exits with code 2 |
| `--scope` | expression | *(whole organization)* | Limit telemetry and centralization rules, for example `AccountId = '123456789012'` |

**Exit codes:** `0` on success, `1` on AWS API failure, `2` on validation error or incomplete discovery (including a discovery timeout).

---

## Web Server Options

When launched without a subcommand (`sl2cw`), the web UI accepts:

| Flag | Default | Description |
|---|---|---|
| `--profile` | *(default profile)* | AWS named profile |
| `--port` | `3000` | Port to run the web server on (also `SL2CW_PORT` env var) |
| `--no-check-updates` | false | Disable the startup check for new data sources |

---

## Checking for New Data Sources

sl2cw can compare its local mappings against the latest AWS documentation:

```bash
# Check for new sources not yet supported
sl2cw check-updates

# Auto-add skeleton entries to data_sources.py for any new sources found
sl2cw check-updates --auto-add
```

| Flag | Default | Description |
|---|---|---|
| `--timeout` | `15` | HTTP timeout in seconds for fetching AWS docs |
| `--auto-add` | false | Automatically add skeleton entries for new data sources |

**Exit codes:** `0` if mappings are current, `1` on fetch failure, `2` if new sources were found.

---

## Deploying from the delegated administrator account

`sl2cw apply` can create the CloudWatch configuration for you. Run it from the account that is both the CloudWatch delegated administrator for your organization and the Security Lake delegated administrator. It deploys the CloudFormation templates as stacks (`sl2cw-telemetry`, `sl2cw-centralization`, `sl2cw-ocsf-pipelines`, `sl2cw-s3-tables-access`, `sl2cw-subscription-filters`), so you get change sets, stack events and rollback. Terraform and CDK users keep deploying their own output.

**Prerequisites (set up once, by your organization administrator):**
1. In the organization management account, turn on CloudWatch telemetry configuration (CloudWatch console, Settings, Telemetry config), or run `aws observabilityadmin start-telemetry-evaluation-for-organization`. This enables trusted access and starts resource discovery. It can take a couple of minutes to show as running, and the first attempt can fail while service-linked roles are created, so run it again if so.
2. Register the account you will run from as a delegated administrator for `observabilityadmin.amazonaws.com`. (The organization management account also passes the check.)
3. Run sl2cw with credentials for that account. `sl2cw apply` checks both prerequisites first and stops with an explanation if either is missing.

**Preview first.** Without `--apply` the command only previews: it runs discovery (read-only), builds the templates, creates a change set for each stack, prints what would change, and removes the change sets. For a stack that does not exist yet, CloudFormation needs an empty placeholder stack to hold the change set; the preview creates it and removes it again. You must say where the rules apply, either `--scope "AccountId = '123456789012'"` for one account (recommended for a first deployment) or `--whole-organization`.

```bash
# Preview
sl2cw apply --profile security-admin --region us-east-1 --scope "AccountId = '123456789012'"

# Deploy. --confirm-account must equal the account you are running from (or type it when prompted)
sl2cw apply --profile security-admin --region us-east-1 --scope "AccountId = '123456789012'" \
  --apply --confirm-account 111122223333

# Remove what sl2cw created (preview, then --apply). Security Lake is not touched.
sl2cw destroy --profile security-admin --region us-east-1
sl2cw destroy --profile security-admin --region us-east-1 --apply --confirm-account 111122223333
```

| Option | Meaning |
|---|---|
| `--scope EXPR` | Where the rules apply, for example `AccountId = '123456789012'`. Required unless you pass `--whole-organization` |
| `--whole-organization` | Apply the rules to every account in the organization |
| `--stack-prefix NAME` | Prefix for stack names (default `sl2cw`; letters, digits and hyphens, starting with a letter) |
| `--region` | Region to deploy to. It is also the centralization destination region |
| `--ocsf-version v1.5` | Also deploy OCSF pipelines |
| `--only 01,02` | Deploy only some templates |
| `--subscriber NAME=DEST_ARN,ROLE_ARN` | Kinesis stream and IAM role for a subscriber, needed for template 05. Repeat for each subscriber. Without it, template 05 is skipped |
| `--wait-for-data-minutes N` | For template 04, retry for up to N minutes while the `logs` database does not exist yet |
| `--allow-incomplete` | Continue even if discovery was incomplete (not recommended) |

**Things to know**
- sl2cw tags every stack it creates (`created-by=sl2cw`) and will only update or delete stacks that carry the tag. A stack with the same name that it did not create is left alone and reported. A failed first attempt that sl2cw created (`ROLLBACK_COMPLETE`) is deleted and recreated on `--apply`; a preview never deletes anything.
- Deployment happens in template order and stops at the first failure. Re-running is safe; stacks with no changes are left alone.
- Template 04 (Lake Formation access) fails with "Database not found" until log data has flowed through the S3 Tables integration. Deploy 01 and 02 first, wait for data, then run again with `--only 04` or `--wait-for-data-minutes`.
- Changing the scope of rules that are already deployed to many regions can take several minutes and may time out in CloudFormation. Choose the scope before the first deployment.
- `sl2cw destroy` deletes the stacks. Resources the rules created, such as VPC flow logs and the log groups that received data, are not deleted and must be removed separately.
- This does not copy existing Security Lake data into CloudWatch, does not turn Security Lake off, and does not re-point downstream consumers such as a SIEM. Both services run in parallel, and you pay ingestion on both until you decide what to turn off.
- The web UI only generates files. Use the command line to apply.
- `sl2cw apply` was tested with an administrator role. The permissions it needs are those of the resources in the templates (CloudFormation, ObservabilityAdmin, IAM, Lake Formation, CloudWatch Logs) plus the discovery permissions below; a least-privilege policy has not been validated.

## Required IAM Permissions

The following read-only IAM permissions are required before running sl2cw:

```
sts:GetCallerIdentity
securitylake:ListDataLakes
securitylake:GetDataLakeOrganizationConfiguration
securitylake:ListLogSources
securitylake:ListSubscribers
organizations:ListAccounts
organizations:ListRoots
organizations:ListOrganizationalUnitsForParent
logs:DescribeLogGroups
logs:DescribeSubscriptionFilters
```

> **Note:** For complete discovery across all regions and accounts, run sl2cw from the Security Lake **delegated administrator** account. If the resolved credentials belong to a different account, sl2cw will display a warning that discovery may be incomplete.

---

## Generated IaC Files

The exported ZIP package (`sl2cw-output-{timestamp}.zip`) contains the following files, intended to be deployed in order:

| # | Filename prefix | Description |
|---|---|---|
| 1 | `01-telemetry-enablement` | Organization Telemetry Rules — enables CW telemetry collection for each discovered Security Lake source type. Retention policies (mapped from Security Lake lifecycle settings) are applied inline via `RetentionInDays` in the rule's `DestinationConfiguration`. |
| 2 | `02-centralization-rules` | CloudWatch Logs cross-account centralization rules. For CloudFormation, this also includes the S3 Tables Integration resource and IAM role when LakeFormation subscribers are present. |
| 3 | `03-ocsf-transformers` *(optional)* | OCSF Telemetry Pipelines — one pipeline per unique `(data_source_name, data_source_type)` pair with the `ocsf` processor; only included when `--ocsf-version` is set. |
| 4 | `04-s3-tables-and-query-access` *(optional)* | LakeFormation resource registration and per-subscriber SELECT+DESCRIBE grants for querying centralized logs via Athena/S3 Tables; only included when LAKEFORMATION subscribers are present. |
| 5 | `05-subscription-filters` *(optional)* | CloudWatch Logs subscription filters for Kinesis Data Streams/Firehose delivery; only included when S3-access subscribers are present. |

> **Deployment sequencing for template 04:** The `logs` database in `s3tablescatalog/aws-cloudwatch` is created asynchronously by AWS only after log data flows through the S3 Tables Integration (template 02). Deploy templates 01 and 02 first, wait for data to be ingested, then verify the database exists by running `SHOW DATABASES IN "s3tablescatalog/aws-cloudwatch"` in Athena before deploying template 04. Deploying template 04 before the `logs` database exists will fail with "Database not found."

> **Prerequisites for template 04 (S3 Tables + LakeFormation):**
> - AWS Lake Formation **permission version 4** (or higher) must be enabled in the destination account. Earlier permission versions do not support S3 Tables catalog resources. Enable via the Lake Formation console → Settings → Permission version.
> - The S3 Tables integration (template 02) must be deployed and data must be flowing before the `logs` database exists.
> - Template 04 registers the table buckets with Lake Formation and then creates the `s3tablescatalog` federated catalog in the Glue Data Catalog. If you already turned on the S3 Tables integration with AWS analytics services (S3 console, Table buckets, Enable integration), the catalog exists: deploy with the template parameter `CreateS3TablesCatalog=false`.
> - Lake Formation needs a few minutes after the catalog is created before it can reach the table buckets. `sl2cw apply` retries for you; with Terraform or CDK, re-run if the grant fails with `FederationSourceException`.
> - The principal that deploys template 04 must be a Lake Formation data lake administrator (Lake Formation console, Administrative roles and tasks), because the template creates a catalog and registers a location. With `sl2cw apply` and Terraform that is the role you run as. With CDK it is the CloudFormation execution role (`cdk-<qualifier>-cfn-exec-role-...`), so add that role as an administrator or deploy template 04 with `sl2cw apply`.
> - Grants go to the subscribers' account IDs. A subscriber in the destination account itself is skipped, because Lake Formation cannot grant to the account that owns the catalog. To query from the destination account, grant `SELECT` and `DESCRIBE` on the `logs` database to your own IAM role in Lake Formation.

> **Prerequisites for template 05 (Subscription Filters):** Each subscriber requires two pre-created resources before deploying this template:
> - A **Kinesis Data Stream** (or Firehose delivery stream) owned by the subscriber to receive log events.
> - An **IAM role** that CloudWatch Logs assumes to put records into that stream. The role must:
>   - Trust `logs.amazonaws.com` with an `aws:SourceAccount` condition restricting to your account ID.
>   - Grant `kinesis:PutRecord` and `kinesis:PutRecords` on the destination stream ARN (or `firehose:PutRecord` and `firehose:PutRecordBatch` for Firehose).
>
> These resources are not generated by sl2cw because they depend on infrastructure owned by the subscriber.

<details>
<summary>Sample IAM trust policy and permissions policy for subscription filter roles</summary>

**Trust policy** (allows CloudWatch Logs to assume the role):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": {
        "Service": "logs.amazonaws.com"
      },
      "Action": "sts:AssumeRole",
      "Condition": {
        "StringEquals": {
          "aws:SourceAccount": "<YOUR-ACCOUNT-ID>"
        }
      }
    }
  ]
}
```

**Permissions policy** (for Kinesis Data Streams delivery):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "kinesis:PutRecord",
        "kinesis:PutRecords"
      ],
      "Resource": "arn:aws:kinesis:<REGION>:<SUBSCRIBER-ACCOUNT-ID>:stream/<STREAM-NAME>"
    }
  ]
}
```

**Permissions policy** (for Kinesis Firehose delivery):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "firehose:PutRecord",
        "firehose:PutRecordBatch"
      ],
      "Resource": "arn:aws:firehose:<REGION>:<SUBSCRIBER-ACCOUNT-ID>:deliverystream/<STREAM-NAME>"
    }
  ]
}
```

Create one role per subscriber and provide the Role ARN and Destination Stream ARN as parameters when deploying template 05.

</details>

> **Important — AWS sources only:** sl2cw generates IaC for **AWS-native log sources** (VPC Flow Logs, CloudTrail, Route 53, EKS, WAF, Security Hub, NLB, CloudFront, EC2). Custom log sources added to Security Lake are not supported for IaC generation. If custom sources are detected during discovery, they will appear in the discovery report but will not have corresponding IaC generated.

> **Subscription filter limit:** CloudWatch Logs supports a maximum of 2 subscription filters per log group (this is a hard limit and cannot be increased). If your Security Lake configuration has more than 2 subscribers consuming the same source, sl2cw will comment out the excess filters in the generated template. To deliver to additional subscribers, consolidate behind a shared Kinesis Data Stream with fan-out, or use an account-level subscription filter.

> **LakeFormation grants use `PermissionsWithGrantOption`:** The generated CloudFormation template grants both `Permissions` and `PermissionsWithGrantOption` (SELECT, DESCRIBE) to subscriber accounts. This allows subscribers to further delegate query access to principals within their own account (e.g., Athena workgroups, downstream roles). If your security posture requires preventing re-delegation, modify the generated template to remove the `PermissionsWithGrantOption` block.

### Format-specific notes

| Feature | CloudFormation | Terraform | CDK |
|---|---|---|---|
| Telemetry enablement (retention, destination, flow log settings) | Native | Native (awscc provider) | Native |
| Centralization rules (including the separate EKS rule) | Native | Native | Native |
| S3 Tables integration for Lake Formation subscribers | Native | Native | Native |
| OCSF transformers | Native | Deploys the CloudFormation template | Includes the CloudFormation template |
| S3 Tables query access (Lake Formation registration and grants) | Native | Deploys the CloudFormation template | Includes the CloudFormation template |
| Subscription filters | Native | Native | Native |

> **Companion templates.** For Terraform and CDK, OCSF pipelines and Lake Formation query access are deployed from the CloudFormation templates, which the export places next to the `.tf` and `.ts` files as `03-ocsf-transformers.cfn.yaml` and `04-s3-tables-and-query-access.cfn.yaml`. Keep them in the same directory as the numbered file that references them. The awscc Terraform provider has no telemetry pipelines resource, and using the same templates keeps OCSF and Lake Formation behavior identical in all three formats.

> **Limit the first deployment with `--scope`.** By default, telemetry rules apply to every account in the organization and to all selected regions. Pass `--scope "AccountId = '123456789012'"` to `sl2cw discover --headless` to apply the rules and the centralization source to one account first. The same value is used in all three formats. Changing the scope of a deployed multi-region telemetry rule can take several minutes and may time out in CloudFormation, so choose the scope before the first deployment.

> **Cleaning up.** Deleting an organization telemetry rule does not delete the resources it created, such as VPC flow logs and the log groups that receive the data. Remove those separately.

> **`--redact`** applies to the exported JSON files. Account IDs that appear in the generated IaC (for example Lake Formation grants) are not redacted.

> **Security.** The web UI binds to localhost only and rejects requests whose Host header is not a loopback name, so a web page cannot reach it through DNS rebinding.

The package also includes:
- `README.md` — deployment instructions and prerequisites checklist
- `discovery-report.json` — full structured output of the discovery phase
- `plan.json` — complete source, retention, encryption, and subscriber mappings

---

## Dependencies

See [`pyproject.toml`](./pyproject.toml) for the full list of Python dependencies.
