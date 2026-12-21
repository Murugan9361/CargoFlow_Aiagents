/** The Calling Agent page: the same screens as the WhatsApp Agent page, plus the agent's flow diagram. */
import { useState } from 'react'
import { useCalls } from '../api/calling'
import type { Workspace } from '../api/workspace'
import { ChatPanel } from '../chat/ChatPanel'
import { ChatTab } from './calling/Chat'
import { ScriptsTab } from './calling/Scripts'
import {
  DashboardTab, DemosTab, DetailsTab, InputsTab, PassedTab, QueueTab, RecordingsTab, ReportsTab,
} from './calling/Screens'
import { FlowWorkspace } from './FlowWorkspace'

type View =
  | 'chat' | 'dashboard' | 'queue' | 'scripts' | 'recordings' | 'demos' | 'details' | 'inputs' | 'passed' | 'ai' | 'reports' | 'flow'
const MENU: [View, string][] = [
  ['chat', 'Chat'], ['dashboard', 'Dashboard'], ['queue', 'Call queue'], ['scripts', 'Scripts'],
  ['recordings', 'Recordings'], ['demos', 'Booked demos'], ['details', 'Lead details'], ['inputs', 'Lead inputs'],
  ['passed', 'Passed on'], ['ai', 'AI assistant'], ['reports', 'Reports'], ['flow', 'Flow'],
]
const ASK = ['Which leads should I call first today?', 'Summarise yesterday', 'Improve the opening script']

export function CallingWorkspace({ data }: { data: Workspace }) {
  const [view, setView] = useState<View>('chat')
  const calls = useCalls().data ?? []
  return (
    <div className="wa-app">
      <nav className="wa-menu" aria-label="Calling screens">
        {MENU.map(([v, label]) => (
          <button key={v} type="button" className={view === v ? 'on' : ''} aria-current={view === v ? 'page' : undefined} onClick={() => setView(v)}>
            {view === v && <i className="wa-pick" />}
            <span>{label}</span>
          </button>
        ))}
      </nav>
      <div className="wa-main">
        {view === 'chat' && <ChatTab calls={calls} />}
        {view === 'dashboard' && <DashboardTab />}
        {view === 'queue' && <QueueTab calls={calls} />}
        {view === 'scripts' && <ScriptsTab />}
        {view === 'recordings' && <RecordingsTab calls={calls} />}
        {view === 'demos' && <DemosTab calls={calls} />}
        {view === 'details' && <DetailsTab calls={calls} data={data} />}
        {view === 'inputs' && <InputsTab calls={calls} />}
        {view === 'passed' && <PassedTab calls={calls} />}
        {view === 'ai' && (
          <section className="card" aria-label="AI assistant">
            <h3>AI assistant for the Calling agent</h3>
            <ChatPanel agent="calling" examples={ASK} hint="Ask about calls, scripts or leads." />
          </section>
        )}
        {view === 'reports' && <ReportsTab />}
        {view === 'flow' && <FlowWorkspace data={data} />}
      </div>
    </div>
  )
}
