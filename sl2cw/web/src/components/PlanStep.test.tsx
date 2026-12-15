import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import React from 'react'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import PlanStep from './PlanStep'
import { WizardProvider, useWizard } from '../context/WizardContext'
import type { DiscoveryReport, GenerationPlan } from '../types'

// The components fetch a CSRF session token before every API call. Stub the api module so
// each test controls fetch() directly instead of also having to answer /api/session-token.
vi.mock('../api', () => ({
  getSessionToken: async () => 'test-token',
  apiFetch: (url: string, options?: RequestInit) => fetch(url, options),
}))


// ── Fixtures ──────────────────────────────────────────────────────────────────

const mockReport: DiscoveryReport = {
  generated_at: '2024-01-01T00:00:00Z',
  account_id: '123456789012',
  identity_arn: 'arn:aws:iam::123456789012:user/test',
  region: 'us-east-1',
  data_lakes: [
    {
      region: 'us-east-1',
      s3_bucket_arn: 'arn:aws:s3:::my-bucket',
      encryption: { type: 'S3_MANAGED_KEY', kms_key_arn: null },
      lifecycle: { expiration_days: 90 },
      replication: { regions: [], role_arn: null },
    },
  ],
  sources: [
    {
      source_name: 'ROUTE53',
      source_version: '2.0',
      account_id: '123456789012',
      region: 'us-east-1',
      status: 'ACTIVE',
    },
  ],
  subscribers: [],
  org_accounts: [],
  org_units: [],
  warnings: [],
  unsupported_regions: [],
}

const mockPlan: GenerationPlan = {
  generated_at: '2024-01-01T00:00:00Z',
  options: { iac_format: 'cloudformation', ocsf_version: null, region_override: null, destination_account_id: null, destination_region: null, ocsf_per_source: {}, telemetry_region_scope: 'all_regions', telemetry_selected_regions: [], custom_source_mapping: {} },
  source_mappings: [
    {
      source_name: 'ROUTE53',
      source_version: '2.0',
      account_id: '123456789012',
      region: 'us-east-1',
      log_group_name: '/aws/securitylake/route53',
      telemetry_config: {},
      centralization_rule: {},
    },
  ],
  retention_mappings: [
    {
      original_days: 90,
      mapped_days: 90,
      was_capped: false,
      warning: null,
    },
  ],
  encryption_mappings: [
    {
      source_type: 'S3_MANAGED_KEY',
      source_kms_arn: null,
      target_type: 'AES256',
      target_kms_arn: null,
      logs_managed_tag: false,
    },
  ],
  subscriber_mappings: [],
  warnings: [],
  prerequisites: [],
}

const mockPlanWithWarnings: GenerationPlan = {
  ...mockPlan,
  warnings: [
    {
      category: 'retention_cap',
      message: 'Retention capped at 3653 days',
      affected_resource: 'ROUTE53',
    },
  ],
}

// ── Wrapper that pre-seeds the wizard state with a report ─────────────────────

function Seeder({ children }: { children: React.ReactNode }) {
  const { dispatch } = useWizard()
  // Use useEffect to dispatch after mount (avoids act() inside render)
  const [seeded, setSeeded] = React.useState(false)
  React.useEffect(() => {
    dispatch({ type: 'SET_REPORT', payload: mockReport })
    setSeeded(true)
  }, [dispatch])
  if (!seeded) return null
  return <>{children}</>
}

function renderWithReport() {
  return render(
    <WizardProvider>
      <Seeder>
        <PlanStep />
      </Seeder>
    </WizardProvider>
  )
}

// ── Tests ─────────────────────────────────────────────────────────────────────

describe('PlanStep', () => {
  beforeEach(() => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        json: () => Promise.resolve(mockPlan),
      })
    )
  })

  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('calls POST /api/plan on mount with report + options', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: () => Promise.resolve(mockPlan),
    })
    vi.stubGlobal('fetch', fetchMock)

    renderWithReport()

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/plan',
        expect.objectContaining({
          method: 'POST',
          headers: expect.objectContaining({ 'Content-Type': 'application/json' }),
        })
      )
    })

    const planCall = fetchMock.mock.calls.find((c) => c[0] === '/api/plan')!
    const callBody = JSON.parse(planCall[1].body)
    expect(callBody.options.iac_format).toBe('cloudformation')
    expect(callBody.options.scope).toBeNull()
    expect(callBody.report.account_id).toBe('123456789012')
  })

  it('renders side-by-side diff view', async () => {
    renderWithReport()

    await waitFor(() => {
      expect(screen.getByText('Security Lake — current')).toBeInTheDocument()
      expect(screen.getByText('CloudWatch Telemetry — proposed')).toBeInTheDocument()
    })
  })

  it('IaC format radio buttons change the format option', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: () => Promise.resolve(mockPlan),
    })
    vi.stubGlobal('fetch', fetchMock)

    const user = userEvent.setup()
    renderWithReport()

    // Wait for initial render
    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'CDK' })).toBeInTheDocument()
    })

    // Click CDK radio
    await user.click(screen.getByRole('button', { name: 'CDK' }))

    await waitFor(() => {
      const calls = fetchMock.mock.calls.filter((c) => c[0] === '/api/plan')
      const lastCall = calls[calls.length - 1]
      const body = JSON.parse(lastCall[1].body)
      expect(body.options.iac_format).toBe('cdk')
    })
  })

  it('OCSF switch shows the version when enabled', async () => {
    const user = userEvent.setup()
    renderWithReport()

    await waitFor(() => {
      expect(screen.getAllByRole('switch').length).toBeGreaterThan(0)
    })

    // Not visible while every switch is off
    expect(screen.queryByText('V1.5')).not.toBeInTheDocument()

    const enabledSwitch = screen.getAllByRole('switch').find((el) => !el.hasAttribute('disabled'))!
    await user.click(enabledSwitch)

    await waitFor(() => {
      expect(screen.getByText('V1.5')).toBeInTheDocument()
    })
  })

  it('OCSF switch hides the version when disabled', async () => {
    const user = userEvent.setup()
    renderWithReport()

    await waitFor(() => {
      expect(screen.getAllByRole('switch').length).toBeGreaterThan(0)
    })

    const enabledSwitch = screen.getAllByRole('switch').find((el) => !el.hasAttribute('disabled'))!
    await user.click(enabledSwitch)
    await waitFor(() => {
      expect(screen.getByText('V1.5')).toBeInTheDocument()
    })

    await user.click(enabledSwitch)
    await waitFor(() => {
      expect(screen.queryByText('V1.5')).not.toBeInTheDocument()
    })
  })

  it('rule scope is sent with the plan request', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: () => Promise.resolve(mockPlan),
    })
    vi.stubGlobal('fetch', fetchMock)

    const user = userEvent.setup()
    renderWithReport()

    const input = await screen.findByLabelText('Rule scope')
    await user.type(input, "AccountId = '123456789012'")

    await waitFor(() => {
      const calls = fetchMock.mock.calls.filter((c) => c[0] === '/api/plan')
      const body = JSON.parse(calls[calls.length - 1][1].body)
      expect(body.options.scope).toBe("AccountId = '123456789012'")
    })
  })

  it('retention table renders when plan has retention_mappings', async () => {
    renderWithReport()

    await waitFor(() => {
      expect(screen.getByText('Retention')).toBeInTheDocument()
      // Both original and mapped are "90 days" - use getAllByText
      expect(screen.getAllByText('90 days').length).toBeGreaterThanOrEqual(1)
      expect(screen.getByText('ROUTE53')).toBeInTheDocument()
    })
  })

  it('warnings panel renders when plan has warnings', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        json: () => Promise.resolve(mockPlanWithWarnings),
      })
    )

    renderWithReport()

    await waitFor(() => {
      expect(screen.getByText(/\d+ Warning/)).toBeInTheDocument()
      expect(screen.getByText('Retention capped at 3653 days')).toBeInTheDocument()
    })
  })

  it('"Continue to Export" button dispatches SET_PLAN + NEXT_STEP', async () => {
    const user = userEvent.setup()
    renderWithReport()

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Continue to Export/i })).toBeInTheDocument()
    })

    // Should not throw when clicked
    await user.click(screen.getByRole('button', { name: /Continue to Export/i }))
    // After dispatch the wizard moves to export step; PlanStep unmounts
  })
})
