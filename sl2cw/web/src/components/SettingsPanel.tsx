import { useEffect, useState } from 'react'
import { apiFetch } from '../api'

interface DataSource {
  source_name: string
  display_name: string
  resource_type: string
  telemetry_type: string
  telemetry_source_types: string[]
  log_group_pattern: string
  cw_data_source_name: string
  cw_data_source_type: string
  telemetry_config: Record<string, unknown>
  is_complete: boolean
}

interface SettingsPanelProps {
  open: boolean
  onClose: () => void
}

export default function SettingsPanel({ open, onClose }: SettingsPanelProps) {
  const [sources, setSources] = useState<DataSource[]>([])
  const [loading, setLoading] = useState(false)
  const [expanded, setExpanded] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const [autoAdding, setAutoAdding] = useState(false)

  function fetchSources() {
    setLoading(true)
    apiFetch('/api/data-sources')
      .then((res) => res.json() as Promise<DataSource[]>)
      .then(setSources)
      .catch(() => {})
      .finally(() => setLoading(false))
  }

  useEffect(() => {
    if (open) fetchSources()
  }, [open])

  function autoAdd() {
    setAutoAdding(true)
    setMessage(null)
    apiFetch('/api/data-sources/auto-add', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ dry_run: false }),
    })
      .then(async (res) => {
        const text = await res.text()
        try {
          return JSON.parse(text)
        } catch {
          throw new Error(`Server returned invalid response (HTTP ${res.status}): ${text.slice(0, 200)}`)
        }
      })
      .then((data) => {
        setMessage(data.message || data.error || 'Unknown response')
        if (data.success && data.added.length > 0) {
          fetchSources()
        }
      })
      .catch((err) => setMessage(err.message))
      .finally(() => setAutoAdding(false))
  }

  if (!open) return null

  return (
    <div className="fixed inset-0 z-50 flex">
      {/* Backdrop */}
      <div className="absolute inset-0 bg-black/30 backdrop-blur-sm" onClick={onClose} />

      {/* Panel */}
      <div className="relative ml-auto w-full max-w-2xl bg-white shadow-2xl overflow-y-auto">
        {/* Header */}
        <div className="sticky top-0 z-10 bg-white border-b border-gray-200 px-6 py-4 flex items-center justify-between">
          <div>
            <h2 className="text-lg font-semibold text-gray-900">Data Source Settings</h2>
            <p className="text-xs text-gray-500 mt-0.5">All fields sourced from AWS documentation (read-only)</p>
          </div>
          <div className="flex items-center gap-3">
            <button
              onClick={autoAdd}
              disabled={autoAdding}
              className="px-3 py-1.5 text-xs font-medium text-white bg-indigo-600 rounded-lg hover:bg-indigo-700 disabled:opacity-50 transition-all"
            >
              {autoAdding ? 'Adding…' : '+ Auto-Add from AWS Docs'}
            </button>
            <button onClick={onClose} className="text-gray-400 hover:text-gray-600 p-1">
              <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
              </svg>
            </button>
          </div>
        </div>

        {/* Message */}
        {message && (
          <div className="mx-6 mt-4 px-4 py-2 bg-blue-50 border border-blue-200 rounded-lg text-sm text-blue-700">
            {message}
          </div>
        )}

        {/* Sources list */}
        <div className="px-6 py-4 space-y-3">
          {loading ? (
            <p className="text-sm text-gray-400 text-center py-8">Loading…</p>
          ) : sources.map((ds) => (
            <div key={ds.source_name} className={`border rounded-xl p-4 transition-all ${
              !ds.is_complete ? 'border-amber-200 bg-amber-50/20' : 'border-gray-200 hover:border-gray-300'
            }`}>
              {/* Summary row */}
              <div className="flex items-start justify-between cursor-pointer" onClick={() => setExpanded(expanded === ds.source_name ? null : ds.source_name)}>
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="font-mono text-sm font-semibold text-gray-900">
                      {ds.cw_data_source_name ? `${ds.cw_data_source_name} · ${ds.cw_data_source_type}` : ds.source_name}
                    </span>
                    {ds.is_complete ? (
                      <span className="text-xs bg-green-100 text-green-700 px-1.5 py-0.5 rounded font-medium">✓ Ready</span>
                    ) : (
                      <span className="text-xs bg-amber-100 text-amber-700 px-1.5 py-0.5 rounded font-medium">⚠ Incomplete — skipped in generation</span>
                    )}
                  </div>
                  <p className="text-xs text-gray-500 mt-0.5">
                    SL source: <span className="font-mono">{ds.source_name}</span>
                    {ds.display_name && <span className="ml-2">— {ds.display_name}</span>}
                  </p>
                  <div className="flex flex-wrap gap-2 mt-2">
                    {ds.cw_data_source_name && (
                      <span className="text-xs font-mono bg-indigo-50 text-indigo-700 px-2 py-0.5 rounded">{ds.cw_data_source_name} · {ds.cw_data_source_type}</span>
                    )}
                    <span className="text-xs font-mono bg-gray-100 text-gray-600 px-2 py-0.5 rounded">{ds.resource_type || '—'}</span>
                    {ds.telemetry_source_types.map((t) => (
                      <span key={t} className="text-xs font-mono bg-blue-50 text-blue-600 px-2 py-0.5 rounded">{t}</span>
                    ))}
                    {ds.log_group_pattern && (
                      <span className="text-xs font-mono bg-green-50 text-green-600 px-2 py-0.5 rounded">{ds.log_group_pattern}</span>
                    )}
                  </div>
                </div>
                <svg className={`w-4 h-4 text-gray-400 transition-transform ${expanded === ds.source_name ? 'rotate-180' : ''}`} fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
                </svg>
              </div>

              {/* Expanded detail view (all read-only) */}
              {expanded === ds.source_name && (
                <div className="mt-4 pt-4 border-t border-gray-100 space-y-3">
                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <label className="block text-xs font-medium text-gray-600 mb-1">Resource Type</label>
                      <p className="px-2.5 py-1.5 text-xs font-mono bg-gray-50 border border-gray-200 rounded-lg text-gray-700">
                        {ds.resource_type || <span className="text-gray-400 italic">pending</span>}
                      </p>
                    </div>
                    <div>
                      <label className="block text-xs font-medium text-gray-600 mb-1">Telemetry Type</label>
                      <p className="px-2.5 py-1.5 text-xs font-mono bg-gray-50 border border-gray-200 rounded-lg text-gray-700">Logs</p>
                    </div>
                  </div>

                  <div>
                    <label className="block text-xs font-medium text-gray-600 mb-1">Telemetry Source Types</label>
                    {ds.telemetry_source_types.length > 0 ? (
                      <div className="flex flex-wrap gap-1.5">
                        {ds.telemetry_source_types.map((t) => (
                          <span key={t} className="inline-block bg-blue-50 text-blue-700 px-2 py-1 rounded text-xs font-mono">{t}</span>
                        ))}
                      </div>
                    ) : (
                      <p className="text-xs text-gray-400 italic py-1.5">Not required for this data source</p>
                    )}
                  </div>

                  <div>
                    <label className="block text-xs font-medium text-gray-600 mb-1">Log Group Pattern</label>
                    <p className="px-2.5 py-1.5 text-xs font-mono bg-gray-50 border border-gray-200 rounded-lg text-gray-700">
                      {ds.log_group_pattern || <span className="text-gray-400 italic">pending</span>}
                    </p>
                  </div>

                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <label className="block text-xs font-medium text-gray-600 mb-1">CW @data_source_name</label>
                      <p className="px-2.5 py-1.5 text-xs font-mono bg-gray-50 border border-gray-200 rounded-lg text-gray-700">
                        {ds.cw_data_source_name || <span className="text-gray-400 italic">pending</span>}
                      </p>
                    </div>
                    <div>
                      <label className="block text-xs font-medium text-gray-600 mb-1">CW @data_source_type</label>
                      <p className="px-2.5 py-1.5 text-xs font-mono bg-gray-50 border border-gray-200 rounded-lg text-gray-700">
                        {ds.cw_data_source_type || <span className="text-gray-400 italic">pending</span>}
                      </p>
                    </div>
                  </div>
                </div>
              )}
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
