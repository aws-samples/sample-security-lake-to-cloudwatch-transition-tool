"""ZIP package assembler for the IaC export."""

from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime, timezone

from sl2cw.discovery.models import DiscoveryReport
from sl2cw.planning.models import IaCFile, GenerationPlan

_README_TEMPLATE = """\
# sl2cw Output Package

Generated: {generated_at}

## Contents

{file_list}

## Deployment Order

Deploy the IaC files in the numbered order shown above.

## Prerequisites

Before deploying organization-level rules (files 01 and 02):

1. Turn on CloudWatch telemetry configuration for the organization from the
   management account (CloudWatch console, Settings, Telemetry config). This
   enables trusted access between AWS Organizations and CloudWatch and starts
   resource discovery.
2. Deploy from the organization management account, or from a CloudWatch
   delegated administrator account. The centralization destination account
   should be the account you deploy 02 into.
3. Review the scope of the rules. Telemetry rules apply to the whole
   organization and all selected regions unless the package was generated with
   a scope. Regenerate with `--scope "AccountId = '<account-id>'"` to limit a
   first deployment to one account.

Template 04 (S3 Tables query access) creates Lake Formation grants on the
`logs` database, which only exists after log data has flowed through the S3
Tables integration from template 02. Deploy 04 after data has arrived. Lake
Formation permission version 4 or higher is required.

Template 05 (subscription filters) needs a Kinesis stream and an IAM role for
each subscriber. These are not generated because the subscriber owns them.

## Files

- `discovery-report.json` - Read-only snapshot of your Security Lake configuration.
- `plan.json`             - Mapping decisions made by sl2cw (retention, encryption, subscribers).
- IaC templates           - Deploy in the numbered order listed above.

## More Information

See the README in the repository this package was generated from.
"""


def package_zip(
    plan: GenerationPlan,
    iac_files: list[IaCFile],
    discovery_report: DiscoveryReport,
    redact: bool = False,
) -> bytes:
    """Assemble and return a ZIP archive as raw bytes.

    The archive always contains:
    - README.md
    - discovery-report.json
    - plan.json
    - All IaCFile objects passed in ``iac_files``

    If ``redact`` is True, sensitive fields (account IDs, ARNs, KMS keys) are
    redacted from the JSON files, and filenames are prefixed with ``[REDACTED]``.

    The ZIP filename embedded in the archive follows the pattern
    ``sl2cw-output-{timestamp}.zip`` where timestamp is ISO 8601.
    """
    buf = io.BytesIO()

    # Serialize reports to dicts for potential redaction
    discovery_dict = discovery_report.model_dump(mode="json")
    plan_dict = plan.model_dump(mode="json")

    if redact:
        from sl2cw.utils.redact import redact_dict
        discovery_dict = redact_dict(discovery_dict)
        plan_dict = redact_dict(plan_dict)

    discovery_json = json.dumps(discovery_dict, indent=2)
    plan_json = json.dumps(plan_dict, indent=2)

    # Determine filenames (with optional [REDACTED] prefix)
    discovery_filename = "[REDACTED] discovery-report.json" if redact else "discovery-report.json"
    plan_filename = "[REDACTED] plan.json" if redact else "plan.json"

    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        # Build file list for README
        sorted_files = sorted(iac_files, key=lambda f: f.deployment_order)
        file_list_lines = [
            f"  {idx + 1}. `{f.filename}` (deployment order {f.deployment_order})"
            for idx, f in enumerate(sorted_files)
        ]
        file_list_lines += [
            f"  {len(sorted_files) + 1}. `{discovery_filename}`",
            f"  {len(sorted_files) + 2}. `{plan_filename}`",
        ]

        readme = _README_TEMPLATE.format(
            generated_at=plan.generated_at,
            file_list="\n".join(file_list_lines),
        )
        zf.writestr("README.md", readme)

        # Serialised JSON reports
        zf.writestr(discovery_filename, discovery_json)
        zf.writestr(plan_filename, plan_json)

        # IaC template files
        for iac_file in sorted_files:
            zf.writestr(iac_file.filename, iac_file.content)

    return buf.getvalue()


def zip_filename(timestamp: str | None = None) -> str:
    """Return the canonical ZIP filename for a given ISO 8601 timestamp.

    If *timestamp* is omitted the current UTC time is used.
    """
    ts = timestamp or datetime.now(timezone.utc).isoformat(timespec="seconds")
    # Replace colons so the name is safe on all filesystems
    safe_ts = ts.replace(":", "-")
    return f"sl2cw-output-{safe_ts}.zip"
