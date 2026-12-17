import { useState } from 'react'
import { PageHead } from '../components/PageHead'
import { Segmented } from '../components/Segmented'
import { Empty } from '../components/States'

export function Approvals() {
  return (
    <>
      <PageHead title="Approvals" subtitle="Ads and email sequences waiting for a person to approve" />
      <div className="card">
        <h3>Waiting for approval</h3>
        <Empty>
          Nothing to approve yet. Drafts from the Ad Agent and the Outreach Agent will appear here.
        </Empty>
      </div>
    </>
  )
}

export function Handoffs() {
  return (
    <>
      <PageHead title="Handoff queue" subtitle="Leads waiting for a salesperson" />
      <div className="stack">
        <div className="banner">
          Pricing questions come here at once. The AI never quotes a price: Handoff to salesperson.
        </div>
        <div className="card">
          <h3>Open handoffs</h3>
          <Empty>No handoffs yet. Each one will arrive with a short brief for the salesperson.</Empty>
        </div>
      </div>
    </>
  )
}

const SECTIONS = ['Features', 'FAQs', 'Objection answers']

export function KnowledgeBase() {
  const [section, setSection] = useState(SECTIONS[0])
  return (
    <>
      <PageHead
        title="Knowledge base"
        subtitle="What the agents are allowed to say about CargoFlow, in English and Tamil"
      />
      <div className="card split">
        <div className="opts">
          {SECTIONS.map((s) => (
            <button
              key={s}
              className={s === section ? 'ghost on' : 'ghost'}
              aria-pressed={s === section}
              onClick={() => setSection(s)}
            >
              {s}
            </button>
          ))}
        </div>
        <Empty>
          The editor for “{section}” arrives in a later phase. Pricing questions: Handoff to salesperson.
        </Empty>
      </div>
    </>
  )
}

const TABS = [
  { value: 'consents', label: 'Consents', columns: ['Contact', 'Channel', 'How', 'When'] },
  { value: 'dnd', label: 'DND checks', columns: ['Contact', 'Number', 'Result', 'Checked'] },
  {
    value: 'deletions',
    label: 'Delete requests',
    columns: ['Contact', 'Requested', 'Services done', 'Status'],
  },
] as const

export function Compliance() {
  const [tab, setTab] = useState<(typeof TABS)[number]['value']>('consents')
  const current = TABS.find((t) => t.value === tab) ?? TABS[0]
  return (
    <>
      <PageHead title="Compliance" subtitle="Consent, DND and DPDP delete requests" />
      <div className="card stack">
        <Segmented label="Compliance view" options={TABS} value={tab} onChange={setTab} />
        <div className="tablewrap">
          <table className="tb fit">
            <thead>
              <tr>
                {current.columns.map((c) => (
                  <th key={c} scope="col">
                    {c}
                  </th>
                ))}
              </tr>
            </thead>
          </table>
        </div>
        <Empty>Nothing under “{current.label}” yet.</Empty>
      </div>
    </>
  )
}

const SETTINGS = [
  { label: 'Pricing questions', value: 'Handoff to salesperson' },
  { label: 'Cold calls', value: 'Off' },
  { label: 'Languages', value: 'Tamil + English' },
]

export function Settings() {
  return (
    <>
      <PageHead title="Settings" subtitle="Pipeline-wide switches" />
      <div className="card stack">
        <div className="filters">
          {SETTINGS.map((s) => (
            <label className="field" key={s.label}>
              {s.label}
              <select className="input" disabled>
                <option>{s.value}</option>
              </select>
            </label>
          ))}
        </div>
        <Empty>These settings become editable once the backend supports them.</Empty>
      </div>
    </>
  )
}
