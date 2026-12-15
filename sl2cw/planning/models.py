"""Pydantic v2 models for planning: GenerationPlan and sub-models."""

from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, field_validator


class IaCFormat(str, Enum):
    CLOUDFORMATION = "cloudformation"
    CDK = "cdk"
    TERRAFORM = "terraform"


class OCSFVersion(str, Enum):
    V1_5 = "v1.5"


class RetentionMapping(BaseModel):
    original_days: Optional[int] = None   # None = no expiration in SL
    mapped_days: Optional[int] = None     # None = Never Expire in CW
    was_capped: bool = False
    warning: Optional[str] = None


class EncryptionMapping(BaseModel):
    source_type: str                       # "S3_MANAGED_KEY" | "SSE_KMS"
    source_kms_arn: Optional[str] = None
    target_type: str                       # "AES256" | "KMS"
    target_kms_arn: Optional[str] = None   # same ARN as source for CMK
    logs_managed_tag: bool = False


class SourceMapping(BaseModel):
    source_name: str
    source_version: str
    account_id: str
    region: str
    log_group_name: str
    telemetry_config: dict                 # format-agnostic config blob
    centralization_rule: dict


class SubscriberMapping(BaseModel):
    subscriber_id: str
    subscriber_name: str
    subscriber_description: Optional[str] = None
    principal: str
    access_type: str
    delivery_mechanism: str               # "KINESIS_STREAMS" | "KINESIS_FIREHOSE" | "S3_TABLES"
    source_log_groups: list[str]


class TelemetryRegionScope(str, Enum):
    ALL_REGIONS = "all_regions"
    SELECTED_REGIONS = "selected_regions"


class PlanOptions(BaseModel):
    iac_format: IaCFormat = IaCFormat.CLOUDFORMATION
    ocsf_version: Optional[OCSFVersion] = None   # Global default; overridden per-source
    region_override: Optional[str] = None
    destination_account_id: Optional[str] = None  # centralization destination account
    destination_region: Optional[str] = None       # centralization destination region
    ocsf_per_source: dict[str, Optional[str]] = {}  # source_name -> ocsf version string or None
    telemetry_region_scope: TelemetryRegionScope = TelemetryRegionScope.ALL_REGIONS
    telemetry_selected_regions: list[str] = []     # used when scope is SELECTED_REGIONS
    custom_source_mapping: dict[str, str] = {}     # SL custom source name -> CW pipeline source connector
    # Optional organizational scope for telemetry and centralization rules, in the
    # ObservabilityAdmin scope syntax, e.g. "AccountId = '123456789012'". When unset,
    # telemetry rules apply to the whole organization and centralization rules use '*'.
    scope: Optional[str] = None

    @field_validator("scope")
    @classmethod
    def _validate_scope(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        value = value.strip()
        if not value:
            return None
        if len(value) > 512:
            raise ValueError("scope must be 512 characters or fewer")
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError("scope must not contain control characters")
        return value


class PlanWarning(BaseModel):
    category: str                         # "retention_cap" | "unsupported_region" | "partial_discovery"
    message: str
    affected_resource: Optional[str] = None


class GenerationPlan(BaseModel):
    generated_at: str                     # ISO 8601
    options: PlanOptions
    source_mappings: list[SourceMapping]
    retention_mappings: list[RetentionMapping]
    encryption_mappings: list[EncryptionMapping]
    subscriber_mappings: list[SubscriberMapping]
    warnings: list[PlanWarning] = []
    prerequisites: list[str] = []        # human-readable checklist items


class IaCFile(BaseModel):
    filename: str                         # e.g. "01-prerequisites.yaml"
    content: str                          # raw file content
    deployment_order: int                 # 1–7
