import { useEffect, useState } from 'react'
import { useWizard } from '../context/WizardContext'
import { apiFetch, getSessionToken } from '../api'
import type { IaCFileMetadata, GenerationPlan, DiscoveryReport } from '../types'

// ── Sub-components ────────────────────────────────────────────────────────────

function PackageContents({
  files,
  iacFormat,
  ocsfEnabled,
  ocsfEnabledCount,
}: {
  files: IaCFileMetadata[]
  iacFormat: string
  ocsfEnabled: boolean
  ocsfEnabledCount: number
}) {
  const sorted = [...files].sort((a, b) => a.deployment_order - b.deployment_order)

  const formatLabel: Record<string, string> = {
    cloudformation: 'CloudFormation (YAML)',
    cdk: 'CDK (TypeScript)',
    terraform: 'Terraform (HCL)',
  }

  return (
    <div className="aws-card-elevated p-5 mb-6">
      <h2 className="text-sm font-semibold text-aws-ink mb-4">Package Contents</h2>

      {/* Metadata badges */}
      <div className="flex flex-wrap gap-3 mb-4">
        <span className="aws-badge bg-purple-50 border border-purple-100 text-aws-purple">
          <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
          </svg>
          {formatLabel[iacFormat] ?? iacFormat}
        </span>
        <span
          className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-medium border ${
            ocsfEnabled
              ? 'bg-green-50 border-green-200 text-green-700'
              : 'bg-gray-50 border-gray-200 text-gray-500'
          }`}
        >
          <span
            className={`w-2 h-2 rounded-full ${ocsfEnabled ? 'bg-green-500' : 'bg-gray-400'}`}
          />
          OCSF {ocsfEnabled ? `Enabled (${ocsfEnabledCount} source${ocsfEnabledCount !== 1 ? 's' : ''})` : 'Disabled'}
        </span>
      </div>

      {/* Always-present files */}
      <div className="mb-3">
        <p className="text-xs font-medium text-gray-500 uppercase tracking-wide mb-2">
          Always included
        </p>
        <ul className="space-y-1">
          {['README.md', 'discovery-report.json', 'plan.json'].map((f) => (
            <li key={f} className="flex items-center gap-2 text-sm font-mono text-gray-700">
              <svg className="w-3.5 h-3.5 text-gray-400 flex-shrink-0" fill="currentColor" viewBox="0 0 20 20">
                <path fillRule="evenodd" d="M4 4a2 2 0 012-2h4.586A2 2 0 0112 2.586L15.414 6A2 2 0 0116 7.414V16a2 2 0 01-2 2H6a2 2 0 01-2-2V4z" clipRule="evenodd" />
              </svg>
              {f}
            </li>
          ))}
        </ul>
      </div>

      {/* IaC files */}
      {sorted.length > 0 && (
        <div>
          <p className="text-xs font-medium text-gray-500 uppercase tracking-wide mb-2">
            IaC files ({sorted.length})
          </p>
          <ul className="space-y-1">
            {sorted.map((f) => (
              <li key={f.filename} className="flex items-center gap-2 text-sm font-mono text-gray-700">
                <span className="w-5 h-5 flex items-center justify-center bg-blue-100 text-blue-700 text-xs font-bold rounded flex-shrink-0">
                  {f.deployment_order}
                </span>
                {f.filename}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

function FilenameDisplay({ filename }: { filename: string }) {
  return (
    <div className="bg-gray-50 border border-gray-200 rounded-lg px-4 py-3 mb-6 flex items-center gap-3">
      <svg className="w-5 h-5 text-gray-400 flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4" />
      </svg>
      <div>
        <p className="text-xs text-gray-500 mb-0.5">Output filename</p>
        <p className="text-sm font-mono text-gray-800">{filename}</p>
      </div>
    </div>
  )
}

// ── Export Summary ─────────────────────────────────────────────────────────────

function CheckIcon() {
  return (
    <svg className="w-4 h-4 text-green-500 flex-shrink-0" fill="currentColor" viewBox="0 0 20 20">
      <path fillRule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zm3.707-9.293a1 1 0 00-1.414-1.414L9 10.586 7.707 9.293a1 1 0 00-1.414 1.414l2 2a1 1 0 001.414 0l4-4z" clipRule="evenodd" />
    </svg>
  )
}

function SkipIcon() {
  return (
    <svg className="w-4 h-4 text-gray-400 flex-shrink-0" fill="currentColor" viewBox="0 0 20 20">
      <path fillRule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zM8.707 7.293a1 1 0 00-1.414 1.414L8.586 10l-1.293 1.293a1 1 0 101.414 1.414L10 11.414l1.293 1.293a1 1 0 001.414-1.414L11.414 10l1.293-1.293a1 1 0 00-1.414-1.414L10 8.586 8.707 7.293z" clipRule="evenodd" />
    </svg>
  )
}

function ExportSummary({
  plan,
  report,
  iacFiles,
}: {
  plan: GenerationPlan
  report: DiscoveryReport | null
  iacFiles: IaCFileMetadata[]
}) {
  // Determine what was exported vs skipped
  const hasOcsf = Object.values(plan.options.ocsf_per_source).some(v => v != null)
  const hasS3Tables = plan.subscriber_mappings.some(s => s.delivery_mechanism === 'S3_TABLES')
  const hasKinesisSubs = plan.subscriber_mappings.some(
    s => s.delivery_mechanism === 'KINESIS_STREAMS' || s.delivery_mechanism === 'KINESIS_FIREHOSE'
  )

  const exported = [
    { name: 'Telemetry Enablement Rules', file: '01-telemetry-enablement', included: true },
    { name: 'Centralization Rules', file: '02-centralization-rules', included: true },
    { name: 'OCSF Transformers', file: '03-ocsf-transformers', included: hasOcsf },
    { name: 'S3 Tables & Query Access', file: '04-s3-tables-and-query-access', included: hasS3Tables },
    { name: 'Subscription Filters', file: '05-subscription-filters', included: hasKinesisSubs },
  ]

  // Identify sources that were discovered but skipped during IaC generation.
  // Sources with only a "service" key in telemetry_config are unmapped — the generator
  // skips them because they have no entry in SOURCE_TO_TELEMETRY.
  const mappedSources = plan.source_mappings.filter((s) => {
    const keys = Object.keys(s.telemetry_config)
    return keys.length > 1 || (keys.length === 1 && keys[0] !== 'service')
  })
  const skippedSources = plan.source_mappings.filter((s) => {
    const keys = Object.keys(s.telemetry_config)
    return keys.length === 1 && keys[0] === 'service'
  })
  // Deduplicate by source_name (same source can appear in multiple regions)
  const uniqueSkipped = [...new Map(skippedSources.map(s => [s.source_name, s])).values()]

  // Determine prerequisites
  const hasMultiAccount = (report?.org_accounts?.length ?? 0) > 1
  const hasLakeFormation = hasS3Tables
  const hasCrossRegion = new Set(plan.source_mappings.map(s => s.region)).size > 1
  const hasKms = plan.encryption_mappings.some(e => e.target_type === 'KMS')

  // File extension based on IaC format
  const ext = plan.options.iac_format === 'cdk' ? '.ts' : plan.options.iac_format === 'terraform' ? '.tf' : '.yaml'

  return (
    <div className="aws-card-elevated p-5 mb-6">
      {/* Header */}
      <div className="flex items-center gap-3 mb-5">
        <div className="w-8 h-8 rounded-lg bg-aws-gradient-card flex items-center justify-center">
          <svg className="w-4.5 h-4.5 text-aws-purple" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2m-6 9l2 2 4-4" />
          </svg>
        </div>
        <div>
          <h2 className="text-sm font-semibold text-aws-ink">Export Summary</h2>
          <p className="text-xs text-gray-500">Review what's included and what's needed before deployment</p>
        </div>
      </div>

      {/* ── What Was Exported ── */}
      <div className="mb-5">
        <h3 className="text-xs font-semibold text-gray-500 uppercase tracking-wider mb-3 flex items-center gap-2">
          <span className="w-1.5 h-1.5 rounded-full bg-aws-purple" />
          Generated IaC Templates
        </h3>
        <div className="grid gap-2">
          {exported.map((item) => (
            <div
              key={item.file}
              className={`flex items-center gap-3 px-3 py-2 rounded-lg border ${
                item.included
                  ? 'bg-green-50/50 border-green-100'
                  : 'bg-gray-50 border-gray-100'
              }`}
            >
              {item.included ? <CheckIcon /> : <SkipIcon />}
              <span className={`text-sm ${item.included ? 'text-gray-800' : 'text-gray-400'}`}>
                {item.name}
              </span>
              {!item.included && (
                <span className="ml-auto text-xs text-gray-400 italic">Not applicable</span>
              )}
            </div>
          ))}
        </div>
      </div>

      {/* ── Skipped / Unmapped Sources ── */}
      {uniqueSkipped.length > 0 && (
        <div className="mb-5">
          <h3 className="text-xs font-semibold text-gray-500 uppercase tracking-wider mb-3 flex items-center gap-2">
            <span className="w-1.5 h-1.5 rounded-full bg-amber-400" />
            Sources Not Exported
          </h3>
          <div className="bg-orange-50/40 border border-orange-100 rounded-xl p-4">
            <p className="text-xs text-gray-500 mb-3">
              The following Security Lake sources were discovered but have no CloudWatch telemetry mapping.
              They were excluded from the generated IaC templates.
            </p>
            <div className="grid gap-1.5">
              {uniqueSkipped.map((s) => (
                <div
                  key={s.source_name}
                  className="flex items-center gap-3 px-3 py-2 rounded-lg bg-orange-50/60 border border-orange-100/60"
                >
                  <svg className="w-4 h-4 text-orange-400 flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-2.5L13.732 4c-.77-.833-1.964-.833-2.732 0L4.082 16.5c-.77.833.192 2.5 1.732 2.5z" />
                  </svg>
                  <div className="flex-1 min-w-0">
                    <span className="text-sm font-medium text-gray-700">{s.source_name}</span>
                    <span className="text-xs text-gray-400 ml-2">({s.region})</span>
                  </div>
                  <span className="text-[10px] font-mono text-orange-500 bg-orange-100/60 px-2 py-0.5 rounded">
                    No CW mapping
                  </span>
                </div>
              ))}
            </div>
            {plan.options.custom_source_mapping && Object.keys(plan.options.custom_source_mapping).length > 0 && (
              <p className="text-xs text-gray-500 mt-3 pt-2 border-t border-orange-100/60">
                💡 Custom source mappings configured: {Object.keys(plan.options.custom_source_mapping).join(', ')}
              </p>
            )}
          </div>
        </div>
      )}

      {/* ── Deployment Stats ── */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 mb-5">
        <div className="bg-purple-50/60 rounded-xl px-3 py-2.5 text-center border border-purple-100/60">
          <p className="text-lg font-bold text-aws-purple">
            {mappedSources.length}
            {uniqueSkipped.length > 0 && (
              <span className="text-xs font-normal text-gray-400">/{plan.source_mappings.length}</span>
            )}
          </p>
          <p className="text-[10px] font-medium text-gray-500 uppercase tracking-wide">
            {uniqueSkipped.length > 0 ? 'Mapped Sources' : 'Sources'}
          </p>
        </div>
        <div className="bg-blue-50/60 rounded-xl px-3 py-2.5 text-center border border-blue-100/60">
          <p className="text-lg font-bold text-aws-blue">{new Set(plan.source_mappings.map(s => s.region)).size}</p>
          <p className="text-[10px] font-medium text-gray-500 uppercase tracking-wide">Regions</p>
        </div>
        <div className="bg-teal-50/60 rounded-xl px-3 py-2.5 text-center border border-teal-100/60">
          <p className="text-lg font-bold text-aws-teal">{plan.subscriber_mappings.length}</p>
          <p className="text-[10px] font-medium text-gray-500 uppercase tracking-wide">Subscribers</p>
        </div>
        <div className="bg-orange-50/60 rounded-xl px-3 py-2.5 text-center border border-orange-100/60">
          <p className="text-lg font-bold text-aws-orange">{iacFiles.length}</p>
          <p className="text-[10px] font-medium text-gray-500 uppercase tracking-wide">IaC Files</p>
        </div>
      </div>

      {/* ── Prerequisites ── */}
      <div>
        <h3 className="text-xs font-semibold text-gray-500 uppercase tracking-wider mb-3 flex items-center gap-2">
          <span className="w-1.5 h-1.5 rounded-full bg-amber-400" />
          Prerequisites Before Deployment
        </h3>
        <div className="bg-amber-50/40 border border-amber-100 rounded-xl p-4 space-y-0.5">
          {/* Ordered header */}
          <p className="text-[10px] text-gray-400 uppercase tracking-widest mb-3 font-medium">
            Complete in order before deploying IaC
          </p>

          {(() => {
            let nextStep = 1;

            const discoveryStep = nextStep++;
            const delegatedAdminStep = hasMultiAccount ? nextStep++ : null;
            const trustedAccessStep = nextStep++;
            const s3TablesStep = hasLakeFormation ? nextStep++ : null;
            const kinesisStep = hasKinesisSubs ? nextStep++ : null;
            const kmsStep = hasKms ? nextStep++ : null;

            return (
              <>
                {/* Step: Resource Discovery — required before telemetry rules */}
                <PrereqStep
                  step={discoveryStep}
                  title="Enable CloudWatch Resource Discovery"
                  description="CloudWatch must discover your AWS resources before telemetry enablement rules can evaluate compliance. Enable via CloudWatch console → Ingestion → Data Source → Enable Resource Discovery."
                  blockedBy={`01-telemetry-enablement${ext}`}
                  required
                />

                {/* Step: Delegated Admin — required before org-level rules */}
                {delegatedAdminStep != null && (
                  <PrereqStep
                    step={delegatedAdminStep}
                    title="Register Delegated Administrator"
                    description="Register this account as the delegated administrator for CloudWatch in AWS Organizations. Required before deploying org-level telemetry rules and centralization rules. Both source and destination accounts must belong to the organization."
                    blockedBy={`01-telemetry-enablement${ext}, 02-centralization-rules${ext}`}
                    required
                  />
                )}

                {/* Step: Trusted Access — required before centralization */}
                <PrereqStep
                  step={trustedAccessStep}
                  title="Enable AWS Organizations Trusted Access"
                  description="Trusted access must be enabled between AWS Organizations and CloudWatch. This creates the AWSServiceRoleForObservabilityAdmin service-linked role in all member accounts. Required before centralization rules can replicate log data across accounts."
                  blockedBy={`02-centralization-rules${ext}`}
                  required={hasCrossRegion || hasMultiAccount}
                  conditional={!hasCrossRegion && !hasMultiAccount}
                />

                {/* Step: S3 Tables — required before S3 Tables IaC */}
                {s3TablesStep != null && (
                  <PrereqStep
                    step={s3TablesStep}
                    title="Enable S3 Tables Integration + Lake Formation v4"
                    description="For LAKEFORMATION subscribers: (1) AWS Lake Formation permission version 4 or higher must be enabled in the destination account (Settings → Permission version). (2) The 'logs' database in s3tablescatalog/aws-cloudwatch is created only after log data flows through the S3 Tables Integration (template 02). Wait until data has been ingested — verify by running 'SHOW DATABASES IN s3tablescatalog/aws-cloudwatch' in Athena — before deploying template 04."
                    blockedBy={`04-s3-tables-and-query-access${ext}`}
                    required
                  />
                )}

                {/* Step: Subscription filter prerequisites */}
                {kinesisStep != null && (
                  <PrereqStep
                    step={kinesisStep}
                    title="Create Kinesis Streams + IAM Roles for Subscribers"
                    description="Each subscriber in template 05 requires a pre-created Kinesis Data Stream (or Firehose) and an IAM role that CloudWatch Logs assumes to put records. The role must trust logs.amazonaws.com with aws:SourceAccount condition and grant kinesis:PutRecord/PutRecords on the stream ARN. These are not generated by sl2cw — they depend on subscriber-owned infrastructure."
                    blockedBy={`05-subscription-filters${ext}`}
                    required
                  />
                )}

                {/* Step: KMS — required before centralization with CMK */}
                {kmsStep != null && (
                  <PrereqStep
                    step={kmsStep}
                    title="Configure KMS Key Policy"
                    description="Add the tag LogsManaged=true to your customer-managed KMS key and grant CloudWatch Logs kms:Encrypt and kms:Decrypt permissions. Required for centralization to deliver logs to KMS-encrypted destination log groups."
                    blockedBy={`02-centralization-rules${ext}`}
                    required
                  />
                )}
              </>
            );
          })()}

          {/* Warnings from plan */}
          {plan.warnings.length > 0 && (
            <div className="pt-2 border-t border-amber-200/60">
              <p className="text-xs font-medium text-amber-700 mb-2">
                ⚠️ {plan.warnings.length} warning{plan.warnings.length !== 1 ? 's' : ''} from generation plan
              </p>
              <ul className="space-y-1">
                {plan.warnings.slice(0, 3).map((w, i) => (
                  <li key={i} className="text-xs text-amber-600 flex items-start gap-2">
                    <span className="mt-0.5">•</span>
                    <span>{w.message}</span>
                  </li>
                ))}
                {plan.warnings.length > 3 && (
                  <li className="text-xs text-amber-500 italic pl-4">
                    + {plan.warnings.length - 3} more (see plan.json)
                  </li>
                )}
              </ul>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

function PrereqStep({
  step,
  title,
  description,
  blockedBy,
  required = false,
  conditional = false,
}: {
  step: number
  title: string
  description: string
  blockedBy: string
  required?: boolean
  conditional?: boolean
}) {
  return (
    <div className="flex items-start gap-3 py-2.5 border-b border-amber-100/60 last:border-b-0">
      {/* Step number */}
      <span className={`w-6 h-6 flex items-center justify-center rounded-full text-xs font-bold flex-shrink-0 ${
        required
          ? 'bg-amber-200 text-amber-800'
          : 'bg-gray-100 text-gray-400'
      }`}>
        {step}
      </span>
      <div className="flex-1 min-w-0">
        <div className="flex items-center gap-2 flex-wrap">
          <p className="text-sm font-medium text-gray-800">{title}</p>
          {required && (
            <span className="px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide bg-amber-100 text-amber-700 rounded">
              Required
            </span>
          )}
          {conditional && (
            <span className="px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide bg-gray-100 text-gray-500 rounded">
              If multi-account
            </span>
          )}
        </div>
        <p className="text-xs text-gray-500 mt-0.5 leading-relaxed">{description}</p>
        <p className="text-[10px] text-amber-600 mt-1 font-mono flex items-center gap-1">
          <svg className="w-3 h-3" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z" />
          </svg>
          Blocks: {blockedBy}
        </p>
      </div>
    </div>
  )
}

// ── Main component ────────────────────────────────────────────────────────────

export default function ExportStep() {
  const { state, dispatch } = useWizard()
  const plan = state.plan
  const iacFiles = state.iacFiles

  const [loading, setLoading] = useState(false)
  const [generateError, setGenerateError] = useState<string | null>(null)
  const [downloadError, setDownloadError] = useState<string | null>(null)
  const [downloading, setDownloading] = useState(false)

  // Derive display values from plan
  const iacFormat = plan?.options.iac_format ?? 'cloudformation'
  const ocsfEnabledCount = Object.values(plan?.options.ocsf_per_source ?? {}).filter(v => v != null).length
  const ocsfEnabled = ocsfEnabledCount > 0

  // Expected filename pattern
  const timestamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19)
  const expectedFilename = `sl2cw-output-${timestamp}.zip`

  // On mount: call POST /api/generate to get IaC file list
  useEffect(() => {
    if (!plan) return
    if (iacFiles.length > 0) return // already loaded

    let cancelled = false
    setLoading(true)
    setGenerateError(null)

    apiFetch('/api/generate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(plan),  // POST /api/generate expects a GenerationPlan directly
    })
      .then((res) => {
        if (!res.ok) {
          return res.json().then((body) => {
            // FastAPI validation errors return detail as an array of objects
            const detail = body?.detail
            if (Array.isArray(detail)) {
              throw new Error(detail.map((d: { msg?: string; loc?: string[] }) =>
                `${d.loc?.join('.') ?? 'field'}: ${d.msg ?? JSON.stringify(d)}`
              ).join('; '))
            }
            throw new Error(typeof detail === 'string' ? detail : `HTTP ${res.status}`)
          })
        }
        return res.json() as Promise<IaCFileMetadata[]>
      })
      .then((files) => {
        if (!cancelled) {
          dispatch({ type: 'SET_IAC_FILES', payload: files })
        }
      })
      .catch((err: Error) => {
        if (!cancelled) setGenerateError(err.message)
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [plan, state.report, iacFiles.length, dispatch])

  async function handleDownload() {
    setDownloadError(null)
    setDownloading(true)

    try {
      const token = await getSessionToken()
      const res = await fetch(`/api/export?token=${encodeURIComponent(token)}`)
      if (!res.ok) {
        let msg = `HTTP ${res.status}`
        try {
          const body = await res.json()
          const detail = body?.detail
          if (Array.isArray(detail)) {
            msg = detail.map((d: { msg?: string }) => d.msg ?? JSON.stringify(d)).join('; ')
          } else {
            msg = typeof detail === 'string' ? detail : msg
          }
        } catch (_e) { /* ignore parse error */ }
        throw new Error(msg)
      }

      const blob = await res.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = expectedFilename
      document.body.appendChild(a)
      a.click()
      document.body.removeChild(a)
      URL.revokeObjectURL(url)
    } catch (err) {
      setDownloadError((err as Error).message)
    } finally {
      setDownloading(false)
    }
  }

  if (!plan) {
    return (
      <div className="text-sm text-red-600">
        No generation plan found. Please complete the Plan step first.
      </div>
    )
  }

  return (
    <div>
      {/* Loading IaC file list */}
      {loading && (
        <div className="flex items-center gap-2 text-sm text-blue-600 mb-6">
          <svg className="animate-spin w-4 h-4" fill="none" viewBox="0 0 24 24">
            <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
            <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
          </svg>
          Generating IaC files…
        </div>
      )}

      {/* Generate error */}
      {generateError && (
        <div className="bg-red-50 border border-red-200 rounded-lg p-4 mb-6 text-sm text-red-700">
          <span className="font-medium">Generation error:</span> {generateError}
        </div>
      )}

      {/* Package contents */}
      {!loading && (
        <PackageContents
          files={iacFiles}
          iacFormat={iacFormat}
          ocsfEnabled={ocsfEnabled}
          ocsfEnabledCount={ocsfEnabledCount}
        />
      )}

      {/* Export summary with prerequisites */}
      {!loading && plan && (
        <ExportSummary
          plan={plan}
          report={state.report}
          iacFiles={iacFiles}
        />
      )}

      {/* Filename display */}
      <FilenameDisplay filename={expectedFilename} />

      {/* Download error */}
      {downloadError && (
        <div className="bg-red-50 border border-red-200 rounded-lg p-4 mb-4 flex items-start gap-3">
          <svg className="w-4 h-4 text-red-500 flex-shrink-0 mt-0.5" fill="currentColor" viewBox="0 0 20 20">
            <path fillRule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-7 4a1 1 0 11-2 0 1 1 0 012 0zm-1-9a1 1 0 00-1 1v4a1 1 0 102 0V6a1 1 0 00-1-1z" clipRule="evenodd" />
          </svg>
          <div className="flex-1">
            <p className="text-sm text-red-700">
              <span className="font-medium">Download failed:</span> {downloadError}
            </p>
            <button
              onClick={handleDownload}
              className="mt-2 text-xs font-medium text-red-700 underline hover:text-red-900"
            >
              Retry download
            </button>
          </div>
        </div>
      )}

      {/* Download button */}
      <div className="flex items-center gap-4">
        <button
          onClick={handleDownload}
          disabled={downloading || loading}
          className="aws-btn-success disabled:opacity-50 disabled:cursor-not-allowed"
        >
          {downloading ? (
            <>
              <svg className="animate-spin w-4 h-4" fill="none" viewBox="0 0 24 24">
                <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
              </svg>
              Downloading…
            </>
          ) : (
            <>
              <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4" />
              </svg>
              Download ZIP
            </>
          )}
        </button>

        <button
          onClick={() => dispatch({ type: 'RESET' })}
          className="text-sm text-gray-500 hover:text-gray-700 underline"
        >
          Start over
        </button>
      </div>
    </div>
  )
}
