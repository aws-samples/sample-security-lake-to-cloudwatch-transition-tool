"""Property tests for JSON round-trip correctness of DiscoveryReport and GenerationPlan.

# Feature: sl2cw, Property 2: JSON Round-Trip Correctness
# Validates: Requirements 18.1, 18.2, 18.3
"""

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
from sl2cw.planning.models import (
    EncryptionMapping,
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
# Shared primitives
# ---------------------------------------------------------------------------

_text = st.text(min_size=1, max_size=64, alphabet=st.characters(whitelist_categories=("Lu", "Ll", "Nd", "Pc")))
_optional_text = st.one_of(st.none(), _text)

# ---------------------------------------------------------------------------
# Discovery model strategies
# ---------------------------------------------------------------------------

_encryption_config = st.builds(
    EncryptionConfig,
    type=st.sampled_from(EncryptionType),
    kms_key_arn=_optional_text,
)

_lifecycle_config = st.builds(
    LifecycleConfig,
    expiration_days=st.one_of(st.none(), st.integers(min_value=1, max_value=3653)),
)

_replication_config = st.builds(
    ReplicationConfig,
    regions=st.lists(_text, max_size=5),
    role_arn=_optional_text,
)

_data_lake_region = st.builds(
    DataLakeRegion,
    region=_text,
    s3_bucket_arn=_text,
    encryption=_encryption_config,
    lifecycle=_lifecycle_config,
    replication=_replication_config,
)

_data_lake_source = st.builds(
    DataLakeSource,
    source_name=_text,
    source_version=_text,
    account_id=_text,
    region=_text,
    status=st.sampled_from(SourceStatus),
)

_subscriber = st.builds(
    Subscriber,
    subscriber_id=_text,
    subscriber_name=_text,
    subscriber_description=_optional_text,
    principal=_text,
    access_type=st.sampled_from(SubscriberAccessType),
    source_types=st.lists(_text, max_size=5),
    region=_text,
)

_org_account = st.builds(
    OrgAccount,
    account_id=_text,
    name=_text,
    email=_text,
    ou_id=_optional_text,
)

_org_unit = st.builds(
    OrgUnit,
    id=_text,
    name=_text,
    parent_id=_optional_text,
)

_discovery_warning = st.builds(
    DiscoveryWarning,
    api_call=_text,
    message=_text,
    severity=st.sampled_from(["warning", "error"]),
)

_discovery_report = st.builds(
    DiscoveryReport,
    generated_at=_text,
    account_id=_text,
    identity_arn=_text,
    region=_text,
    data_lakes=st.lists(_data_lake_region, max_size=5),
    sources=st.lists(_data_lake_source, max_size=5),
    subscribers=st.lists(_subscriber, max_size=5),
    org_accounts=st.lists(_org_account, max_size=5),
    org_units=st.lists(_org_unit, max_size=5),
    warnings=st.lists(_discovery_warning, max_size=5),
    unsupported_regions=st.lists(_text, max_size=5),
)

# ---------------------------------------------------------------------------
# Planning model strategies
# ---------------------------------------------------------------------------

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

_source_mapping = st.builds(
    SourceMapping,
    source_name=_text,
    source_version=_text,
    account_id=_text,
    region=_text,
    log_group_name=_text,
    telemetry_config=st.fixed_dictionaries({}),
    centralization_rule=st.fixed_dictionaries({}),
)

_subscriber_mapping = st.builds(
    SubscriberMapping,
    subscriber_id=_text,
    subscriber_name=_text,
    subscriber_description=_optional_text,
    principal=_text,
    access_type=st.sampled_from(["S3", "LAKEFORMATION"]),
    delivery_mechanism=st.sampled_from(["KINESIS_STREAMS", "KINESIS_FIREHOSE", "S3_TABLES"]),
    source_log_groups=st.lists(_text, max_size=5),
)

_plan_options = st.builds(
    PlanOptions,
    iac_format=st.sampled_from(IaCFormat),
    ocsf_version=st.one_of(st.none(), st.sampled_from(OCSFVersion)),
    region_override=_optional_text,
)

_plan_warning = st.builds(
    PlanWarning,
    category=st.sampled_from(["retention_cap", "unsupported_region", "partial_discovery"]),
    message=_text,
    affected_resource=_optional_text,
)

_generation_plan = st.builds(
    GenerationPlan,
    generated_at=_text,
    options=_plan_options,
    source_mappings=st.lists(_source_mapping, max_size=5),
    retention_mappings=st.lists(_retention_mapping, max_size=5),
    encryption_mappings=st.lists(_encryption_mapping, max_size=5),
    subscriber_mappings=st.lists(_subscriber_mapping, max_size=5),
    warnings=st.lists(_plan_warning, max_size=5),
    prerequisites=st.lists(_text, max_size=5),
)

# ---------------------------------------------------------------------------
# Property tests
# ---------------------------------------------------------------------------


@settings(max_examples=100)
@given(_discovery_report)
def test_discovery_report_json_round_trip(report: DiscoveryReport) -> None:
    # Feature: sl2cw, Property 2: JSON Round-Trip Correctness
    # Validates: Requirements 18.1, 18.2, 18.3
    json_str = report.model_dump_json()
    restored = DiscoveryReport.model_validate_json(json_str)
    assert restored == report


@settings(max_examples=100)
@given(_generation_plan)
def test_generation_plan_json_round_trip(plan: GenerationPlan) -> None:
    # Feature: sl2cw, Property 2: JSON Round-Trip Correctness
    # Validates: Requirements 18.1, 18.2, 18.3
    json_str = plan.model_dump_json()
    restored = GenerationPlan.model_validate_json(json_str)
    assert restored == plan
