"""Pydantic v2 models for discovery: DiscoveryReport and sub-models."""

from pydantic import BaseModel
from typing import Optional
from enum import Enum


class EncryptionType(str, Enum):
    S3_MANAGED_KEY = "S3_MANAGED_KEY"
    SSE_KMS = "SSE_KMS"


class EncryptionConfig(BaseModel):
    type: EncryptionType
    kms_key_arn: Optional[str] = None


class LifecycleConfig(BaseModel):
    expiration_days: Optional[int] = None  # None = never expire


class ReplicationConfig(BaseModel):
    regions: list[str] = []
    role_arn: Optional[str] = None


class DataLakeRegion(BaseModel):
    region: str
    s3_bucket_arn: str
    encryption: EncryptionConfig
    lifecycle: LifecycleConfig
    replication: ReplicationConfig


class SourceStatus(str, Enum):
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"


class DataLakeSource(BaseModel):
    source_name: str          # e.g. "ROUTE53", "VPC_FLOW"
    source_version: str       # e.g. "2.0"
    account_id: str
    region: str
    status: SourceStatus


class SubscriberAccessType(str, Enum):
    S3 = "S3"
    LAKEFORMATION = "LAKEFORMATION"


class Subscriber(BaseModel):
    subscriber_id: str
    subscriber_name: str
    subscriber_description: Optional[str] = None
    principal: str            # account ID or IAM role ARN
    access_type: SubscriberAccessType
    source_types: list[str]
    region: str


class OrgUnit(BaseModel):
    id: str
    name: str
    parent_id: Optional[str] = None


class OrgAccount(BaseModel):
    account_id: str
    name: str
    email: str
    ou_id: Optional[str] = None


class DiscoveryWarning(BaseModel):
    api_call: str
    message: str
    severity: str             # "warning" | "error"


class DiscoveryReport(BaseModel):
    generated_at: str         # ISO 8601
    account_id: str
    identity_arn: str
    region: str
    data_lakes: list[DataLakeRegion]
    sources: list[DataLakeSource]
    subscribers: list[Subscriber]
    org_accounts: list[OrgAccount]
    org_units: list[OrgUnit]
    warnings: list[DiscoveryWarning] = []
    unsupported_regions: list[str] = []   # regions not supported by CW centralization
