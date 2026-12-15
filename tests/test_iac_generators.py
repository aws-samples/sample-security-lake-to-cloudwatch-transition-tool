"""Property tests for IaC generators.

# Feature: sl2cw
# Property 3:  IaC Generation Idempotency          — Validates: Requirement 9.5
# Property 8:  OCSF Conditional Generation         — Validates: Requirements 8.1, 8.2, 8.3
# Property 9:  IaC Deployment Order Invariant      — Validates: Requirement 9.4
# Property 10: No Hardcoded Account IDs in IaC     — Validates: Requirement 9.6
# Property 11: ZIP Package Completeness            — Validates: Requirement 10.1
"""

from __future__ import annotations

import io
import re
import zipfile

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from sl2cw.discovery.models import (
    DataLakeRegion,
    DataLakeSource,
    DiscoveryReport,
    DiscoveryWarning,
    EncryptionConfig,
    EncryptionType,
    LifecycleConfig,
    OrgAccount,
    OrgUnit,
    ReplicationConfig,
    SourceStatus,
    Subscriber,
    SubscriberAccessType,
)
from sl2cw.generators.cloudformation import CloudFormationGenerator
from sl2cw.generators.packager import package_zip, zip_filename
from sl2cw.generators.terraform import TerraformGenerator
from sl2cw.planning.models import (
    EncryptionMapping,
    IaCFile,
    IaCFormat,
    GenerationPlan,
    PlanWarning,
    OCSFVersion,
    PlanOptions,
    RetentionMapping,
    SourceMapping,
    SubscriberMapping,
)

# ---------------------------------------------------------------------------
# Shared Hypothesis strategies (reused from test_models_roundtrip where possible)
# ---------------------------------------------------------------------------

_text = st.text(
    min_size=1,
    max_size=32,
    alphabet=st.characters(whitelist_categories=("Lu", "Ll", "Nd", "Pc")),
)
_optional_text = st.one_of(st.none(), _text)

_source_mapping = st.builds(
    SourceMapping,
    source_name=st.sampled_from(
        ["ROUTE53", "VPC_FLOW", "CLOUD_TRAIL_MGMT", "LAMBDA_EXECUTION",
         "S3_DATA", "EKS_AUDIT", "WAF", "SH_FINDINGS"]
    ),
    source_version=st.just("2.0"),
    account_id=_text,
    region=st.sampled_from(["us-east-1", "eu-west-1", "ap-southeast-2"]),
    log_group_name=st.builds(
        lambda n: f"/aws/sl2cw/{n}",
        n=_text,
    ),
    telemetry_config=st.fixed_dictionaries({}),
    centralization_rule=st.fixed_dictionaries({}),
)

_retention_mapping = st.builds(
    RetentionMapping,
    original_days=st.one_of(st.none(), st.integers(min_value=1, max_value=3653)),
    mapped_days=st.one_of(st.none(), st.integers(min_value=1, max_value=3653)),
    was_capped=st.booleans(),
    warning=_optional_text,
)

_encryption_mapping = st.builds(
    EncryptionMapping,
    source_type=st.sampled_from(["S3_MANAGED_KEY", "SSE_KMS"]),
    source_kms_arn=_optional_text,
    target_type=st.sampled_from(["AES256", "KMS"]),
    target_kms_arn=_optional_text,
    logs_managed_tag=st.booleans(),
)

_subscriber_mapping = st.builds(
    SubscriberMapping,
    subscriber_id=_text,
    subscriber_name=_text,
    subscriber_description=_optional_text,
    principal=_text,
    access_type=st.sampled_from(["S3", "LAKEFORMATION"]),
    delivery_mechanism=st.sampled_from(["KINESIS_STREAMS", "KINESIS_FIREHOSE", "S3_TABLES"]),
    source_log_groups=st.lists(
        st.builds(lambda n: f"/aws/sl2cw/{n}", n=_text),
        max_size=3,
    ),
)

_plan_options = st.builds(
    PlanOptions,
    iac_format=st.sampled_from(IaCFormat),
    ocsf_version=st.one_of(st.none(), st.sampled_from(OCSFVersion)),
    region_override=_optional_text,
)

_generation_plan = st.builds(
    GenerationPlan,
    generated_at=st.just("2024-01-01T00:00:00+00:00"),
    options=_plan_options,
    source_mappings=st.lists(_source_mapping, max_size=4),
    retention_mappings=st.lists(_retention_mapping, max_size=4),
    encryption_mappings=st.lists(_encryption_mapping, max_size=2),
    subscriber_mappings=st.lists(_subscriber_mapping, max_size=3),
    warnings=st.just([]),
    prerequisites=st.just([]),
)

# A plan strategy that always uses CloudFormation (for format-agnostic property tests)
_cfn_plan = _generation_plan.map(
    lambda p: p.model_copy(
        update={"options": p.options.model_copy(update={"iac_format": IaCFormat.CLOUDFORMATION})}
    )
)

# ---------------------------------------------------------------------------
# Minimal DiscoveryReport for packager tests
# ---------------------------------------------------------------------------

_discovery_report = st.builds(
    DiscoveryReport,
    generated_at=st.just("2024-01-01T00:00:00+00:00"),
    account_id=_text,
    identity_arn=_text,
    region=st.just("us-east-1"),
    data_lakes=st.just([]),
    sources=st.just([]),
    subscribers=st.just([]),
    org_accounts=st.just([]),
    org_units=st.just([]),
    warnings=st.just([]),
    unsupported_regions=st.just([]),
)


# ---------------------------------------------------------------------------
# Helper: instantiate the right generator for a plan
# ---------------------------------------------------------------------------

def _generator_for(plan: GenerationPlan):
    if plan.options.iac_format == IaCFormat.TERRAFORM:
        return TerraformGenerator()
    # Default to CloudFormation for both CFN and CDK in these tests
    # (CDK generator is covered by its own unit tests)
    return CloudFormationGenerator()


# ===========================================================================
# Property 3: IaC Generation Idempotency
# Validates: Requirement 9.5
# ===========================================================================

@settings(max_examples=100)
@given(_cfn_plan)
def test_property_3_iac_idempotency(plan: GenerationPlan) -> None:
    # Feature: sl2cw, Property 3: IaC Generation Idempotency
    gen = CloudFormationGenerator()
    files_a = gen.generate_all(plan)
    files_b = gen.generate_all(plan)

    assert len(files_a) == len(files_b), "Number of generated files must be identical across calls"

    by_name_a = {f.filename: f for f in files_a}
    by_name_b = {f.filename: f for f in files_b}

    assert set(by_name_a) == set(by_name_b), "Filenames must be identical across calls"
    for name in by_name_a:
        assert by_name_a[name].content == by_name_b[name].content, (
            f"Content of {name!r} differs between two calls with the same plan"
        )
        assert by_name_a[name].deployment_order == by_name_b[name].deployment_order


# ===========================================================================
# Property 8: OCSF Conditional Generation
# Validates: Requirements 8.1, 8.2, 8.3
# ===========================================================================

@settings(max_examples=100)
@given(
    _cfn_plan,
    st.one_of(st.none(), st.sampled_from(OCSFVersion)),
)
def test_property_8_ocsf_conditional_generation(
    base_plan: GenerationPlan,
    ocsf_version: OCSFVersion | None,
) -> None:
    # Feature: sl2cw, Property 8: OCSF Conditional Generation
    plan = base_plan.model_copy(
        update={"options": base_plan.options.model_copy(update={"ocsf_version": ocsf_version})}
    )
    gen = CloudFormationGenerator()
    files = gen.generate_all(plan)

    ocsf_files = [f for f in files if "03-ocsf-transformers" in f.filename or f.deployment_order == 3]

    if ocsf_version is None:
        assert not ocsf_files, (
            "No OCSF file should be generated when ocsf_version is None"
        )
    elif not plan.source_mappings:
        # No sources means no OCSF pipelines even if version is set
        assert not ocsf_files, (
            "No OCSF file should be generated when there are no source mappings"
        )
    else:
        assert len(ocsf_files) == 1, "Exactly one OCSF file should be generated when enabled"
        ocsf_file = ocsf_files[0]
        assert ocsf_file.deployment_order == 3
        assert "03-ocsf-transformers" in ocsf_file.filename

        numeric = ocsf_version.value.lstrip("v")  # "1.5"
        assert "- ocsf:" in ocsf_file.content, "OCSF file must reference the ocsf processor"
        # Security Hub CSPM findings use OCSF 1.1 with no mapping_version by design,
        # so a plan whose only source is SH_FINDINGS carries "1.1", not the global version.
        source_names = {sm.source_name for sm in plan.source_mappings}
        if source_names == {"SH_FINDINGS"}:
            assert 'version: "1.1"' in ocsf_file.content, "Security Hub CSPM pipelines use OCSF 1.1"
            assert "mapping_version" not in ocsf_file.content
        else:
            assert f'version: "{numeric}"' in ocsf_file.content, (
                f"OCSF file must contain version string '{numeric}'"
            )


# ===========================================================================
# Property 9: IaC Deployment Order Invariant
# Validates: Requirement 9.4
# ===========================================================================

@settings(max_examples=100)
@given(_generation_plan)
def test_property_9_deployment_order_invariant(plan: GenerationPlan) -> None:
    # Feature: sl2cw, Property 9: IaC Deployment Order Invariant
    gen = _generator_for(plan)
    # CloudFormation templates shipped next to Terraform and CDK files (*.cfn.yaml) are
    # included by the numbered file with the same prefix and are not deployed on their own.
    files = [f for f in gen.generate_all(plan) if not f.filename.endswith(".cfn.yaml")]

    orders = [f.deployment_order for f in files]

    # All deployment_order values must be in [1, 7]
    for f in files:
        assert 1 <= f.deployment_order <= 7, (
            f"{f.filename} has deployment_order={f.deployment_order} outside [1,7]"
        )

    # No two files share the same deployment_order
    assert len(orders) == len(set(orders)), (
        f"Duplicate deployment_order values found: {orders}"
    )

    # Filename prefix must match deployment_order (zero-padded two digits)
    for f in files:
        expected_prefix = f"{f.deployment_order:02d}-"
        assert f.filename.startswith(expected_prefix), (
            f"{f.filename!r} does not start with expected prefix {expected_prefix!r}"
        )


# ===========================================================================
# Property 10: No Hardcoded Account IDs in IaC
# Validates: Requirement 9.6
# ===========================================================================

# Regex that matches a bare 12-digit AWS account ID as a standalone token
_BARE_ACCOUNT_ID_RE = re.compile(r'(?<!["\'\w])(\d{12})(?!["\'\w])')

# Patterns that are acceptable (parameter declarations, variable defs, comments)
_ALLOWED_CONTEXTS = re.compile(
    r"(#.*|//.*|Description:.*|description\s*=.*|Default:.*|default\s*=.*"
    r"|Parameters:|variable\s+\"|AllowedValues:|\s+-\s+\d{12}$)",
    re.MULTILINE,
)


@settings(max_examples=100)
@given(
    _generation_plan,
    st.from_regex(r"\d{12}", fullmatch=True),
)
def test_property_10_no_hardcoded_account_ids(
    base_plan: GenerationPlan,
    account_id: str,
) -> None:
    # Feature: sl2cw, Property 10: No Hardcoded Account IDs in IaC
    # Inject the generated account_id into all source/subscriber mappings
    new_sources = [
        sm.model_copy(update={"account_id": account_id})
        for sm in base_plan.source_mappings
    ]
    plan = base_plan.model_copy(update={"source_mappings": new_sources})

    gen = _generator_for(plan)
    files = gen.generate_all(plan)

    for f in files:
        # Strip comment lines before checking
        non_comment_lines = [
            line for line in f.content.splitlines()
            if not line.lstrip().startswith("#")
            and not line.lstrip().startswith("//")
        ]
        non_comment_content = "\n".join(non_comment_lines)

        # The account_id must not appear as a bare literal in resource definitions
        # (it may appear inside ${var.account_id} or ${AccountId} interpolations)
        bare_matches = _BARE_ACCOUNT_ID_RE.findall(non_comment_content)
        for match in bare_matches:
            if match == account_id:
                # Check it's inside an interpolation expression, not a bare literal
                # Find the surrounding context
                for m in _BARE_ACCOUNT_ID_RE.finditer(non_comment_content):
                    if m.group() == account_id:
                        start = max(0, m.start() - 20)
                        ctx = non_comment_content[start: m.end() + 5]
                        assert "${" in ctx or "var." in ctx or "Ref" in ctx, (
                            f"Bare account ID {account_id!r} found in {f.filename}:\n...{ctx}..."
                        )


# ===========================================================================
# Property 11: ZIP Package Completeness
# Validates: Requirement 10.1
# ===========================================================================

@settings(max_examples=100)
@given(_cfn_plan, _discovery_report)
def test_property_11_zip_package_completeness(
    plan: GenerationPlan,
    report: DiscoveryReport,
) -> None:
    # Feature: sl2cw, Property 11: ZIP Package Completeness
    gen = CloudFormationGenerator()
    iac_files = gen.generate_all(plan)

    zip_bytes = package_zip(plan, iac_files, report)

    assert len(zip_bytes) > 0, "ZIP must not be empty"

    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        names = set(zf.namelist())

        # Required fixed files must always be present
        assert "README.md" in names, "README.md missing from ZIP"
        assert "discovery-report.json" in names, "discovery-report.json missing from ZIP"
        assert "plan.json" in names, "plan.json missing from ZIP"

        # Every IaCFile must be present and non-empty
        for iac_file in iac_files:
            assert iac_file.filename in names, (
                f"{iac_file.filename} missing from ZIP"
            )
            content = zf.read(iac_file.filename)
            assert len(content) > 0, f"{iac_file.filename} is empty in ZIP"

        # Fixed files must also be non-empty
        for required in ("README.md", "discovery-report.json", "plan.json"):
            assert len(zf.read(required)) > 0, f"{required} is empty in ZIP"


# ===========================================================================
# Unit test: zip_filename pattern
# ===========================================================================

def test_zip_filename_pattern() -> None:
    name = zip_filename("2024-06-15T12:30:00+00:00")
    assert name.startswith("sl2cw-output-")
    assert name.endswith(".zip")
    # Colons replaced with dashes for filesystem safety
    assert ":" not in name
