import { useState } from 'react'
import { useWizard } from './context/WizardContext'
import DiscoverStep from './components/DiscoverStep'
import PlanStep from './components/PlanStep'
import ExportStep from './components/ExportStep'
import SettingsPanel from './components/SettingsPanel'

const STEPS = [
  { key: 'discover', label: 'Discover', num: 1 },
  { key: 'plan', label: 'Plan', num: 2 },
  { key: 'export', label: 'Export', num: 3 },
] as const

function StepPill({ num, label, active, done }: { num: number; label: string; active: boolean; done: boolean }) {
  return (
    <div className={`flex items-center gap-2 px-4 py-2 rounded-full text-sm font-medium transition-all ${
      active
        ? 'bg-white/20 text-white backdrop-blur-sm ring-1 ring-white/30'
        : done
        ? 'bg-white/10 text-white/80'
        : 'text-white/40'
    }`}>
      <span className={`w-6 h-6 flex items-center justify-center rounded-full text-xs font-bold ${
        active ? 'bg-white text-aws-purple' : done ? 'bg-white/20 text-white' : 'bg-white/10 text-white/40'
      }`}>
        {done ? '✓' : num}
      </span>
      {label}
    </div>
  )
}

export default function App() {
  const { state } = useWizard()
  const [settingsOpen, setSettingsOpen] = useState(false)
  const stepOrder = ['discover', 'plan', 'export']
  const currentIdx = stepOrder.indexOf(state.step)

  return (
    <div className="min-h-screen bg-aws-mist">
      {/* Header with AWS gradient */}
      <header className="bg-aws-gradient-header px-6 py-5">
        <div className="max-w-7xl mx-auto">
          <div className="flex items-center gap-3 mb-4">
            <svg className="w-8 h-8 text-white" viewBox="0 0 24 24" fill="currentColor">
              <path d="M12 2L2 7l10 5 10-5-10-5zM2 17l10 5 10-5M2 12l10 5 10-5" stroke="currentColor" strokeWidth="1.5" fill="none" strokeLinecap="round" strokeLinejoin="round"/>
            </svg>
            <h1 className="text-xl font-semibold text-white tracking-tight">
              sl2cw
              <span className="text-white/60 font-normal ml-2">CloudWatch IaC generator for Security Lake users</span>
            </h1>
            <div className="ml-auto">
              <button
                onClick={() => setSettingsOpen(true)}
                className="flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-white/80 hover:text-white bg-white/10 hover:bg-white/20 rounded-lg transition-all"
                title="Data Source Settings"
              >
                <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.066 2.573c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.573 1.066c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.066-2.573c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z" />
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
                </svg>
                Settings
              </button>
            </div>
          </div>
          <div className="flex gap-2">
            {STEPS.map((s) => (
              <StepPill
                key={s.key}
                num={s.num}
                label={s.label}
                active={state.step === s.key}
                done={currentIdx > stepOrder.indexOf(s.key)}
              />
            ))}
          </div>
        </div>
      </header>

      <main className="max-w-7xl mx-auto px-6 py-8">
        {state.step === 'discover' && <DiscoverStep />}
        {state.step === 'plan' && <PlanStep />}
        {state.step === 'export' && <ExportStep />}
      </main>

      {/* Settings panel */}
      <SettingsPanel open={settingsOpen} onClose={() => setSettingsOpen(false)} />
    </div>
  )
}
