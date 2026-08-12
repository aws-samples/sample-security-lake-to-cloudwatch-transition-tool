import { describe, it, expect, vi } from 'vitest'
import { render, screen, act } from '@testing-library/react'
import { WizardProvider, useWizard } from './WizardContext'
import type { IdentityInfo } from '../types'

function Inspector() {
  const { state, dispatch } = useWizard()
  return (
    <div>
      <span data-testid="step">{state.step}</span>
      <span data-testid="identity">{state.identity?.account_id ?? 'null'}</span>
      <button onClick={() => dispatch({ type: 'NEXT_STEP' })}>next</button>
      <button
        onClick={() =>
          dispatch({
            type: 'SET_IDENTITY',
            payload: { account_id: '123456789012', arn: 'arn:aws:iam::123456789012:user/test', region: 'us-east-1' } satisfies IdentityInfo,
          })
        }
      >
        set-identity
      </button>
      <button onClick={() => dispatch({ type: 'RESET' })}>reset</button>
    </div>
  )
}

describe('WizardContext', () => {
  it('starts on discover step', () => {
    render(<WizardProvider><Inspector /></WizardProvider>)
    expect(screen.getByTestId('step').textContent).toBe('discover')
  })

  it('advances step with NEXT_STEP', () => {
    render(<WizardProvider><Inspector /></WizardProvider>)
    act(() => screen.getByText('next').click())
    expect(screen.getByTestId('step').textContent).toBe('plan')
    act(() => screen.getByText('next').click())
    expect(screen.getByTestId('step').textContent).toBe('export')
  })

  it('does not advance past export', () => {
    render(<WizardProvider><Inspector /></WizardProvider>)
    act(() => screen.getByText('next').click())
    act(() => screen.getByText('next').click())
    act(() => screen.getByText('next').click())
    expect(screen.getByTestId('step').textContent).toBe('export')
  })

  it('stores identity via SET_IDENTITY', () => {
    render(<WizardProvider><Inspector /></WizardProvider>)
    act(() => screen.getByText('set-identity').click())
    expect(screen.getByTestId('identity').textContent).toBe('123456789012')
  })

  it('resets state with RESET', () => {
    render(<WizardProvider><Inspector /></WizardProvider>)
    act(() => screen.getByText('set-identity').click())
    act(() => screen.getByText('next').click())
    act(() => screen.getByText('reset').click())
    expect(screen.getByTestId('step').textContent).toBe('discover')
    expect(screen.getByTestId('identity').textContent).toBe('null')
  })

  it('throws when useWizard is used outside provider', () => {
    const spy = vi.spyOn(console, 'error').mockImplementation(() => {})
    expect(() => render(<Inspector />)).toThrow('useWizard must be used inside <WizardProvider>')
    spy.mockRestore()
  })
})
