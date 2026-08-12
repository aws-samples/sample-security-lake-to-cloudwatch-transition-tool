import { useEffect, useRef, useState } from 'react'
import { useWizard } from '../context/WizardContext'
import { apiFetch, getSessionToken } from '../api'
import type {
  IdentityInfo,
  DiscoveryProgressEvent,
  DiscoveryReport,
} from '../types'

// ── Types ─────────────────────────────────────────────────────────────────────

interface ProgressItem {
  step: string
  completed: number
  total: number
  status: 'ok' | 'error'
  message?: string
}

type DiscoveryPhase = 'idle' | 'running' | 'complete' | 'error'

// ── Sub-components ────────────────────────────────────────────────────────────

function IdentityCard({ identity }: { identity: IdentityInfo }) {
  return (
    <div className="aws-card-elevated p-5 mb-6 bg-aws-gradient-card">
      <h2 className="text-xs font-semibold text-aws-ash uppercase tracking-wider mb-3">
        AWS Identity
      </h2>
      <dl className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <div>
          <dt className="text-xs text-aws-ash/70">Account ID</dt>
          <dd className="text-sm font-mono text-aws-ink font-medium">{identity.account_id}</dd>
        </div>
        <div>
          <dt className="text-xs text-aws-ash/70">Region</dt>
          <dd className="text-sm font-mono text-aws-ink font-medium">{identity.region}</dd>
        </div>
        <div className="sm:col-span-1">
          <dt className="text-xs text-aws-ash/70">ARN</dt>
          <dd className="text-sm font-mono text-aws-ink font-medium break-all">{identity.arn}</dd>
        </div>
      </dl>
    </div>
  )
}

function ProgressList({ items }: { items: ProgressItem[] }) {
  return (
    <ul className="space-y-2 mb-6">
      {items.map((item) => (
        <li
          key={item.step}
          className={`flex items-start gap-3 p-3 rounded-md border ${
            item.status === 'error'
              ? 'border-red-200 bg-red-50'
              : 'border-gray-100 bg-gray-50'
          }`}
        >
          <span className="mt-0.5 flex-shrink-0">
            {item.status === 'ok' ? (
              <svg className="w-4 h-4 text-green-500" fill="currentColor" viewBox="0 0 20 20">
                <path
                  fillRule="evenodd"
                  d="M16.707 5.293a1 1 0 010 1.414l-8 8a1 1 0 01-1.414 0l-4-4a1 1 0 011.414-1.414L8 12.586l7.293-7.293a1 1 0 011.414 0z"
                  clipRule="evenodd"
                />
              </svg>
            ) : (
              <svg className="w-4 h-4 text-red-500" fill="currentColor" viewBox="0 0 20 20">
                <path
                  fillRule="evenodd"
                  d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-7 4a1 1 0 11-2 0 1 1 0 012 0zm-1-9a1 1 0 00-1 1v4a1 1 0 102 0V6a1 1 0 00-1-1z"
                  clipRule="evenodd"
                />
              </svg>
            )}
          </span>
          <div className="flex-1 min-w-0">
            <div className="flex items-center justify-between gap-2">
              <span
                className={`text-sm font-medium ${
                  item.status === 'error' ? 'text-red-700' : 'text-gray-700'
                }`}
              >
                {item.step}
              </span>
              <span className="text-xs text-gray-400 flex-shrink-0">
                {item.completed}/{item.total}
              </span>
            </div>
            {item.status === 'error' && item.message && (
              <p className="text-xs text-red-600 mt-1">{item.message}</p>
            )}
          </div>
        </li>
      ))}
    </ul>
  )
}

function SummaryDashboard({
  report,
  onContinue,
}: {
  report: DiscoveryReport
  onContinue: () => void
}) {
  const regionSet = new Set(report.data_lakes.map((dl) => dl.region))
  const regionCount = regionSet.size

  // Source counts per region
  const sourcesByRegion: Record<string, number> = {}
  for (const src of report.sources) {
    sourcesByRegion[src.region] = (sourcesByRegion[src.region] ?? 0) + 1
  }

  const warnings = report.warnings.filter((w) => w.severity === 'warning' || w.severity === 'error')

  return (
    <div className="aws-card-elevated p-6 mb-6">
      <h2 className="text-base font-semibold text-aws-ink mb-4">Discovery Summary</h2>

      <div className="grid grid-cols-2 gap-4 sm:grid-cols-4 mb-5">
        <div className="bg-gradient-to-br from-purple-50 to-blue-50 rounded-2xl p-4 text-center border border-purple-100">
          <div className="text-2xl font-bold text-aws-purple">{regionCount}</div>
          <div className="text-xs text-aws-ash mt-1">Regions</div>
        </div>
        <div className="bg-gradient-to-br from-blue-50 to-cyan-50 rounded-2xl p-4 text-center border border-blue-100">
          <div className="text-2xl font-bold text-aws-blue">{report.sources.length}</div>
          <div className="text-xs text-aws-ash mt-1">Sources</div>
        </div>
        <div className="bg-gradient-to-br from-cyan-50 to-green-50 rounded-2xl p-4 text-center border border-cyan-100">
          <div className="text-2xl font-bold text-aws-teal">{report.subscribers.length}</div>
          <div className="text-xs text-aws-ash mt-1">Subscribers</div>
        </div>
        <div className="bg-gradient-to-br from-amber-50 to-orange-50 rounded-2xl p-4 text-center border border-amber-100">
          <div className="text-2xl font-bold text-aws-orange">{warnings.length}</div>
          <div className="text-xs text-aws-ash mt-1">Warnings</div>
        </div>
      </div>

      {Object.keys(sourcesByRegion).length > 0 && (
        <div className="mb-4">
          <h3 className="text-xs font-semibold text-gray-500 uppercase tracking-wide mb-2">
            Sources per Region
          </h3>
          <div className="space-y-1">
            {Object.entries(sourcesByRegion).map(([region, count]) => (
              <div key={region} className="flex items-center justify-between text-sm">
                <span className="font-mono text-gray-700">{region}</span>
                <span className="text-gray-500">{count} source{count !== 1 ? 's' : ''}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {warnings.length > 0 && (
        <div className="mb-4">
          <h3 className="text-xs font-semibold text-gray-500 uppercase tracking-wide mb-2">
            Warnings
          </h3>
          <ul className="space-y-1">
            {warnings.map((w, i) => (
              <li
                key={i}
                className={`text-xs p-2 rounded ${
                  w.severity === 'error'
                    ? 'bg-red-50 text-red-700'
                    : 'bg-amber-50 text-amber-700'
                }`}
              >
                <span className="font-medium">{w.api_call}:</span> {w.message}
              </li>
            ))}
          </ul>
        </div>
      )}

      {report.unsupported_regions.length > 0 && (
        <div className="mb-4">
          <h3 className="text-xs font-semibold text-gray-500 uppercase tracking-wide mb-2">
            Unsupported Regions
          </h3>
          <p className="text-xs text-amber-700 bg-amber-50 p-2 rounded">
            The following regions are not supported by CloudWatch Logs centralization:{' '}
            {report.unsupported_regions.join(', ')}
          </p>
        </div>
      )}

      <button
        onClick={onContinue}
        className="aws-btn-primary w-full sm:w-auto"
      >
        Continue to Plan
        <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 5l7 7-7 7" />
        </svg>
      </button>
    </div>
  )
}

// ── Main component ────────────────────────────────────────────────────────────

export default function DiscoverStep() {
  const { dispatch } = useWizard()

  const [identity, setIdentity] = useState<IdentityInfo | null>(null)
  const [identityError, setIdentityError] = useState<string | null>(null)
  const [identityLoading, setIdentityLoading] = useState(true)

  const [phase, setPhase] = useState<DiscoveryPhase>('idle')
  const [progressItems, setProgressItems] = useState<ProgressItem[]>([])
  const [report, setReport] = useState<DiscoveryReport | null>(null)
  const [sseError, setSseError] = useState<string | null>(null)

  const esRef = useRef<EventSource | null>(null)

  // Validate credentials on mount
  useEffect(() => {
    let cancelled = false
    setIdentityLoading(true)
    setIdentityError(null)

    apiFetch('/api/validate-credentials', { method: 'POST' })
      .then((res) => {
        if (!res.ok) {
          return res.json().then((body) => {
            throw new Error(body?.detail ?? `HTTP ${res.status}`)
          })
        }
        return res.json() as Promise<IdentityInfo>
      })
      .then((data) => {
        if (cancelled) return
        setIdentity(data)
        dispatch({ type: 'SET_IDENTITY', payload: data })
      })
      .catch((err: Error) => {
        if (cancelled) return
        setIdentityError(err.message)
      })
      .finally(() => {
        if (!cancelled) setIdentityLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [dispatch])

  // Cleanup SSE on unmount
  useEffect(() => {
    return () => {
      esRef.current?.close()
    }
  }, [])

  async function startDiscovery() {
    // Reset state for re-runs
    esRef.current?.close()
    setProgressItems([])
    setReport(null)
    setSseError(null)
    setPhase('running')

    const token = await getSessionToken()
    const es = new EventSource(`/api/discover?token=${encodeURIComponent(token)}`)
    esRef.current = es

    es.addEventListener('message', (e: MessageEvent) => {
      try {
        const event = JSON.parse(e.data)

        if (event.type === 'progress') {
          const prog = event as DiscoveryProgressEvent
          setProgressItems((prev) => {
            const idx = prev.findIndex((p) => p.step === prog.step)
            const item: ProgressItem = {
              step: prog.step,
              completed: prog.completed,
              total: prog.total,
              status: prog.status,
              message: prog.message,
            }
            if (idx >= 0) {
              const next = [...prev]
              next[idx] = item
              return next
            }
            return [...prev, item]
          })
        } else if (event.type === 'complete') {
          const discoveryReport = event.report as DiscoveryReport
          setReport(discoveryReport)
          dispatch({ type: 'SET_REPORT', payload: discoveryReport })
          setPhase('complete')
          es.close()
        }
      } catch {
        // ignore parse errors
      }
    })

    es.onerror = () => {
      setSseError('Connection lost. Discovery may be incomplete.')
      setPhase('error')
      es.close()
    }
  }

  return (
    <div>
      {/* Identity card */}
      {identityLoading && (
        <div className="text-sm text-gray-500 mb-6">Validating AWS credentials…</div>
      )}
      {identityError && (
        <div className="bg-red-50 border border-red-200 rounded-lg p-4 mb-6 text-sm text-red-700">
          <span className="font-medium">Credential error:</span> {identityError}
        </div>
      )}
      {identity && <IdentityCard identity={identity} />}

      {/* Start / Re-run button */}
      {identity && phase !== 'running' && (
        <div className="mb-6">
          <button
            onClick={startDiscovery}
            className="aws-btn-primary disabled:opacity-50"
          >
            {phase === 'idle' ? 'Start Discovery' : 'Re-run Discovery'}
          </button>
        </div>
      )}

      {/* Running indicator */}
      {phase === 'running' && (
        <div className="flex items-center gap-2 text-sm text-blue-600 mb-4">
          <svg className="animate-spin w-4 h-4" fill="none" viewBox="0 0 24 24">
            <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
            <path
              className="opacity-75"
              fill="currentColor"
              d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"
            />
          </svg>
          Discovery in progress…
        </div>
      )}

      {/* SSE error */}
      {sseError && (
        <div className="bg-red-50 border border-red-200 rounded-lg p-3 mb-4 text-sm text-red-700">
          {sseError}
        </div>
      )}

      {/* Progress list */}
      {progressItems.length > 0 && <ProgressList items={progressItems} />}

      {/* Summary dashboard */}
      {phase === 'complete' && report && (
        <SummaryDashboard
          report={report}
          onContinue={() => dispatch({ type: 'NEXT_STEP' })}
        />
      )}
    </div>
  )
}
