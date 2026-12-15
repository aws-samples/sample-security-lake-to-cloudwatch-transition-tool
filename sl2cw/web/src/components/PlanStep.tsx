import { useEffect, useState } from 'react'
import { useWizard } from '../context/WizardContext'
import { apiFetch } from '../api'
import type { IaCFormat, GenerationPlan, TelemetryRegionScope } from '../types'

// ── Shared table styles ───────────────────────────────────────────────────────

const TH = 'px-3 py-2 text-left text-xs font-semibold text-gray-500 uppercase tracking-wider whitespace-nowrap'
const TD = 'px-3 py-2.5 text-sm align-top'

// ── Section header ────────────────────────────────────────────────────────────

function SectionHeader({ title, count, subtitle }: { title: string; count?: number; subtitle?: string }) {
  return (
    <div className="flex items-baseline gap-3 mb-3">
      <h3 className="text-base font-semibold text-aws-ink">{title}</h3>
      {count !== undefined && (
        <span className="text-xs font-medium text-aws-purple bg-purple-50 px-2 py-0.5 rounded-full">
          {count} {count === 1 ? 'entry' : 'entries'}
        </span>
      )}
      {subtitle && <span className="text-xs text-gray-400">{subtitle}</span>}
    </div>
  )
}

// ── Sources table ─────────────────────────────────────────────────────────────

// ── Update check banner ───────────────────────────────────────────────────────

interface UpdateCheckResult {
  success: boolean
  is_current: boolean
  new_data_sources: string[]
  new_resource_types: string[]
  new_catalog_entries: string[]
  error: string | null
}

function UpdateCheckBanner() {
  const [result, setResult] = useState<UpdateCheckResult | null>(null)
  const [loading, setLoading] = useState(false)
  const [dismissed, setDismissed] = useState(false)

  function runCheck() {
    setLoading(true)
    setDismissed(false)
    fetch('/api/check-updates')
      .then((res) => res.json() as Promise<UpdateCheckResult>)
      .then((data) => setResult(data))
      .catch(() => setResult({ success: false, is_current: true, new_data_sources: [], new_resource_types: [], new_catalog_entries: [], error: 'Network error' }))
      .finally(() => setLoading(false))
  }

  useEffect(() => { runCheck() }, [])

  // Always show the check button area
  return (
    <div className={`mb-6 rounded-xl border overflow-hidden ${
      result && result.success && ((result.new_data_sources?.length ?? 0) > 0 || (result.new_catalog_entries?.length ?? 0) > 0) && !dismissed
        ? 'border-blue-200 bg-blue-50'
        : 'border-gray-200 bg-gray-50'
    }`}>
      <div className="flex items-start gap-3 px-4 py-3">
        {/* Icon */}
        {result && result.success && ((result.new_data_sources?.length ?? 0) > 0 || (result.new_catalog_entries?.length ?? 0) > 0) && !dismissed ? (
          <svg className="w-5 h-5 text-blue-500 mt-0.5 flex-shrink-0" fill="currentColor" viewBox="0 0 20 20">
            <path fillRule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-7-4a1 1 0 11-2 0 1 1 0 012 0zM9 9a1 1 0 000 2v3a1 1 0 001 1h1a1 1 0 100-2v-3a1 1 0 00-1-1H9z" clipRule="evenodd" />
          </svg>
        ) : (
          <svg className="w-5 h-5 text-gray-400 mt-0.5 flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
          </svg>
        )}

        <div className="flex-1 min-w-0">
          {/* Loading state */}
          {loading && (
            <p className="text-sm text-gray-500 flex items-center gap-2">
              <svg className="animate-spin w-3.5 h-3.5" fill="none" viewBox="0 0 24 24">
                <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
              </svg>
              Checking AWS documentation for latest data sources…
            </p>
          )}

          {/* Up to date */}
          {!loading && result && result.success && result.is_current && (
            <p className="text-sm text-green-700 font-medium">✓ All data source mappings are up to date.</p>
          )}

          {/* Error */}
          {!loading && result && !result.success && (
            <p className="text-sm text-gray-500">{result.error || 'Could not check for updates.'}</p>
          )}

          {/* New sources found */}
          {!loading && result && result.success && ((result.new_data_sources?.length ?? 0) > 0 || (result.new_catalog_entries?.length ?? 0) > 0) && !dismissed && (
            <>
              <p className="text-sm font-medium text-blue-800">
                {result.new_data_sources.length} new data source{result.new_data_sources.length !== 1 ? 's' : ''} available in CloudWatch
              </p>
              <p className="text-xs text-blue-600 mt-0.5">
                AWS has added new telemetry enablement data sources not yet supported by this tool.
              </p>
              {result.new_data_sources.length > 0 && (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {result.new_data_sources.map((ds) => (
                    <span key={ds} className="inline-block bg-blue-100 text-blue-700 px-2 py-0.5 rounded text-xs font-medium">
                      {ds}
                    </span>
                  ))}
                </div>
              )}
              {result.new_catalog_entries && result.new_catalog_entries.length > 0 && (
                <div className="mt-2">
                  <p className="text-xs text-blue-500 mb-1">New CW Logs data source catalog entries:</p>
                  <div className="flex flex-wrap gap-1.5">
                    {result.new_catalog_entries.slice(0, 10).map((entry) => (
                      <span key={entry} className="inline-block bg-indigo-50 text-indigo-700 px-2 py-0.5 rounded text-xs font-mono">
                        {entry}
                      </span>
                    ))}
                    {result.new_catalog_entries.length > 10 && (
                      <span className="text-xs text-gray-400">+{result.new_catalog_entries.length - 10} more</span>
                    )}
                  </div>
                </div>
              )}
            </>
          )}
        </div>

        {/* Action buttons */}
        <div className="flex items-center gap-2 flex-shrink-0">
          {!loading && (
            <button
              onClick={runCheck}
              className="px-3 py-1.5 text-xs font-medium text-gray-600 bg-white border border-gray-300 rounded-lg hover:bg-gray-50 hover:border-gray-400 transition-all"
            >
              Check Now
            </button>
          )}
          {result && result.success && ((result.new_data_sources?.length ?? 0) > 0 || (result.new_catalog_entries?.length ?? 0) > 0) && !dismissed && (
            <button
              onClick={() => setDismissed(true)}
              className="text-blue-400 hover:text-blue-600 p-1"
              aria-label="Dismiss"
            >
              <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
              </svg>
            </button>
          )}
        </div>
      </div>
    </div>
  )
}

// Map Security Lake source names to their CloudWatch telemetry equivalents
// Fetched from backend at /api/data-sources — this static map is the fallback.
// Verified against AWS ObservabilityAdmin API Reference (May 2026):
// https://docs.aws.amazon.com/cloudwatch/latest/observabilityadmin/API_TelemetryRule.html
//
// Valid ResourceType values:
//   AWS::EC2::Instance | AWS::EC2::VPC | AWS::Lambda::Function | AWS::CloudTrail |
//   AWS::EKS::Cluster | AWS::WAFv2::WebACL | AWS::ElasticLoadBalancingV2::LoadBalancer |
//   AWS::Route53Resolver::ResolverEndpoint | AWS::BedrockAgentCore::Runtime |
//   AWS::BedrockAgentCore::Browser | AWS::BedrockAgentCore::CodeInterpreter
//
// Valid TelemetrySourceTypes:
//   VPC_FLOW_LOGS | ROUTE53_RESOLVER_QUERY_LOGS | EKS_AUDIT_LOGS |
//   EKS_AUTHENTICATOR_LOGS | EKS_CONTROLLER_MANAGER_LOGS | EKS_SCHEDULER_LOGS | EKS_API_LOGS
const CW_TELEMETRY_MAP: Record<string, { resourceType: string; telemetrySourceTypes: string[] }> = {
  VPC_FLOW:        { resourceType: 'AWS::EC2::VPC',                             telemetrySourceTypes: ['VPC_FLOW_LOGS'] },
  ROUTE53:         { resourceType: 'AWS::Route53Resolver::ResolverEndpoint',    telemetrySourceTypes: ['ROUTE53_RESOLVER_QUERY_LOGS'] },
  CLOUD_TRAIL_MGMT:{ resourceType: 'AWS::CloudTrail',                           telemetrySourceTypes: ['MANAGEMENT_EVENTS'] },
  LAMBDA_EXECUTION:{ resourceType: 'AWS::Lambda::Function',                     telemetrySourceTypes: ['DATA_EVENTS'] },
  S3_DATA:         { resourceType: 'AWS::CloudTrail',                           telemetrySourceTypes: ['S3_DATA_EVENTS'] },
  EKS_AUDIT:       { resourceType: 'AWS::EKS::Cluster',                         telemetrySourceTypes: ['EKS_AUDIT_LOGS'] },
  WAF:             { resourceType: 'AWS::WAFv2::WebACL',                         telemetrySourceTypes: ['WAF_LOGS'] },
  SH_FINDINGS:     { resourceType: 'AWS::SecurityHub',                          telemetrySourceTypes: [] },
  NLB_ACCESS:      { resourceType: 'AWS::ElasticLoadBalancingV2::LoadBalancer',  telemetrySourceTypes: ['NLB_ACCESS_LOGS'] },
}

function SourcesTable({
  ocsfPerSource,
  onOcsfChange,
}: {
  ocsfPerSource: Record<string, string | null>
  onOcsfChange: (v: Record<string, string | null>) => void
}) {
  const { state } = useWizard()
  const report = state.report!

  // Group by source_name — one row per unique source type, OCSF applies to all accounts/regions
  const sourceGroups = new Map<string, { version: string; regions: Set<string>; accounts: Set<string> }>()
  for (const s of report.sources) {
    if (!sourceGroups.has(s.source_name)) {
      sourceGroups.set(s.source_name, { version: s.source_version, regions: new Set(), accounts: new Set() })
    }
    const g = sourceGroups.get(s.source_name)!
    g.regions.add(s.region)
    g.accounts.add(s.account_id)
  }

  function setSourceOcsf(source: string, version: string | null) {
    onOcsfChange({ ...ocsfPerSource, [source]: version })
  }

  const rows = Array.from(sourceGroups.entries()).map(([sourceName, g]) => {
    const cw = CW_TELEMETRY_MAP[sourceName]
    const ocsfVersion = ocsfPerSource[sourceName] ?? null
    const ocsfEnabled = ocsfVersion !== null
    return {
      sourceName,
      version: g.version,
      regionCount: g.regions.size,
      accountCount: g.accounts.size,
      cw,
      ocsfVersion,
      ocsfEnabled,
    }
  }).sort((a, b) => a.sourceName.localeCompare(b.sourceName))

  return (
    <div className="mb-8">
      <SectionHeader
        title="Log Sources"
        count={rows.length}
        subtitle="one telemetry rule per source type · applies to all accounts and regions"
      />
      <div className="rounded-xl border border-gray-200 overflow-hidden shadow-sm">
        <div className="overflow-x-auto overflow-y-auto max-h-96">
          <table className="w-full text-sm border-collapse">
            <thead className="sticky top-0 z-10">
              <tr>
                <th colSpan={3} className="px-4 py-2 text-left text-xs font-bold text-amber-800 uppercase tracking-wider bg-amber-50 border-b border-amber-200">
                  <span className="inline-flex items-center gap-1.5">
                    <span className="w-2 h-2 rounded-full bg-amber-500" />
                    Security Lake — current
                  </span>
                </th>
                <th className="w-px bg-gray-300 border-b border-gray-300" />
                <th colSpan={3} className="px-4 py-2 text-left text-xs font-bold text-blue-800 uppercase tracking-wider bg-blue-50 border-b border-blue-200">
                  <span className="inline-flex items-center gap-1.5">
                    <span className="w-2 h-2 rounded-full bg-blue-500" />
                    CloudWatch Telemetry — proposed
                  </span>
                </th>
              </tr>
              <tr className="border-b border-gray-200">
                <th className={`${TH} bg-amber-50/80`}>Source</th>
                <th className={`${TH} bg-amber-50/80`}>Regions</th>
                <th className={`${TH} bg-amber-50/80`}>Accounts</th>
                <th className="w-px bg-gray-200" />
                <th className={`${TH} bg-blue-50/80`}>Source Name</th>
                <th className={`${TH} bg-blue-50/80`}>Source Type</th>
                <th className={`${TH} bg-blue-50/80`}>OCSF</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {rows.length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-4 py-6 text-center text-sm text-gray-400 italic">
                    No sources discovered
                  </td>
                </tr>
              ) : rows.map((r) => (
                <tr key={r.sourceName} className="hover:bg-gray-50/60 transition-colors">
                  <td className={`${TD} font-medium text-gray-900`}>{r.sourceName}</td>
                  <td className={`${TD} text-gray-500`}>
                    <span className="inline-flex items-center gap-1 text-xs bg-gray-100 text-gray-600 px-2 py-0.5 rounded-full">
                      {r.regionCount} region{r.regionCount !== 1 ? 's' : ''}
                    </span>
                  </td>
                  <td className={`${TD} text-gray-500`}>
                    <span className="inline-flex items-center gap-1 text-xs bg-gray-100 text-gray-600 px-2 py-0.5 rounded-full">
                      {r.accountCount} account{r.accountCount !== 1 ? 's' : ''}
                    </span>
                  </td>
                  <td className="w-px bg-gray-100" />
                  <td className={`${TD} font-mono text-xs text-blue-700`}>
                    {r.cw ? ({
                      'AWS::EC2::VPC': 'amazon_vpc',
                      'AWS::Route53Resolver::ResolverEndpoint': 'amazon_route53',
                      'AWS::CloudTrail': 'aws_cloudtrail',
                      'AWS::Lambda::Function': 'aws_cloudtrail',
                      'AWS::EKS::Cluster': 'amazon_eks',
                      'AWS::WAFv2::WebACL': 'aws_waf',
                      'AWS::SecurityHub': 'aws_security_hub_cspm',
                      'AWS::ElasticLoadBalancingV2::LoadBalancer': 'aws_nlb',
                    } as Record<string, string>)[r.cw.resourceType] ?? <span className="text-gray-400 italic">—</span> : <span className="text-gray-400 italic">—</span>}
                  </td>
                  <td className={`${TD} font-mono text-xs text-blue-600`}>
                    {r.cw ? ({
                      'AWS::EC2::VPC': 'flow',
                      'AWS::Route53Resolver::ResolverEndpoint': 'resolver_query',
                      'AWS::CloudTrail': 'management',
                      'AWS::Lambda::Function': 'data',
                      'AWS::EKS::Cluster': 'audit',
                      'AWS::WAFv2::WebACL': 'access',
                      'AWS::SecurityHub': 'asff_finding',
                      'AWS::ElasticLoadBalancingV2::LoadBalancer': 'access',
                    } as Record<string, string>)[r.cw.resourceType] ?? <span className="text-gray-400 italic">—</span> : <span className="text-gray-400 italic">—</span>}
                  </td>
                  <td className={TD}>
                    <div className="flex items-center gap-2">
                      <button
                        onClick={() => r.cw && setSourceOcsf(r.sourceName, r.ocsfEnabled ? null : 'v1.5')}
                        disabled={!r.cw}
                        className={`relative inline-flex h-5 w-9 items-center rounded-full transition-colors focus:outline-none ${
                          !r.cw ? 'bg-gray-100 cursor-not-allowed opacity-50' : r.ocsfEnabled ? 'bg-aws-purple' : 'bg-gray-200'
                        }`}
                        role="switch"
                        aria-checked={r.ocsfEnabled}
                        title={!r.cw ? 'No CW telemetry mapping — OCSF not available' : undefined}
                      >
                        <span className={`inline-block h-3.5 w-3.5 transform rounded-full bg-white shadow transition-transform ${
                          r.ocsfEnabled ? 'translate-x-4' : 'translate-x-1'
                        }`} />
                      </button>
                      {r.ocsfEnabled && (
                        <div className="flex gap-1 bg-gray-100 rounded-lg p-0.5">
                          <span className="px-2 py-0.5 text-xs font-medium rounded-md bg-white text-aws-purple shadow-sm ring-1 ring-purple-100">
                            V1.5
                          </span>
                        </div>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}

// ── Encryption table ──────────────────────────────────────────────────────────

function EncryptionTable({ plan }: { plan: GenerationPlan }) {
  const { state } = useWizard()
  const report = state.report!

  const rows = report.data_lakes.map((dl, i) => {
    const em = plan.encryption_mappings[i]
    return {
      region: dl.region,
      slType: dl.encryption.type,
      slKmsArn: dl.encryption.kms_key_arn,
      cwType: em?.target_type ?? '—',
      cwLogsManaged: em?.logs_managed_tag ?? false,
    }
  })

  return (
    <div className="mb-8">
      <SectionHeader
        title="Encryption"
        count={rows.length}
        subtitle="per region · applies to all sources in that region"
      />
      <div className="rounded-xl border border-gray-200 overflow-hidden shadow-sm">
        <div className="overflow-x-auto overflow-y-auto max-h-96">
          <table className="w-full text-sm border-collapse">
            <thead className="sticky top-0 z-10">
              <tr>
                <th className="px-4 py-2 text-left text-xs font-bold text-gray-600 uppercase tracking-wider bg-gray-50 border-b border-gray-200" rowSpan={2}>Region</th>
                <th colSpan={2} className="px-4 py-2 text-left text-xs font-bold text-amber-800 uppercase tracking-wider bg-amber-50 border-b border-amber-200">
                  <span className="inline-flex items-center gap-1.5"><span className="w-2 h-2 rounded-full bg-amber-500" />Security Lake</span>
                </th>
                <th className="w-px bg-gray-300 border-b border-gray-300" rowSpan={2} />
                <th colSpan={2} className="px-4 py-2 text-left text-xs font-bold text-blue-800 uppercase tracking-wider bg-blue-50 border-b border-blue-200">
                  <span className="inline-flex items-center gap-1.5"><span className="w-2 h-2 rounded-full bg-blue-500" />CloudWatch Logs</span>
                </th>
              </tr>
              <tr className="border-b border-gray-200">
                <th className={`${TH} bg-amber-50/80`}>Type</th>
                <th className={`${TH} bg-amber-50/80`}>KMS Key</th>
                <th className={`${TH} bg-blue-50/80`}>Type</th>
                <th className={`${TH} bg-blue-50/80`}>Notes</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {rows.map((r, i) => (
                <tr key={i} className="hover:bg-gray-50/60 transition-colors">
                  <td className={`${TD} font-mono text-xs text-gray-600`}>{r.region}</td>
                  <td className={TD}>
                    <span className={`inline-flex items-center px-2 py-0.5 rounded text-xs font-medium ${
                      r.slType === 'SSE_KMS' ? 'bg-purple-100 text-purple-800' : 'bg-gray-100 text-gray-700'
                    }`}>{r.slType}</span>
                  </td>
                  <td className={`${TD} font-mono text-xs text-gray-500 truncate max-w-xs`}>
                    {r.slKmsArn ? `…${r.slKmsArn.slice(-20)}` : '—'}
                  </td>
                  <td className="w-px bg-gray-100" />
                  <td className={TD}>
                    <span className={`inline-flex items-center px-2 py-0.5 rounded text-xs font-medium ${
                      r.cwType === 'KMS' ? 'bg-purple-100 text-purple-800' : 'bg-green-100 text-green-800'
                    }`}>{r.cwType}</span>
                  </td>
                  <td className={`${TD} text-xs text-gray-500`}>
                    {r.cwLogsManaged && (
                      <span className="inline-flex items-center gap-1 text-purple-700">
                        <span className="w-1.5 h-1.5 rounded-full bg-purple-400 inline-block" />
                        LogsManaged=true
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}

// ── Retention table ───────────────────────────────────────────────────────────

function RetentionTable({ plan }: { plan: GenerationPlan }) {
  const { state } = useWizard()
  const report = state.report!

  const rows = report.data_lakes.map((dl, i) => {
    const rm = plan.retention_mappings[i]
    return {
      region: dl.region,
      slDays: dl.lifecycle.expiration_days,
      cwDays: rm?.mapped_days ?? null,
      wasCapped: rm?.was_capped ?? false,
    }
  })

  return (
    <div className="mb-8">
      <SectionHeader
        title="Retention"
        count={rows.length}
        subtitle="per region · applies to all log groups in that region"
      />
      <div className="rounded-xl border border-gray-200 overflow-hidden shadow-sm">
        <div className="overflow-x-auto overflow-y-auto max-h-96">
          <table className="w-full text-sm border-collapse">
            <thead className="sticky top-0 z-10">
              <tr>
                <th className="px-4 py-2 text-left text-xs font-bold text-gray-600 uppercase tracking-wider bg-gray-50 border-b border-gray-200" rowSpan={2}>Region</th>
                <th className="px-4 py-2 text-left text-xs font-bold text-amber-800 uppercase tracking-wider bg-amber-50 border-b border-amber-200">
                  <span className="inline-flex items-center gap-1.5"><span className="w-2 h-2 rounded-full bg-amber-500" />Security Lake</span>
                </th>
                <th className="w-px bg-gray-300 border-b border-gray-300" rowSpan={2} />
                <th colSpan={2} className="px-4 py-2 text-left text-xs font-bold text-blue-800 uppercase tracking-wider bg-blue-50 border-b border-blue-200">
                  <span className="inline-flex items-center gap-1.5"><span className="w-2 h-2 rounded-full bg-blue-500" />CloudWatch Logs</span>
                </th>
              </tr>
              <tr className="border-b border-gray-200">
                <th className={`${TH} bg-amber-50/80`}>S3 Lifecycle</th>
                <th className={`${TH} bg-blue-50/80`}>CW Retention</th>
                <th className={`${TH} bg-blue-50/80`}>Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {rows.map((r, i) => (
                <tr key={i} className="hover:bg-gray-50/60 transition-colors">
                  <td className={`${TD} font-mono text-xs text-gray-600`}>{r.region}</td>
                  <td className={TD}>
                    {r.slDays != null ? (
                      <span className="font-medium text-gray-900">{r.slDays} days</span>
                    ) : (
                      <span className="text-gray-400 italic">Never expire</span>
                    )}
                  </td>
                  <td className="w-px bg-gray-100" />
                  <td className={TD}>
                    {r.cwDays != null ? (
                      <span className="font-medium text-gray-900">{r.cwDays} days</span>
                    ) : (
                      <span className="text-gray-400 italic">Never expire</span>
                    )}
                  </td>
                  <td className={TD}>
                    {r.wasCapped ? (
                      <span className="inline-flex items-center gap-1 text-xs font-medium text-amber-700 bg-amber-100 px-2 py-0.5 rounded-full">
                        ⚠ Capped
                      </span>
                    ) : (
                      <span className="text-xs text-green-600">✓ Match</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}

// ── OCSF per-source configuration — now inline in SourcesTable ───────────────

// ── Warnings panel ────────────────────────────────────────────────────────────

function WarningsPanel({ plan }: { plan: GenerationPlan }) {
  if (plan.warnings.length === 0) return null
  return (
    <div className="mb-8 rounded-xl border border-amber-200 overflow-hidden">
      <div className="flex items-center gap-2 px-4 py-3 bg-amber-50 border-b border-amber-200">
        <svg className="w-4 h-4 text-amber-500" fill="currentColor" viewBox="0 0 20 20">
          <path fillRule="evenodd" d="M8.257 3.099c.765-1.36 2.722-1.36 3.486 0l5.58 9.92c.75 1.334-.213 2.98-1.742 2.98H4.42c-1.53 0-2.493-1.646-1.743-2.98l5.58-9.92zM11 13a1 1 0 11-2 0 1 1 0 012 0zm-1-8a1 1 0 00-1 1v3a1 1 0 002 0V6a1 1 0 00-1-1z" clipRule="evenodd" />
        </svg>
        <span className="text-xs font-bold text-amber-800 uppercase tracking-wide">
          {plan.warnings.length} Warning{plan.warnings.length !== 1 ? 's' : ''}
        </span>
      </div>
      <ul className="divide-y divide-amber-100">
        {plan.warnings.map((w, i) => (
          <li key={i} className="flex items-start gap-3 px-4 py-3 bg-white hover:bg-amber-50/40 transition-colors">
            <div className="flex-1 min-w-0">
              <div className="flex items-center gap-2 mb-0.5">
                <span className="text-xs font-semibold text-amber-700 uppercase tracking-wide">{w.category}</span>
                {w.affected_resource && (
                  <span className="text-xs font-mono text-gray-500 bg-gray-100 px-1.5 py-0.5 rounded">{w.affected_resource}</span>
                )}
              </div>
              <p className="text-sm text-gray-700">{w.message}</p>
            </div>
          </li>
        ))}
      </ul>
    </div>
  )
}

// ── Main component ────────────────────────────────────────────────────────────

export default function PlanStep() {
  const { state, dispatch } = useWizard()
  const report = state.report

  const [iacFormat, setIacFormat] = useState<IaCFormat>('cloudformation')
  const [ocsfPerSource, setOcsfPerSource] = useState<Record<string, string | null>>({})
  const [destAccountId, setDestAccountId] = useState(state.identity?.account_id ?? '')
  const [destRegion, setDestRegion] = useState(state.identity?.region ?? 'us-east-1')
  const [telemetryRegionScope, setTelemetryRegionScope] = useState<TelemetryRegionScope>('all_regions')
  const [telemetrySelectedRegions, setTelemetrySelectedRegions] = useState<string[]>([])
  const [scope, setScope] = useState('')
  const [plan, setPlan] = useState<GenerationPlan | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Derive unique source names from the report — no longer needed as separate list

  useEffect(() => {
    if (!report) return
    let cancelled = false
    setLoading(true)
    setError(null)

    apiFetch('/api/plan', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        report,
        options: {
          iac_format: iacFormat,
          ocsf_version: null,
          ocsf_per_source: ocsfPerSource,
          destination_account_id: destAccountId || null,
          destination_region: destRegion || null,
          telemetry_region_scope: telemetryRegionScope,
          telemetry_selected_regions: telemetryRegionScope === 'selected_regions' ? telemetrySelectedRegions : [],
          custom_source_mapping: {},
          scope: scope.trim() || null,
        },
      }),
    })
      .then((res) => {
        if (!res.ok) return res.json().then((b) => { throw new Error(b?.error ?? b?.detail ?? `HTTP ${res.status}`) })
        return res.json() as Promise<GenerationPlan>
      })
      .then((data) => { if (!cancelled) setPlan(data) })
      .catch((err: Error) => { if (!cancelled) setError(err.message) })
      .finally(() => { if (!cancelled) setLoading(false) })

    return () => { cancelled = true }
  }, [report, iacFormat, ocsfPerSource, destAccountId, destRegion, telemetryRegionScope, telemetrySelectedRegions, scope])

  if (!report) {
    return <div className="text-sm text-red-600">No discovery report found. Please complete the Discover step first.</div>
  }

  return (
    <div>
      {/* ── Update check banner ── */}
      <UpdateCheckBanner />

      {/* ── Config toolbar ── */}
      <div className="flex flex-wrap items-start gap-6 bg-gradient-to-r from-indigo-50 via-purple-50 to-blue-50 border-2 border-indigo-200 rounded-2xl px-6 py-5 mb-8 shadow-lg ring-1 ring-indigo-100">
        {/* IaC format */}
        <div>
          <p className="text-xs font-bold text-indigo-600 uppercase tracking-wider mb-1">IaC Format</p>
          <p className="text-xs text-gray-500 mb-2">Output format</p>
          <div className="flex gap-1 bg-gray-100 rounded-lg p-1">
            {(['cloudformation', 'cdk', 'terraform'] as IaCFormat[]).map((fmt) => (
              <button
                key={fmt}
                onClick={() => setIacFormat(fmt)}
                className={`px-3 py-1.5 text-xs font-medium rounded-md transition-all ${
                  iacFormat === fmt
                    ? 'bg-white text-aws-purple shadow-aws ring-1 ring-purple-100'
                    : 'text-aws-ash hover:text-aws-ink'
                }`}
              >
                {fmt === 'cloudformation' ? 'CloudFormation' : fmt === 'cdk' ? 'CDK' : 'Terraform'}
              </button>
            ))}
          </div>
        </div>

        {/* Divider */}
        <div className="h-8 w-px bg-gray-200 hidden sm:block" />

        {/* Centralization Destination */}
        <div>
          <p className="text-xs font-bold text-indigo-600 uppercase tracking-wider mb-2">Centralization Destination</p>
          <div className="flex gap-3">
            <div>
              <label className="block text-xs text-gray-500 mb-1">Account</label>
              <select
                value={destAccountId}
                onChange={(e) => setDestAccountId(e.target.value)}
                className="w-56 px-2.5 py-1.5 text-xs font-mono border border-gray-300 rounded-lg bg-white focus:ring-2 focus:ring-blue-500 focus:border-blue-500 outline-none"
              >
                {report.org_accounts.length > 0 ? (
                  report.org_accounts.map((acct) => (
                    <option key={acct.account_id} value={acct.account_id}>
                      {acct.account_id} — {acct.name}
                    </option>
                  ))
                ) : (
                  /* Fallback: use the current identity account */
                  <option value={state.identity?.account_id ?? ''}>
                    {state.identity?.account_id ?? ''} (current)
                  </option>
                )}
              </select>
            </div>
            <div>
              <label className="block text-xs text-gray-500 mb-1">Region</label>
              <select
                value={destRegion}
                onChange={(e) => setDestRegion(e.target.value)}
                className="w-40 px-2.5 py-1.5 text-xs font-mono border border-gray-300 rounded-lg bg-white focus:ring-2 focus:ring-blue-500 focus:border-blue-500 outline-none"
              >
                {report.data_lakes.length > 0 ? (
                  report.data_lakes.map((dl) => (
                    <option key={dl.region} value={dl.region}>
                      {dl.region}
                    </option>
                  ))
                ) : (
                  <option value={state.identity?.region ?? 'us-east-1'}>
                    {state.identity?.region ?? 'us-east-1'} (current)
                  </option>
                )}
              </select>
            </div>
          </div>
        </div>

        {/* Divider */}
        <div className="h-8 w-px bg-gray-200 hidden sm:block" />

        {/* Telemetry Region Scope */}
        <div>
          <p className="text-xs font-bold text-indigo-600 uppercase tracking-wider mb-1">Telemetry Region Scope</p>
          <p className="text-xs text-gray-500 mb-2">Rule coverage</p>
          <div className="flex flex-col gap-2">
            <div className="flex gap-1 bg-gray-100 rounded-lg p-1">
              {(['all_regions', 'selected_regions'] as TelemetryRegionScope[]).map((scope) => (
                <button
                  key={scope}
                  onClick={() => setTelemetryRegionScope(scope)}
                  className={`px-3 py-1.5 text-xs font-medium rounded-md transition-all ${
                    telemetryRegionScope === scope
                      ? 'bg-white text-aws-purple shadow-aws ring-1 ring-purple-100'
                      : 'text-aws-ash hover:text-aws-ink'
                  }`}
                >
                  {scope === 'all_regions' ? 'All Regions' : 'Selected Regions'}
                </button>
              ))}
            </div>
            {telemetryRegionScope === 'selected_regions' && (
              <div className="flex flex-wrap gap-1.5 max-w-md">
                {/* Show regions from discovered sources as checkboxes */}
                {Array.from(new Set(report.sources.map((s) => s.region))).sort().map((region) => {
                  const isSelected = telemetrySelectedRegions.includes(region)
                  return (
                    <button
                      key={region}
                      onClick={() => {
                        if (isSelected) {
                          setTelemetrySelectedRegions(telemetrySelectedRegions.filter((r) => r !== region))
                        } else {
                          setTelemetrySelectedRegions([...telemetrySelectedRegions, region])
                        }
                      }}
                      className={`px-2 py-1 text-xs font-mono rounded-md border transition-all ${
                        isSelected
                          ? 'bg-blue-50 text-blue-700 border-blue-300 ring-1 ring-blue-100'
                          : 'bg-white text-gray-500 border-gray-200 hover:border-gray-300'
                      }`}
                    >
                      {isSelected && <span className="mr-1">✓</span>}
                      {region}
                    </button>
                  )
                })}
              </div>
            )}
          </div>
        </div>

        {/* Divider */}
        <div className="h-8 w-px bg-gray-200 hidden sm:block" />

        {/* Rule scope */}
        <div>
          <p className="text-xs font-bold text-indigo-600 uppercase tracking-wider mb-1">Rule Scope</p>
          <p className="text-xs text-gray-500 mb-2">Optional. Default: whole organization</p>
          <label className="sr-only" htmlFor="rule-scope">Rule scope</label>
          <input
            id="rule-scope"
            type="text"
            value={scope}
            onChange={(e) => setScope(e.target.value)}
            placeholder="AccountId = '123456789012'"
            className="w-64 px-2.5 py-1.5 text-xs font-mono border border-gray-300 rounded-lg bg-white focus:ring-2 focus:ring-blue-500 focus:border-blue-500 outline-none"
          />
        </div>

        {/* Loading indicator */}
        {loading && (
          <div className="ml-auto flex items-center gap-2 text-xs text-blue-500">
            <svg className="animate-spin w-3.5 h-3.5" fill="none" viewBox="0 0 24 24">
              <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
              <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
            </svg>
            Updating plan…
          </div>
        )}
      </div>

      {/* Error */}
      {error && (
        <div className="bg-red-50 border border-red-200 rounded-xl p-4 mb-6 text-sm text-red-700">
          <span className="font-medium">Plan error:</span> {error}
        </div>
      )}

      {/* Plan tables — keep visible during refresh to prevent scroll jump */}
      {plan && (
        <>
          <SourcesTable
            ocsfPerSource={ocsfPerSource}
            onOcsfChange={setOcsfPerSource}
          />
          <EncryptionTable plan={plan} />
          <RetentionTable plan={plan} />
          <WarningsPanel plan={plan} />

          <div className="flex justify-end pt-2">
            <button
              onClick={() => {
                dispatch({ type: 'SET_PLAN', payload: plan })
                dispatch({ type: 'NEXT_STEP' })
              }}
              className="aws-btn-primary"
            >
              Continue to Export
              <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5l7 7-7 7" />
              </svg>
            </button>
          </div>
        </>
      )}
    </div>
  )
}
