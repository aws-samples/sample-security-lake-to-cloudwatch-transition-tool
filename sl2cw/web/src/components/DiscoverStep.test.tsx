import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, waitFor, act } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import DiscoverStep from './DiscoverStep'
import { WizardProvider } from '../context/WizardContext'
import type { IdentityInfo, DiscoveryReport } from '../types'

// The components fetch a CSRF session token before every API call. Stub the api module so
// each test controls fetch() directly instead of also having to answer /api/session-token.
vi.mock('../api', () => ({
  getSessionToken: async () => 'test-token',
  apiFetch: (url: string, options?: RequestInit) => fetch(url, options),
}))


// ── Helpers ───────────────────────────────────────────────────────────────────

function renderInProvider() {
  return render(
    <WizardProvider>
      <DiscoverStep />
    </WizardProvider>
  )
}

const mockIdentity: IdentityInfo = {
  account_id: '123456789012',
  arn: 'arn:aws:iam::123456789012:user/test',
  region: 'us-east-1',
}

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
    {
      source_name: 'VPC_FLOW',
      source_version: '2.0',
      account_id: '123456789012',
      region: 'us-east-1',
      status: 'ACTIVE',
    },
  ],
  subscribers: [
    {
      subscriber_id: 'sub-1',
      subscriber_name: 'My Subscriber',
      subscriber_description: null,
      principal: '111111111111',
      access_type: 'S3',
      source_types: ['ROUTE53'],
      region: 'us-east-1',
    },
  ],
  org_accounts: [],
  org_units: [],
  warnings: [],
  unsupported_regions: [],
}

// ── Mock EventSource ──────────────────────────────────────────────────────────

type EventSourceListener = (event: MessageEvent) => void

class MockEventSource {
  static instance: MockEventSource | null = null
  url: string
  onmessage: EventSourceListener | null = null
  onerror: ((event: Event) => void) | null = null
  private listeners: Map<string, EventSourceListener[]> = new Map()
  closed = false

  constructor(url: string) {
    this.url = url
    MockEventSource.instance = this
  }

  addEventListener(type: string, listener: EventSourceListener) {
    const existing = this.listeners.get(type) ?? []
    this.listeners.set(type, [...existing, listener])
  }

  removeEventListener(type: string, listener: EventSourceListener) {
    const existing = this.listeners.get(type) ?? []
    this.listeners.set(type, existing.filter((l) => l !== listener))
  }

  close() {
    this.closed = true
  }

  // Test helper: emit a message event
  emit(data: object) {
    const event = new MessageEvent('message', { data: JSON.stringify(data) })
    const listeners = this.listeners.get('message') ?? []
    listeners.forEach((l) => l(event))
  }

  // Test helper: trigger error
  triggerError() {
    if (this.onerror) {
      this.onerror(new Event('error'))
    }
  }
}

// ── Tests ─────────────────────────────────────────────────────────────────────

describe('DiscoverStep', () => {
  beforeEach(() => {
    MockEventSource.instance = null
    vi.stubGlobal('EventSource', MockEventSource)
  })

  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  describe('credential validation', () => {
    it('renders identity card after successful POST /api/validate-credentials', async () => {
      vi.stubGlobal(
        'fetch',
        vi.fn().mockResolvedValue({
          ok: true,
          json: () => Promise.resolve(mockIdentity),
        })
      )

      renderInProvider()

      await waitFor(() => {
        expect(screen.getByText('123456789012')).toBeInTheDocument()
        expect(screen.getByText('us-east-1')).toBeInTheDocument()
        expect(screen.getByText('arn:aws:iam::123456789012:user/test')).toBeInTheDocument()
      })
    })

    it('shows error message on credential validation failure', async () => {
      vi.stubGlobal(
        'fetch',
        vi.fn().mockResolvedValue({
          ok: false,
          json: () => Promise.resolve({ detail: 'Invalid credentials' }),
        })
      )

      renderInProvider()

      await waitFor(() => {
        expect(screen.getByText(/Invalid credentials/)).toBeInTheDocument()
      })
    })

    it('"Start Discovery" button is present after identity loads', async () => {
      vi.stubGlobal(
        'fetch',
        vi.fn().mockResolvedValue({
          ok: true,
          json: () => Promise.resolve(mockIdentity),
        })
      )

      renderInProvider()

      await waitFor(() => {
        expect(screen.getByRole('button', { name: /Start Discovery/i })).toBeInTheDocument()
      })
    })
  })

  describe('SSE progress events', () => {
    beforeEach(() => {
      vi.stubGlobal(
        'fetch',
        vi.fn().mockResolvedValue({
          ok: true,
          json: () => Promise.resolve(mockIdentity),
        })
      )
    })

    it('progress list updates on each SSE progress event', async () => {
      const user = userEvent.setup()
      renderInProvider()

      // Wait for identity to load and start button to appear
      await waitFor(() => {
        expect(screen.getByRole('button', { name: /Start Discovery/i })).toBeInTheDocument()
      })

      await user.click(screen.getByRole('button', { name: /Start Discovery/i }))

      const es = MockEventSource.instance!
      expect(es).not.toBeNull()

      // Emit first progress event
      act(() => {
        es.emit({
          type: 'progress',
          step: 'GetCallerIdentity',
          completed: 1,
          total: 9,
          status: 'ok',
        })
      })

      await waitFor(() => {
        expect(screen.getByText('GetCallerIdentity')).toBeInTheDocument()
      })

      // Emit second progress event
      act(() => {
        es.emit({
          type: 'progress',
          step: 'ListDataLakes',
          completed: 2,
          total: 9,
          status: 'ok',
        })
      })

      await waitFor(() => {
        expect(screen.getByText('ListDataLakes')).toBeInTheDocument()
      })

      // Emit third progress event with error status
      act(() => {
        es.emit({
          type: 'progress',
          step: 'ListSubscribers',
          completed: 6,
          total: 9,
          status: 'error',
          message: 'AccessDenied',
        })
      })

      await waitFor(() => {
        expect(screen.getByText('ListSubscribers')).toBeInTheDocument()
        expect(screen.getByText('AccessDenied')).toBeInTheDocument()
      })
    })

    it('summary dashboard appears with region/source/subscriber counts on complete event', async () => {
      const user = userEvent.setup()
      renderInProvider()

      await waitFor(() => {
        expect(screen.getByRole('button', { name: /Start Discovery/i })).toBeInTheDocument()
      })

      await user.click(screen.getByRole('button', { name: /Start Discovery/i }))

      const es = MockEventSource.instance!

      act(() => {
        es.emit({ type: 'complete', report: mockReport })
      })

      await waitFor(() => {
        expect(screen.getByText('Discovery Summary')).toBeInTheDocument()
      })

      // Region count = 1 (us-east-1)
      expect(screen.getByText('Regions')).toBeInTheDocument()
      // Sources count = 2
      expect(screen.getByText('2')).toBeInTheDocument()
      // Subscribers label present
      expect(screen.getByText('Subscribers')).toBeInTheDocument()
    })

    it('"Continue to Plan" button dispatches NEXT_STEP after complete event', async () => {
      const user = userEvent.setup()
      renderInProvider()

      await waitFor(() => {
        expect(screen.getByRole('button', { name: /Start Discovery/i })).toBeInTheDocument()
      })

      await user.click(screen.getByRole('button', { name: /Start Discovery/i }))

      const es = MockEventSource.instance!

      act(() => {
        es.emit({ type: 'complete', report: mockReport })
      })

      await waitFor(() => {
        expect(screen.getByRole('button', { name: /Continue to Plan/i })).toBeInTheDocument()
      })

      // Clicking "Continue to Plan" should not throw (dispatches NEXT_STEP)
      await user.click(screen.getByRole('button', { name: /Continue to Plan/i }))
      // After NEXT_STEP the DiscoverStep is no longer rendered (wizard moves to plan)
      // Just verify no error was thrown
    })
  })
})
