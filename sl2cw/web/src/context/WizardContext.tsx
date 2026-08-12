import { createContext, useContext, useReducer, type ReactNode } from 'react'
import type {
  IdentityInfo,
  DiscoveryReport,
  GenerationPlan,
  IaCFileMetadata,
} from '../types'

// ── State ─────────────────────────────────────────────────────────────────────

export type WizardStep = 'discover' | 'plan' | 'export'

export interface WizardState {
  step: WizardStep
  identity: IdentityInfo | null
  report: DiscoveryReport | null
  plan: GenerationPlan | null
  iacFiles: IaCFileMetadata[]
}

const initialState: WizardState = {
  step: 'discover',
  identity: null,
  report: null,
  plan: null,
  iacFiles: [],
}

// ── Actions ───────────────────────────────────────────────────────────────────

export type WizardAction =
  | { type: 'SET_IDENTITY'; payload: IdentityInfo }
  | { type: 'SET_REPORT'; payload: DiscoveryReport }
  | { type: 'SET_PLAN'; payload: GenerationPlan }
  | { type: 'SET_IAC_FILES'; payload: IaCFileMetadata[] }
  | { type: 'NEXT_STEP' }
  | { type: 'RESET' }

// ── Reducer ───────────────────────────────────────────────────────────────────

const STEP_ORDER: WizardStep[] = ['discover', 'plan', 'export']

function wizardReducer(state: WizardState, action: WizardAction): WizardState {
  switch (action.type) {
    case 'SET_IDENTITY':
      return { ...state, identity: action.payload }

    case 'SET_REPORT':
      return { ...state, report: action.payload }

    case 'SET_PLAN':
      return { ...state, plan: action.payload }

    case 'SET_IAC_FILES':
      return { ...state, iacFiles: action.payload }

    case 'NEXT_STEP': {
      const currentIndex = STEP_ORDER.indexOf(state.step)
      const nextStep = STEP_ORDER[currentIndex + 1] ?? state.step
      return { ...state, step: nextStep }
    }

    case 'RESET':
      return { ...initialState }

    default:
      return state
  }
}

// ── Context ───────────────────────────────────────────────────────────────────

interface WizardContextValue {
  state: WizardState
  dispatch: React.Dispatch<WizardAction>
}

const WizardContext = createContext<WizardContextValue | null>(null)

export function WizardProvider({ children }: { children: ReactNode }) {
  const [state, dispatch] = useReducer(wizardReducer, initialState)
  return (
    <WizardContext.Provider value={{ state, dispatch }}>
      {children}
    </WizardContext.Provider>
  )
}

export function useWizard(): WizardContextValue {
  const ctx = useContext(WizardContext)
  if (!ctx) {
    throw new Error('useWizard must be used inside <WizardProvider>')
  }
  return ctx
}
