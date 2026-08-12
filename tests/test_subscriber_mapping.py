"""Property 7: Subscriber Delivery Mapping
Validates: Requirements 7.1, 7.2, 7.3, 7.4
"""

from hypothesis import given, settings
from hypothesis import strategies as st

from sl2cw.discovery.models import (
    DataLakeRegion,
    DataLakeSource,
    DiscoveryReport,
    EncryptionConfig,
    EncryptionType,
    LifecycleConfig,
    ReplicationConfig,
    SourceStatus,
    Subscriber,
    SubscriberAccessType,
)
from sl2cw.planning.mapper import build_plan, map_subscriber
from sl2cw.planning.models import PlanOptions

subscriber_strategy = st.builds(
    Subscriber,
    subscriber_id=st.text(min_size=1),
    subscriber_name=st.text(min_size=1),
    subscriber_description=st.one_of(st.none(), st.text()),
    principal=st.text(min_size=1),
    access_type=st.sampled_from(SubscriberAccessType),
    source_types=st.lists(st.text(), max_size=5),
    region=st.text(min_size=1),
)


@given(subscriber=subscriber_strategy)
@settings(max_examples=100)
def test_subscriber_delivery_mapping(subscriber: Subscriber) -> None:
    """Property 7: Subscriber Delivery Mapping
    Validates: Requirements 7.1, 7.2, 7.3, 7.4
    """
    result = map_subscriber(subscriber)

    # Verify identity fields are preserved
    assert result.subscriber_name == subscriber.subscriber_name
    assert result.subscriber_description == subscriber.subscriber_description
    assert result.principal == subscriber.principal

    # Verify delivery mechanism based on access type
    if subscriber.access_type == SubscriberAccessType.S3:
        assert result.delivery_mechanism in {"KINESIS_STREAMS", "KINESIS_FIREHOSE"}
    elif subscriber.access_type == SubscriberAccessType.LAKEFORMATION:
        assert result.delivery_mechanism == "S3_TABLES"


# ---------------------------------------------------------------------------
# Bug 26: Custom sources must be excluded from subscriber source_log_groups
# ---------------------------------------------------------------------------

def _make_report(subscribers: list[Subscriber]) -> DiscoveryReport:
    """Minimal DiscoveryReport with given subscribers and no sources/data lakes."""
    return DiscoveryReport(
        generated_at="2026-01-01T00:00:00Z",
        account_id="123456789012",
        identity_arn="arn:aws:iam::123456789012:role/test",
        region="us-east-1",
        data_lakes=[
            DataLakeRegion(
                region="us-east-1",
                s3_bucket_arn="arn:aws:s3:::test",
                encryption=EncryptionConfig(type=EncryptionType.S3_MANAGED_KEY),
                lifecycle=LifecycleConfig(expiration_days=365),
                replication=ReplicationConfig(),
            )
        ],
        sources=[],
        subscribers=subscribers,
        org_accounts=[],
        org_units=[],
    )


def test_subscriber_mixed_aws_and_custom_sources_excludes_custom() -> None:
    """A subscriber with AWS + custom sources gets log groups ONLY for AWS sources."""
    sub = Subscriber(
        subscriber_id="sub-1",
        subscriber_name="srv-ocsf-access-management",
        principal="123456789012",
        access_type=SubscriberAccessType.S3,
        source_types=["VPC_FLOW", "srv-authentication", "srv-account-change"],
        region="us-east-1",
    )
    report = _make_report([sub])
    # Add VPC_FLOW as an active source so it's not filtered as disabled
    report.sources = [
        DataLakeSource(source_name="VPC_FLOW", source_version="2.0", account_id="123456789012", region="us-east-1", status=SourceStatus.ACTIVE),
    ]
    plan = build_plan(report, PlanOptions())

    # Only the AWS source log group should appear
    assert len(plan.subscriber_mappings) == 1
    sm = plan.subscriber_mappings[0]
    assert sm.source_log_groups == ["/aws/vpc/flow"]

    # A custom_source warning should be emitted
    custom_warnings = [w for w in plan.warnings if w.category == "custom_source"]
    assert len(custom_warnings) == 1
    assert "srv-authentication" in custom_warnings[0].message
    assert "srv-account-change" in custom_warnings[0].message


def test_subscriber_only_custom_sources_yields_empty_log_groups() -> None:
    """A subscriber with ONLY custom sources gets zero log groups and a warning."""
    sub = Subscriber(
        subscriber_id="sub-2",
        subscriber_name="srv-network-activity",
        principal="123456789012",
        access_type=SubscriberAccessType.S3,
        source_types=["srv-network-activity", "ocsf-syslog"],
        region="us-east-1",
    )
    report = _make_report([sub])
    plan = build_plan(report, PlanOptions())

    assert len(plan.subscriber_mappings) == 1
    sm = plan.subscriber_mappings[0]
    assert sm.source_log_groups == []

    custom_warnings = [w for w in plan.warnings if w.category == "custom_source"]
    assert len(custom_warnings) == 1
    assert "srv-network-activity" in custom_warnings[0].message


def test_subscriber_only_aws_sources_no_custom_warning() -> None:
    """A subscriber with only AWS sources gets all log groups and no custom warning."""
    sub = Subscriber(
        subscriber_id="sub-3",
        subscriber_name="all-aws-subscriber",
        principal="123456789012",
        access_type=SubscriberAccessType.S3,
        source_types=["VPC_FLOW", "CLOUD_TRAIL_MGMT"],
        region="us-east-1",
    )
    report = _make_report([sub])
    # Add sources as active so they're not filtered as disabled
    report.sources = [
        DataLakeSource(source_name="VPC_FLOW", source_version="2.0", account_id="123456789012", region="us-east-1", status=SourceStatus.ACTIVE),
        DataLakeSource(source_name="CLOUD_TRAIL_MGMT", source_version="2.0", account_id="123456789012", region="us-east-1", status=SourceStatus.ACTIVE),
    ]
    plan = build_plan(report, PlanOptions())

    assert len(plan.subscriber_mappings) == 1
    sm = plan.subscriber_mappings[0]
    assert "/aws/vpc/flow" in sm.source_log_groups
    assert "aws/cloudtrail/managementevents" in sm.source_log_groups

    custom_warnings = [w for w in plan.warnings if w.category == "custom_source"]
    assert len(custom_warnings) == 0

