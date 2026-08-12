"""Pure mapping functions: map_retention, map_encryption, map_subscriber, map_source, build_plan."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sl2cw.discovery.models import (
    DataLakeSource,
    DiscoveryReport,
    EncryptionConfig,
    EncryptionType,
    Subscriber,
    SubscriberAccessType,
)
from sl2cw.planning.models import (
    EncryptionMapping,
    GenerationPlan,
    PlanWarning,
    PlanOptions,
    RetentionMapping,
    SourceMapping,
    SubscriberMapping,
)
from sl2cw.utils.regions import CW_CENTRALIZATION_REGIONS
from sl2cw.utils.retention import map_retention
from sl2cw.data_sources import SOURCE_LOG_GROUPS as _SOURCE_LOG_GROUP, SOURCE_TELEMETRY_CONFIGS as _SOURCE_TELEMETRY

# Re-export map_retention so callers can import it from this module too.
__all__ = [
    "map_retention",
    "map_encryption",
    "map_subscriber",
    "map_source",
    "build_plan",
]

# ---------------------------------------------------------------------------
# Source-name → CloudWatch Logs log-group name mapping
# (Now imported from sl2cw.data_sources)
# ---------------------------------------------------------------------------


def map_encryption(encryption: EncryptionConfig) -> EncryptionMapping:
    """Map a Security Lake EncryptionConfig to a CloudWatch Logs EncryptionMapping.

    - S3_MANAGED_KEY → target_type="AES256", logs_managed_tag=False
    - SSE_KMS        → target_type="KMS",    logs_managed_tag=True,
                       target_kms_arn=encryption.kms_key_arn
    """
    if encryption.type == EncryptionType.S3_MANAGED_KEY:
        return EncryptionMapping(
            source_type=encryption.type.value,
            source_kms_arn=None,
            target_type="AES256",
            target_kms_arn=None,
            logs_managed_tag=False,
        )
    # SSE_KMS
    return EncryptionMapping(
        source_type=encryption.type.value,
        source_kms_arn=encryption.kms_key_arn,
        target_type="KMS",
        target_kms_arn=encryption.kms_key_arn,
        logs_managed_tag=True,
    )


def map_subscriber(
    subscriber: Subscriber,
    source_log_groups: Optional[list[str]] = None,
) -> SubscriberMapping:
    """Map a Security Lake Subscriber to a SubscriberMapping.

    - S3 access       → delivery_mechanism="KINESIS_STREAMS" (default)
    - LAKEFORMATION   → delivery_mechanism="S3_TABLES"
    Preserves subscriber_name, subscriber_description, and principal.
    """
    if subscriber.access_type == SubscriberAccessType.LAKEFORMATION:
        delivery = "S3_TABLES"
    else:
        # S3 access — default to Kinesis Data Streams
        delivery = "KINESIS_STREAMS"

    return SubscriberMapping(
        subscriber_id=subscriber.subscriber_id,
        subscriber_name=subscriber.subscriber_name,
        subscriber_description=subscriber.subscriber_description,
        principal=subscriber.principal,
        access_type=subscriber.access_type.value,
        delivery_mechanism=delivery,
        source_log_groups=source_log_groups or [],
    )


def map_source(source: DataLakeSource) -> SourceMapping:
    """Map a DataLakeSource to a SourceMapping with log group name and config blobs."""
    name_upper = source.source_name.upper()
    log_group = _SOURCE_LOG_GROUP.get(
        name_upper,
        f"/aws/securitylake/{source.source_name.lower()}",
    )
    telemetry = dict(_SOURCE_TELEMETRY.get(name_upper, {"service": source.source_name.lower()}))
    centralization_rule = {
        "log_group_name": log_group,
        "account_id": source.account_id,
        "region": source.region,
        "source_name": source.source_name,
        "source_version": source.source_version,
    }
    return SourceMapping(
        source_name=source.source_name,
        source_version=source.source_version,
        account_id=source.account_id,
        region=source.region,
        log_group_name=log_group,
        telemetry_config=telemetry,
        centralization_rule=centralization_rule,
    )


# ---------------------------------------------------------------------------
# Prerequisites checklist (Req 4.5, 17.2)
# ---------------------------------------------------------------------------

_IAM_PERMISSIONS = [
    "securitylake:ListDataLakes",
    "securitylake:GetDataLakeSources",
    "securitylake:GetDataLakeOrganizationConfiguration",
    "securitylake:ListLogSources",
    "securitylake:ListSubscribers",
    "securitylake:ListDataLakeExceptions",
    "organizations:ListAccounts",
    "organizations:ListOrganizationalUnitsForParent",
    "logs:DescribeLogGroups",
    "logs:DescribeSubscriptionFilters",
    "sts:GetCallerIdentity",
]

_SERVICE_PREREQUISITES = [
    "Amazon CloudWatch Logs cross-account observability (OAM) must be enabled in the monitoring account.",
    "AWS Organizations must be enabled if transitioning multi-account Security Lake sources.",
    "The IAM principal running this tool must be attached to a policy granting the permissions listed above.",
    "Ensure the target AWS account has sufficient CloudWatch Logs capacity for the number of log groups being created.",
]


def _build_prerequisites() -> list[str]:
    items: list[str] = []
    items.append("=== Required IAM Permissions ===")
    for perm in _IAM_PERMISSIONS:
        items.append(f"  - {perm}")
    items.append("=== Service Enablement ===")
    for svc in _SERVICE_PREREQUISITES:
        items.append(f"  - {svc}")
    return items


# ---------------------------------------------------------------------------
# build_plan
# ---------------------------------------------------------------------------

def build_plan(report: DiscoveryReport, options: PlanOptions) -> GenerationPlan:
    """Orchestrate all mappings and produce a GenerationPlan from a DiscoveryReport."""
    from sl2cw.data_sources import SOURCE_TO_TELEMETRY as _SOURCE_TO_TELEMETRY

    warnings: list[PlanWarning] = []

    # --- Source mappings (AWS sources only) ---
    # Custom sources are not supported for automatic IaC generation and are
    # skipped. We detect them by checking SOURCE_TO_TELEMETRY.
    source_mappings: list[SourceMapping] = []
    skipped_custom_sources: list[str] = []
    for s in report.sources:
        if s.source_name in _SOURCE_TO_TELEMETRY:
            source_mappings.append(map_source(s))
        else:
            skipped_custom_sources.append(f"{s.source_name} (account={s.account_id}, region={s.region})")

    if skipped_custom_sources:
        warnings.append(
            PlanWarning(
                category="custom_source",
                message=(
                    f"The following source(s) have no telemetry mapping and were skipped during "
                    f"IaC generation. These are likely custom log sources that require manual "
                    f"configuration: {', '.join(skipped_custom_sources)}"
                ),
                affected_resource=None,
            )
        )

    # --- Retention mappings (one per data lake region) ---
    retention_mappings: list[RetentionMapping] = []
    for lake in report.data_lakes:
        rm = map_retention(lake.lifecycle.expiration_days)
        retention_mappings.append(rm)
        if rm.was_capped:
            warnings.append(
                PlanWarning(
                    category="retention_cap",
                    message=rm.warning or "Retention capped at 3653 days (CW Logs maximum)",
                    affected_resource=lake.region,
                )
            )

    # --- Encryption mappings (one per data lake region) ---
    encryption_mappings = [map_encryption(lake.encryption) for lake in report.data_lakes]

    # --- Subscriber mappings ---
    # Build a set of log group names per subscriber based on its source_types.
    # Custom sources (those not in _SOURCE_LOG_GROUP) are excluded — they don't
    # have real CW log groups and would produce invalid subscription filters.
    # Sources that are configured in the subscriber but NOT active in Security Lake
    # (i.e., not present in report.sources) are also excluded — template 01/02
    # won't create those log groups, so subscription filters would reference
    # non-existent log groups.
    active_source_names = {s.source_name.upper() for s in report.sources}
    subscriber_mappings: list[SubscriberMapping] = []
    skipped_custom_subscriber_sources: list[str] = []
    skipped_disabled_subscriber_sources: list[str] = []
    for sub in report.subscribers:
        log_groups: list[str] = []
        for st in sub.source_types:
            lg = _SOURCE_LOG_GROUP.get(st.upper())
            if lg is None:
                skipped_custom_subscriber_sources.append(
                    f"{st} (subscriber={sub.subscriber_name})"
                )
                continue
            # Check if this source is actually active in Security Lake
            if st.upper() not in active_source_names:
                skipped_disabled_subscriber_sources.append(
                    f"{st} (subscriber={sub.subscriber_name})"
                )
                continue
            log_groups.append(lg)
        # Deduplicate while preserving order (multiple SL sources can map to the same log group)
        log_groups = list(dict.fromkeys(log_groups))
        subscriber_mappings.append(map_subscriber(sub, log_groups))

    if skipped_custom_subscriber_sources:
        warnings.append(
            PlanWarning(
                category="custom_source",
                message=(
                    f"The following subscriber source type(s) have no CloudWatch log group mapping "
                    f"and were excluded from subscription filters: "
                    f"{', '.join(skipped_custom_subscriber_sources)}"
                ),
                affected_resource=None,
            )
        )

    if skipped_disabled_subscriber_sources:
        warnings.append(
            PlanWarning(
                category="disabled_source",
                message=(
                    f"The following subscriber source type(s) are configured in the subscriber "
                    f"but not currently active in Security Lake. They were excluded from "
                    f"subscription filters because the corresponding log groups will not exist "
                    f"in CloudWatch: {', '.join(skipped_disabled_subscriber_sources)}"
                ),
                affected_resource=None,
            )
        )

    # --- Subscription filter limit check ---
    # CloudWatch Logs hard limit is 2 subscription filters per log group
    # (cannot be increased). If multiple subscribers target the same log
    # group, we may exceed this limit.
    CW_SUBSCRIPTION_FILTER_LIMIT = 2
    kinesis_subs = [
        sm for sm in subscriber_mappings
        if sm.delivery_mechanism in ("KINESIS_STREAMS", "KINESIS_FIREHOSE")
    ]
    log_group_filter_count: dict[str, list[str]] = {}  # log_group -> list of subscriber names
    for sm in kinesis_subs:
        for lg in sm.source_log_groups:
            log_group_filter_count.setdefault(lg, []).append(sm.subscriber_name)

    for lg, sub_names in log_group_filter_count.items():
        if len(sub_names) > CW_SUBSCRIPTION_FILTER_LIMIT:
            warnings.append(
                PlanWarning(
                    category="subscription_filter_limit",
                    message=(
                        f"Log group '{lg}' would have {len(sub_names)} subscription filters "
                        f"(subscribers: {', '.join(sub_names)}), which exceeds the CloudWatch Logs "
                        f"hard limit of {CW_SUBSCRIPTION_FILTER_LIMIT} per log group. "
                        f"Consolidate subscribers behind a shared Kinesis stream with fan-out, "
                        f"or use an account-level subscription filter to deliver to a single stream."
                    ),
                    affected_resource=lg,
                )
            )

    # --- Unsupported region warnings ---
    for region in report.unsupported_regions:
        warnings.append(
            PlanWarning(
                category="unsupported_region",
                message=(
                    f"Region '{region}' is used by Security Lake but is not supported "
                    "by CloudWatch Logs cross-account centralization. "
                    "Resources in this region cannot be centralized."
                ),
                affected_resource=region,
            )
        )

    # Also check data lake regions not in the supported list
    for lake in report.data_lakes:
        if lake.region not in CW_CENTRALIZATION_REGIONS and lake.region not in report.unsupported_regions:
            warnings.append(
                PlanWarning(
                    category="unsupported_region",
                    message=(
                        f"Region '{lake.region}' is used by Security Lake but is not supported "
                        "by CloudWatch Logs cross-account centralization."
                    ),
                    affected_resource=lake.region,
                )
            )

    # --- Partial discovery warnings ---
    # Check for critical discovery failures that could lead to incomplete output.
    # These are surfaced as high-severity warnings so the user doesn't accidentally
    # proceed with output that drops subscribers or sources.
    _CRITICAL_API_CALLS = {
        "securitylake:ListLogSources",
        "securitylake:ListSubscribers",
    }
    for dw in report.warnings:
        if dw.severity == "error":
            is_critical = dw.api_call in _CRITICAL_API_CALLS
            if is_critical:
                warnings.append(
                    PlanWarning(
                        category="incomplete_discovery",
                        message=(
                            f"CRITICAL: Discovery failed to load '{dw.api_call}': {dw.message}. "
                            f"The generated IaC may be missing sources or subscribers. "
                            f"Deploying this output could result in data loss. "
                            f"Resolve the access issue and re-run discovery before proceeding."
                        ),
                        affected_resource=dw.api_call,
                    )
                )
            else:
                warnings.append(
                    PlanWarning(
                        category="partial_discovery",
                        message=f"Discovery API call '{dw.api_call}' failed: {dw.message}",
                        affected_resource=dw.api_call,
                    )
                )

    return GenerationPlan(
        generated_at=datetime.now(timezone.utc).isoformat(),
        options=options,
        source_mappings=source_mappings,
        retention_mappings=retention_mappings,
        encryption_mappings=encryption_mappings,
        subscriber_mappings=subscriber_mappings,
        warnings=warnings,
        prerequisites=_build_prerequisites(),
    )
