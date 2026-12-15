import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import React from 'react'
import { render, screen, waitFor, act } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ExportStep from './ExportStep'
import { WizardProvider, useWizard } from '../context/WizardContext'
import type { GenerationPlan, IaCFileMetadata } from '../types'

// The components fetch a CSRF session token before every API call. Stub the api module so
// each test controls fetch() directly instead of also having to answer /api/session-token.
vi.mock('../api', () => ({
  getSessionToken: async () => 'test-token',
  apiFetch: (url: string, options?: RequestInit) => fetch(url, options),
}))


// ── Fixtures ──────────────────────────────────────────────────────────────────

const mockPlan: GenerationPlan = {
  generated_at: '2024-01-01T00:00:00Z',
  options: { iac_format: 'cloudformation', ocsf_version: null, region_override: null, destination_account_id: null, destination_region: null, ocsf_per_source: {}, telemetry_region_scope: 'all_regions', telemetry_selected_regions: [], custom_source_mapping: {} },
  source_mappings: [],
  retention_mappings: [],
  encryption_mappings: [],
  subscriber_mappings: [],
  warnings: [],
  prerequisites: [],
}

const mockIaCFiles: IaCFileMetadata[] = [
  { filename: '01-prerequisites.yaml', deployment_order: 1 },
  { filename: '02-telemetry-enablement.yaml', deployment_order: 2 },
  { filename: '04-retention-policies.yaml', deployment_order: 4 },
]

// ── Wrapper that pre-seeds wizard state with a plan ───────────────────────────
// Uses a ref to dispatch only once, avoiding infinite loops

let dispatchRef: React.Dispatch<{ type: string; payload?: unknown }> | null = null

function DispatchCapture() {
  const { dispatch } = useWizard()
  dispatchRef = dispatch as typeof dispatchRef
  return null
}

async function renderWithPlan() {
  dispatchRef = null
  const result = render(
    <WizardProvider>
      <DispatchCapture />
      <ExportStep />
    </WizardProvider>
  )
  // Seed the plan synchronously via the captured dispatch
  await act(async () => {
    dispatchRef!({ type: 'SET_PLAN', payload: mockPlan })
  })
  return result
}

// ── Tests ─────────────────────────────────────────────────────────────────────

describe('ExportStep', () => {
  beforeEach(() => {
    // jsdom doesn't implement URL.createObjectURL/revokeObjectURL, and restoreAllMocks()
    // can leave a previous test's replacement behind, so define fresh mocks every time.
    Object.defineProperty(URL, 'createObjectURL', {
      writable: true,
      configurable: true,
      value: vi.fn().mockReturnValue('blob:http://localhost/fake-url'),
    })
    Object.defineProperty(URL, 'revokeObjectURL', {
      writable: true,
      configurable: true,
      value: vi.fn(),
    })
  })

  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('calls POST /api/generate on mount', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: () => Promise.resolve(mockIaCFiles),
    })
    vi.stubGlobal('fetch', fetchMock)

    await renderWithPlan()

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/generate',
        expect.objectContaining({ method: 'POST' })
      )
    })
  })

  it('renders package contents summary with file list', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        json: () => Promise.resolve(mockIaCFiles),
      })
    )

    await renderWithPlan()

    await waitFor(() => {
      expect(screen.getByText('Package Contents')).toBeInTheDocument()
    })

    expect(screen.getByText('01-prerequisites.yaml')).toBeInTheDocument()
    expect(screen.getByText('02-telemetry-enablement.yaml')).toBeInTheDocument()
    expect(screen.getByText('04-retention-policies.yaml')).toBeInTheDocument()

    // Always-present files
    expect(screen.getByText('README.md')).toBeInTheDocument()
    expect(screen.getByText('discovery-report.json')).toBeInTheDocument()
    expect(screen.getByText('plan.json')).toBeInTheDocument()
  })

  it('download button triggers GET /api/export fetch', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({
        ok: true,
        json: () => Promise.resolve(mockIaCFiles),
      })
      .mockResolvedValueOnce({
        ok: true,
        blob: () => Promise.resolve(new Blob(['zip'], { type: 'application/zip' })),
      })
    vi.stubGlobal('fetch', fetchMock)

    const user = userEvent.setup()
    await renderWithPlan()

    await waitFor(() => {
      expect(screen.getByText('Package Contents')).toBeInTheDocument()
    })

    await user.click(screen.getByRole('button', { name: /Download ZIP/i }))

    await waitFor(() => {
      // The download URL carries the CSRF token as a query parameter.
      const exportCall = fetchMock.mock.calls.find((c) => String(c[0]).startsWith('/api/export?token='))
      expect(exportCall).toBeDefined()
    })
  })

  it('download button sets <a> href to blob URL on export', async () => {
    const blobUrl = 'blob:http://localhost/fake-zip'
    ;(URL.createObjectURL as ReturnType<typeof vi.fn>).mockReturnValue(blobUrl)

    const fetchMock = vi.fn()
      .mockResolvedValueOnce({
        ok: true,
        json: () => Promise.resolve(mockIaCFiles),
      })
      .mockResolvedValueOnce({
        ok: true,
        blob: () => Promise.resolve(new Blob(['zip'], { type: 'application/zip' })),
      })
    vi.stubGlobal('fetch', fetchMock)

    const appendChildSpy = vi.spyOn(document.body, 'appendChild')

    const user = userEvent.setup()
    await renderWithPlan()

    await waitFor(() => {
      expect(screen.getByText('Package Contents')).toBeInTheDocument()
    })

    await user.click(screen.getByRole('button', { name: /Download ZIP/i }))

    await waitFor(() => {
      expect(URL.createObjectURL).toHaveBeenCalled()
      const anchorCalls = appendChildSpy.mock.calls.filter(
        (c) => c[0] instanceof HTMLAnchorElement
      )
      expect(anchorCalls.length).toBeGreaterThan(0)
      const anchor = anchorCalls[0][0] as HTMLAnchorElement
      expect(anchor.href).toBe(blobUrl)
    })
  })

  it('shows error message and retry button on download failure', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({
        ok: true,
        json: () => Promise.resolve(mockIaCFiles),
      })
      .mockResolvedValueOnce({
        ok: false,
        json: () => Promise.resolve({ detail: 'Export failed: internal error' }),
      })
    vi.stubGlobal('fetch', fetchMock)

    const user = userEvent.setup()
    await renderWithPlan()

    await waitFor(() => {
      expect(screen.getByText('Package Contents')).toBeInTheDocument()
    })

    await user.click(screen.getByRole('button', { name: /Download ZIP/i }))

    await waitFor(() => {
      expect(screen.getByText(/Export failed: internal error/)).toBeInTheDocument()
      expect(screen.getByRole('button', { name: /Retry download/i })).toBeInTheDocument()
    })
  })

  it('"Start over" button dispatches RESET', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        json: () => Promise.resolve(mockIaCFiles),
      })
    )

    const user = userEvent.setup()
    await renderWithPlan()

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Start over/i })).toBeInTheDocument()
    })

    await user.click(screen.getByRole('button', { name: /Start over/i }))
    // After RESET the wizard returns to discover step; ExportStep unmounts
  })
})
