# sl2cw — Security Lake to CloudWatch Logs IaC Generator

This sample demonstrates how to use your existing Amazon Security Lake configuration and generates sample Infrastructure-as-Code (IaC) templates for an equivalent Amazon CloudWatch Logs centralization setup. It runs entirely on your local machine using your existing AWS credentials — no cloud infrastructure required.

The tool is strictly **read-only** during discovery and never creates, modifies, or deletes any resources in your AWS environment.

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
| `--max-accounts` | integer | `1000` | Maximum number of accounts to discover |
| `--discovery-timeout` | seconds | `300` | Discovery timeout in seconds |

**Exit codes:** `0` on success, `1` on AWS API failure, `2` on validation error or incomplete discovery.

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

## Required IAM Permissions

The following read-only IAM permissions are required before running sl2cw:

```
sts:GetCallerIdentity
securitylake:ListDataLakes
securitylake:GetDataLakeSources
securitylake:GetDataLakeOrganizationConfiguration
securitylake:ListLogSources
securitylake:ListSubscribers
securitylake:ListDataLakeExceptions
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
| Telemetry enablement | ✅ Full | ✅ Full | ✅ Full |
| Centralization rules | ✅ Full (includes S3 Tables Integration for LF subscribers) | ✅ Centralization only (no S3 Tables Integration) | ✅ Full |
| OCSF transformers | ✅ Full (deduplicates by data_source pair) | ✅ Basic | ✅ Full |
| S3 Tables + LakeFormation | ✅ Full (IAM role, LF resource registration, per-subscriber grants) | ⚠️ Stub only (S3 Tables bucket resource) | ⚠️ Stub only (TODO placeholder) |
| Subscription filters | ✅ Full | ✅ Full | ✅ Full |

> **Terraform/CDK limitation:** The Terraform and CDK generators currently produce minimal stubs for LakeFormation integration. Terraform creates only the S3 Tables bucket resource; CDK outputs a TODO placeholder. Neither generates the IAM role, LakeFormation resource registration, or per-subscriber permission grants. If you have LAKEFORMATION subscribers, use CloudFormation output or reference it to build the equivalent manually.

The package also includes:
- `README.md` — deployment instructions and prerequisites checklist
- `discovery-report.json` — full structured output of the discovery phase
- `plan.json` — complete source, retention, encryption, and subscriber mappings

---

## Dependencies

See [`pyproject.toml`](./pyproject.toml) for the full list of Python dependencies.
