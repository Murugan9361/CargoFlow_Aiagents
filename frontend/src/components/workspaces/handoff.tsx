/** The Handoff Agent's screens: queue, briefs, owners and rules, escalations, reports. */
import { useState } from 'react'
import type { Workspace } from '../../api/workspace'
import { ChatPanel } from '../../chat/ChatPanel'
import type { Tab } from './shell'
import { Bars, Empty, Kpi, Pill, Table, stamp, useAgentGet, useAgentPost } from './ui'

const A = 'handoff'
interface Brief {
  company: string
  contact: { name: string; role: string; phone: string; email: string }
  location: string
  score: number | null
  score_reasons: string[]
  pains_in_their_words: string[]
  recording_link: string
  next_step: string
  language?: string
  pricing: string
}
export interface Assignment {
  lead_id: string
  team: string
  owner: string | null
  status: 'assigned' | 'picked_up' | 'escalated'
  brief: Brief
  lead_message: string
  deadline_at: string | null
  escalate_at: string | null
  created_at: string | null
  picked_up_at: string | null
  escalated_at: string | null
}
interface Stats {
  total: number
  waiting: number
  picked_up: number
  escalated: number
  pickup_minutes: number
  escalate_after_minutes?: number
  picked_in_time: number
  pickup_in_time_pct: number | null
  by_owner: { name: string; value: number }[]
  per_day: { day: string; value: number }[]
}
interface Rules {
  timezone: string
  work_start: string
  work_end: string
  response_minutes: number
  next_day_deadline: string
  escalate_after_minutes: number
  demo_minutes: number
  teams: { key: string; name: string; members: string[] }[]
  home_region: { states: string[]; cities: string[]; team: string }
  sales_head: { name: string; slack_channel: string }
  slack_channel: string
  rule_text: string
}
interface Esc {
  overdue: Assignment[]
  triggered: { lead_id: string; from: string; trigger: string; reason: string; status: string; received_at: string }[]
}
const label = (s: Assignment['status']) => ({ assigned: 'Waiting for pickup', picked_up: 'Picked up', escalated: 'Sales head alerted' })[s]
const utc = (iso: string | null) => (iso ? new Date(/[Z+]/.test(iso.slice(10)) ? iso : `${iso}Z`).getTime() : null)
const mins = (ms: number) => Math.round(ms / 60000)
const useAssignments = () => useAgentGet<Assignment[]>(A, '/assignments', [])
const useEsc = () => useAgentGet<Esc>(A, '/handoff/escalations', { overdue: [], triggered: [] })
const AGENTS: Record<string, string> = { calling: 'Calling', whatsapp: 'WhatsApp', nurture: 'Nurture', outreach: 'Outreach', qualifier: 'Qualifier' }
const trig: Record<string, string> = {
  asks_price: 'Asked about price', asks_demo: 'Asked for a demo', asks_contract: 'Asked about a contract',
  asks_person: 'Asked for a person', upset: 'Upset', unanswered: 'Two questions unanswered',
}
const trigText = (t: string) => trig[t] ?? t
const left = (r: Assignment) => {
  const d = utc(r.deadline_at)
  if (d === null || r.status === 'picked_up') return ''
  const m = mins(d - Date.now())
  return m >= 0 ? ` (${m} min left)` : ` (overdue ${-m} min)`
}
const tone = (s: Assignment['status']) => (s === 'escalated' ? 'warn' : '')

function Queue() {
  const rows = useAssignments().data ?? []
  const pick = useAgentPost<{ lead_id: string; owner?: string }>(A, (b) => `/assignments/${b.lead_id}/pickup`)
  const esc = useEsc().data
  const [owner, setOwner] = useState('')
  const trigFor = new Map((esc?.triggered ?? []).map((t) => [t.lead_id, t.trigger]))
  const today = new Date().toDateString()
  const doneToday = rows.filter((r) => r.picked_up_at && new Date(utc(r.picked_up_at) as number).toDateString() === today)
  const avg = doneToday.length ? mins(doneToday.reduce((n, r) => n + ((utc(r.picked_up_at) as number) - (utc(r.created_at) as number)), 0) / doneToday.length) : null
  if (rows.length === 0) return <Empty>No leads handed over yet. Leads the Qualifier passes here appear on their own.</Empty>
  return (
    <div className="stack">
      <div className="kpis">
        <Kpi label="Waiting for pickup" value={rows.filter((r) => r.status === 'assigned').length} note="Due within 15 minutes" />
        <Kpi label="Picked up today" value={doneToday.length} note={avg === null ? 'none yet' : `Average ${avg} min`} />
        <Kpi label="Passed 30 minutes" value={rows.filter((r) => r.status === 'escalated').length} note="Alert sent to sales head" />
      </div>
      <input className="input" value={owner} onChange={(e) => setOwner(e.target.value)} placeholder="Your name (used when you pick up)" aria-label="Your name" />
      <Table head={['Lead', 'From', 'Owner', 'Deadline', 'Status', '']}>
        {rows.map((r) => (
          <tr key={r.lead_id}>
            <td>{r.brief.company}</td>
            <td>{trigFor.has(r.lead_id) ? `Escalation: ${trigText(trigFor.get(r.lead_id) as string).toLowerCase()}` : 'Qualifier'}</td>
            <td>{r.owner ?? 'Team queue'}</td>
            <td>{stamp(r.deadline_at)}{left(r)}</td>
            <td><Pill bad={tone(r.status) === 'warn'}>{label(r.status)}</Pill></td>
            <td>
              {r.status !== 'picked_up' && (
                <button className="chip" disabled={pick.isPending} onClick={() => pick.mutate({ lead_id: r.lead_id, owner: owner || undefined })}>Pick up</button>
              )}
            </td>
          </tr>
        ))}
      </Table>
      {pick.isError && <p role="alert" className="small">Could not pick up this lead.</p>}
    </div>
  )
}

function Chat() {
  const rows = useAssignments().data ?? []
  const pick = useAgentPost<{ lead_id: string }>(A, (b) => `/assignments/${b.lead_id}/pickup`)
  const [q, setQ] = useState('')
  const [sel, setSel] = useState<string | null>(null)
  if (rows.length === 0) return <Empty>No handoffs yet. Leads from the Qualifier and escalations from the other agents appear here.</Empty>
  const list = rows.filter((r) => `${r.brief.company} ${r.lead_id}`.toLowerCase().includes(q.toLowerCase()))
  const cur = list.find((r) => r.lead_id === sel) ?? list[0]
  const b = cur?.brief
  return (
    <div className="stack">
      <input className="input" placeholder="Name or lead id" aria-label="Search handoffs" value={q} onChange={(e) => setQ(e.target.value)} />
      <div className="grid2">
        <section className="card" aria-label="Handoffs">
          <h3>Handoffs</h3>
          {list.map((r) => (
            <button key={r.lead_id} type="button" className={`qrow ${cur?.lead_id === r.lead_id ? 'on' : ''}`} onClick={() => setSel(r.lead_id)}>
              <span><b>{r.brief.company}</b><br /><span className="small mut">{r.brief.score !== null ? `Score ${r.brief.score}` : 'Escalation'}{left(r)}</span></span>
              <Pill bad={r.status === 'escalated'}>{label(r.status)}</Pill>
            </button>
          ))}
        </section>
        <section className="card stack" aria-label="Handoff detail">
          {!cur ? <Empty>No handoff matches.</Empty> : (
            <>
              <h3>{b.company}</h3>
              {cur.lead_message && <p className="bubble">{cur.lead_message}</p>}
              <p className="bubble ai">
                {cur.owner ? `Assigned to ${cur.owner}` : `In the ${cur.team} team queue`}. Brief attached: company, contact, score with reasons,
                pains in the lead's own words, next step. Alerts and the demo slot are mock: nothing is sent.
              </p>
              <p className="bubble ai">{cur.status === 'picked_up' ? 'A person has this lead. Automation is paused for it.' : `Call by ${stamp(cur.deadline_at)}${left(cur)}.`}</p>
              {cur.status !== 'picked_up' && (
                <div className="row"><button className="btn" disabled={pick.isPending} onClick={() => pick.mutate({ lead_id: cur.lead_id })}>Pick up</button></div>
              )}
            </>
          )}
        </section>
      </div>
    </div>
  )
}

function Briefs() {
  const rows = useAssignments().data ?? []
  const [sel, setSel] = useState<string | null>(null)
  if (rows.length === 0) return <Empty>No briefs yet. One is written for every lead handed over.</Empty>
  const cur = rows.find((r) => r.lead_id === sel) ?? rows[0]
  const b = cur.brief
  const item = (k: string, v: string) => <tr key={k}><td>{k}</td><td>{v}</td></tr>
  return (
    <div className="grid2">
      <section className="card" aria-label="Briefs">
        <h3>Briefs</h3>
        {rows.map((r) => (
          <button key={r.lead_id} type="button" className={`qrow ${cur.lead_id === r.lead_id ? 'on' : ''}`} onClick={() => setSel(r.lead_id)}>
            <b>{r.brief.company}</b><Pill>{r.status === 'picked_up' ? 'Picked up' : 'Sent'}</Pill>
          </button>
        ))}
      </section>
      <section className="card" aria-label={`Brief ${b.company}`}>
        <div className="row"><h3>One-page brief: {b.company}</h3><span className="small mut">Owner: {cur.owner ?? 'Team queue'}</span></div>
        <div className="tablewrap">
          <table className="tb fit">
            <thead><tr><th scope="col">Item</th><th scope="col">Detail</th></tr></thead>
            <tbody>
              {item('Company', `${b.company}${b.location ? ` · ${b.location}` : ''}`)}
              {item('Contact', [b.contact.name, b.contact.role, b.contact.phone, b.contact.email].filter(Boolean).join(', ') || 'not provided')}
              {item('Score', b.score === null ? 'not provided' : `${b.score} / 100: ${b.score_reasons.join(', ')}`)}
              {item('Pains, in their words', b.pains_in_their_words.map((p) => `“${p}”`).join(' ') || 'not provided')}
              {item('Call recording', b.recording_link)}
              {item('Next step agreed', b.next_step)}
              {item('Language', b.language ?? 'not provided')}
            </tbody>
          </table>
        </div>
        <p className="small mut">{b.pricing}</p>
      </section>
    </div>
  )
}

function Owners() {
  const r = useAgentGet<Rules | null>(A, '/handoff/rules', null).data
  if (!r) return <Empty>Rules are not available yet.</Empty>
  const people = r.teams.flatMap((t) => t.members.map((m) => ({ name: m, team: t.name })))
  const rule = (k: string, v: string) => <p key={k} className="row"><span>{k}</span><b>{v}</b></p>
  return (
    <div className="grid2">
      <section className="card">
        <h3>Salespeople</h3>
        {people.length === 0 ? (
          <p className="small mut">No salespeople are listed. Every lead waits in its team queue until someone is added in the service configuration.</p>
        ) : (
          <Table head={['Name', 'Team']}>{people.map((p) => <tr key={p.name}><td>{p.name}</td><td>{p.team}</td></tr>)}</Table>
        )}
        <Table head={['Team', 'How a lead gets here']}>
          {r.teams.map((t) => (
            <tr key={t.key}><td>{t.name}</td><td>{t.key === r.home_region.team ? `Home region: ${r.home_region.states.join(', ')}` : 'Everyone else, shared in turn'}</td></tr>
          ))}
        </Table>
      </section>
      <section className="card">
        <h3>Assignment rules</h3>
        {rule('Region match', 'Team for that region')}
        {rule('Otherwise', 'Round-robin')}
        {rule('Response time', `${r.response_minutes} minutes`)}
        {rule('Business hours', `${r.work_start} to ${r.work_end}`)}
        {rule('After hours', `By ${r.next_day_deadline} next working day`)}
        {rule(`No pickup in ${r.escalate_after_minutes} minutes`, `Alert ${r.sales_head.name}`)}
        <p className="small mut">Read-only here. Alerts go to {r.slack_channel} (mock, nothing is sent).</p>
      </section>
    </div>
  )
}

function Escalations() {
  const e = useEsc().data ?? { overdue: [], triggered: [] }
  const check = useAgentPost<object>(A, () => '/assignments/check-escalations')
  const overdue = new Set(e.overdue.map((o) => o.lead_id))
  return (
    <div className="stack">
      <section className="card">
        <div className="row">
          <h3>Escalations ({e.triggered.length} raised, {e.overdue.length} overdue)</h3>
          <button className="btn" disabled={check.isPending} onClick={() => check.mutate({})}>Check now</button>
        </div>
        <p className="small mut">Go to Handoff at once, whatever the score.</p>
        {e.triggered.length === 0 && e.overdue.length === 0 ? <Empty>Nothing escalated.</Empty> : (
          <Table head={['Lead', 'From agent', 'Trigger', 'Received', 'Status']}>
            {e.triggered.map((t, i) => (
              <tr key={i}>
                <td>{t.lead_id}</td><td>{AGENTS[t.from] ?? t.from}</td><td>{trigText(t.trigger)}</td><td>{stamp(t.received_at)}</td>
                <td><Pill bad={overdue.has(t.lead_id)}>{overdue.has(t.lead_id) ? 'Overdue' : 'Waiting'}</Pill></td>
              </tr>
            ))}
            {e.overdue.filter((o) => !e.triggered.some((t) => t.lead_id === o.lead_id)).map((o) => (
              <tr key={o.lead_id}><td>{o.brief.company}</td><td>Qualifier</td><td>No pickup in time</td><td>{stamp(o.created_at)}</td><td><Pill bad>Overdue</Pill></td></tr>
            ))}
          </Table>
        )}
      </section>
      <p className="small mut">Triggers: price, demo, contract, person, upset, or two unanswered questions. No price is quoted by the agent.</p>
    </div>
  )
}

function Reports() {
  const rows = useAssignments().data ?? []
  const s = useAgentGet<Stats | null>(A, '/handoff/stats', null).data
  const esc = useEsc().data
  if (!s || s.total === 0) return <Empty>No hand-overs yet, so there is nothing to report.</Empty>
  const week = rows.filter((r) => (utc(r.created_at) ?? 0) > Date.now() - 7 * 864e5)
  const done = rows.filter((r) => r.picked_up_at && r.created_at)
  const avg = done.length ? mins(done.reduce((n, r) => n + ((utc(r.picked_up_at) as number) - (utc(r.created_at) as number)), 0) / done.length) : null
  const escIds = new Set((esc?.triggered ?? []).map((t) => t.lead_id))
  const fromEsc = rows.filter((r) => escIds.has(r.lead_id)).length
  const per = new Map<string, number[]>()
  done.forEach((r) => per.set(r.owner ?? 'Team queue', [...(per.get(r.owner ?? 'Team queue') ?? []), mins((utc(r.picked_up_at) as number) - (utc(r.created_at) as number))]))
  return (
    <div className="stack">
      <div className="kpis">
        <Kpi label="Handoffs this week" value={week.length} note="Qualifier and escalations" />
        <Kpi label="Within 15 minutes" value={s.pickup_in_time_pct === null ? '—' : `${s.pickup_in_time_pct}%`} note={`${s.picked_in_time} of ${s.picked_up} picked up`} />
        <Kpi label="Average pickup" value={avg === null ? '—' : `${avg} min`} note="From hand-over to pick-up" />
        <Kpi label="Escalated to sales head" value={s.escalated} note={`Past ${s.escalate_after_minutes ?? 30} minutes`} />
      </div>
      <div className="grid2">
        <Bars title="Handoffs by source" rows={[{ name: 'Qualifier score', value: rows.length - fromEsc }, { name: 'Escalations', value: fromEsc }]} />
        <section className="card">
          <h3>By salesperson</h3>
          {per.size === 0 ? <p className="small mut">Nobody has picked up a lead yet.</p> : (
            <table className="tb fit">
              <thead><tr><th scope="col">Name</th><th scope="col">Picked up</th><th scope="col">Avg pickup</th></tr></thead>
              <tbody>
                {[...per.entries()].map(([n, v]) => <tr key={n}><td>{n}</td><td>{v.length}</td><td>{Math.round(v.reduce((a, b) => a + b, 0) / v.length)} min</td></tr>)}
              </tbody>
            </table>
          )}
        </section>
      </div>
    </div>
  )
}

const ASK = ['Which handoffs are about to miss the 15-minute rule?', 'Remind owners', 'Summarise today']

export function handoffTabs(_data: Workspace): Tab[] {
  return [
    { id: 'chat', label: 'Chat', render: () => <Chat /> },
    { id: 'queue', label: 'Handoff queue', render: () => <Queue /> },
    { id: 'briefs', label: 'Briefs', render: () => <Briefs /> },
    { id: 'owners', label: 'Owners and rules', render: () => <Owners /> },
    { id: 'esc', label: 'Escalations', render: () => <Escalations /> },
    {
      id: 'ai', label: 'AI assistant',
      render: () => (
        <section className="card" aria-label="AI assistant">
          <h3>AI assistant for the Handoff agent</h3>
          <ChatPanel agent={A} examples={ASK} hint="Ask about handoffs, owners or briefs" />
        </section>
      ),
    },
    { id: 'reports', label: 'Reports', render: () => <Reports /> },
  ]
}
