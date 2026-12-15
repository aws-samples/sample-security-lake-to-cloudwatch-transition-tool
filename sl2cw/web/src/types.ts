// TypeScript interfaces mirroring the Python Pydantic models

// ── Discovery models ──────────────────────────────────────────────────────────

export type EncryptionType = 'S3_MANAGED_KEY' | 'SSE_KMS'

export interface EncryptionConfig {
  type: EncryptionType
  kms_key_arn: string | null
}

export interface LifecycleConfig {
  expiration_days: number | null
}

export interface ReplicationConfig {
  regions: string[]
  role_arn: string | null
}

export interface DataLakeRegion {
  region: string
  s3_bucket_arn: string
  encryption: EncryptionConfig
  lifecycle: LifecycleConfig
  replication: ReplicationConfig
}

export type SourceStatus = 'ACTIVE' | 'INACTIVE'

export interface DataLakeSource {
  source_name: string
  source_version: string
  account_id: string
  region: string
  status: SourceStatus
}

export type SubscriberAccessType = 'S3' | 'LAKEFORMATION'

export interface Subscriber {
  subscriber_id: string
  subscriber_name: string
  subscriber_description: string | null
  principal: string
  access_type: SubscriberAccessType
  source_types: string[]
  region: string
}

export interface OrgUnit {
  id: string
  name: string
  parent_id: string | null
}

export interface OrgAccount {
  account_id: string
  name: string
  email: string
  ou_id: string | null
}

export interface DiscoveryWarning {
  api_call: string
  message: string
  severity: 'warning' | 'error'
}

export interface DiscoveryReport {
  generated_at: string
  account_id: string
  identity_arn: string
  region: string
  data_lakes: DataLakeRegion[]
  sources: DataLakeSource[]
  subscribers: Subscriber[]
  org_accounts: OrgAccount[]
  org_units: OrgUnit[]
  warnings: DiscoveryWarning[]
  unsupported_regions: string[]
}

// ── Planning models ───────────────────────────────────────────────────────────

export type IaCFormat = 'cloudformation' | 'cdk' | 'terraform'

export type OCSFVersion = 'v1.5'

export interface RetentionMapping {
  original_days: number | null
  mapped_days: number | null
  was_capped: boolean
  warning: string | null
}

export interface EncryptionMapping {
  source_type: string
  source_kms_arn: string | null
  target_type: string
  target_kms_arn: string | null
  logs_managed_tag: boolean
}

export interface SourceMapping {
  source_name: string
  source_version: string
  account_id: string
  region: string
  log_group_name: string
  telemetry_config: Record<string, unknown>
  centralization_rule: Record<string, unknown>
}

export interface SubscriberMapping {
  subscriber_id: string
  subscriber_name: string
  subscriber_description: string | null
  principal: string
  access_type: string
  delivery_mechanism: 'KINESIS_STREAMS' | 'KINESIS_FIREHOSE' | 'S3_TABLES'
  source_log_groups: string[]
}

export type TelemetryRegionScope = 'all_regions' | 'selected_regions'

export interface PlanOptions {
  iac_format: IaCFormat
  ocsf_version: OCSFVersion | null
  region_override: string | null
  destination_account_id: string | null
  destination_region: string | null
  ocsf_per_source: Record<string, string | null>  // source_name -> ocsf version or null
  telemetry_region_scope: TelemetryRegionScope
  telemetry_selected_regions: string[]
  custom_source_mapping: Record<string, string>  // SL custom source name -> CW pipeline source connector
  scope?: string | null  // optional org scope for telemetry and centralization rules
}

export interface PlanWarning {
  category: string
  message: string
  affected_resource: string | null
}

export interface GenerationPlan {
  generated_at: string
  options: PlanOptions
  source_mappings: SourceMapping[]
  retention_mappings: RetentionMapping[]
  encryption_mappings: EncryptionMapping[]
  subscriber_mappings: SubscriberMapping[]
  warnings: PlanWarning[]
  prerequisites: string[]
}

export interface IaCFileMetadata {
  filename: string
  deployment_order: number
}

export interface IaCFile extends IaCFileMetadata {
  content: string
}

// ── Identity / credential ─────────────────────────────────────────────────────

export interface IdentityInfo {
  account_id: string
  arn: string
  region: string
}

// ── SSE event types ───────────────────────────────────────────────────────────

export interface DiscoveryProgressEvent {
  type: 'progress'
  step: string
  completed: number
  total: number
  status: 'ok' | 'error'
  message?: string
}

export interface DiscoveryCompleteEvent {
  type: 'complete'
  report: DiscoveryReport
}

export type DiscoveryEvent = DiscoveryProgressEvent | DiscoveryCompleteEvent
