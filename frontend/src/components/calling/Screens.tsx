import { useState } from 'react'
import {
  useCallAction, useCallStats, useInbox, useOutbox, useScores, type Call, type NewLead,
} from '../../api/calling'
import type { Workspace } from '../../api/workspace'
import { Kpi } from '../Kpi'
import { Empty } from '../States'
import { agentName, dayHm, hm, mask, mmss, queueStatus, stamp } from './format'

const Table = ({ head, children }: { head: string[]; children: React.ReactNode }) => (
  <section className="card">
    <div className="tablewrap">
      <table className="tb fit">
        <thead>
          <tr>{head.map((h) => <th key={h} scope="col">{h}</th>)}</tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  </section>
)
const Pill = ({ children, bad }: { children: React.ReactNode; bad?: boolean }) => (
  <span className={`pill ${bad ? 'warn' : ''}`}>{children}</span>
)
const Bars = ({ rows, title }: { rows: { name: string; value: number }[]; title: string }) => {
  const max = Math.max(1, ...rows.map((r) => r.value))
  return (
    <section className="card" aria-label={title}>
      <h3>{title}</h3>
      {rows.length === 0 && <p className="small mut">Nothing logged yet.</p>}
      {rows.map((r) => (
        <div key={r.name} className="wa-bar">
          <span className="small">{r.name}</span>
          <div><i style={{ width: `${(r.value / max) * 100}%` }} /></div>
          <b className="small">{r.value}</b>
        </div>
      ))}
    </section>
  )
}

export function AddLead() {
  const { queue } = useCallAction()
  const [f, setF] = useState({ company: '', contact: '', phone: '', language: '', summary: '' })
  const [consent, setConsent] = useState(false)
  const [asked, setAsked] = useState(false)
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value })
  return (
    <form
      className="card stack"
      onSubmit={(e) => {
        e.preventDefault()
        const lead: NewLead = { ...f, lead_id: `call-${Date.now()}`, consent: consent || null, asked_for_call: asked || null, dnd: null }
        queue.mutate(lead)
        setF({ company: '', contact: '', phone: '', language: '', summary: '' })
      }}
    >
      <h3>Add a lead to call</h3>
      <div className="row">
        <input className="input" required placeholder="Company" value={f.company} onChange={set('company')} />
        <input className="input" placeholder="Contact" value={f.contact} onChange={set('contact')} />
        <input className="input" placeholder="Phone" value={f.phone} onChange={set('phone')} />
        <input className="input" placeholder="Language" value={f.language} onChange={set('language')} />
      </div>
      <input className="input" placeholder="Chat summary (optional)" value={f.summary} onChange={set('summary')} />
      <div className="row small">
        <label><input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} /> Consent on record</label>
        <label><input type="checkbox" checked={asked} onChange={(e) => setAsked(e.target.checked)} /> Lead asked for a call</label>
        <button className="btn" disabled={queue.isPending}>Check permission and queue</button>
      </div>
      <p className="small mut">Neither box ticked means no permission on record: the lead is blocked and passed to Nurture.</p>
    </form>
  )
}

export function QueueTab({ calls }: { calls: Call[] }) {
  const rows = calls.filter((c) => ['queued', 'calling', 'no_answer', 'callback', 'blocked'].includes(c.status))
  return (
    <div className="stack">
      <AddLead />
      {rows.length === 0 ? (
        <Empty>No leads in the queue. Leads the WhatsApp Agent passes here appear on their own.</Empty>
      ) : (
        <Table head={['Lead', 'Phone', 'Requested', 'Language', 'Due by', 'DND', 'Status']}>
          {rows.map((c) => (
            <tr key={c.id}>
              <td>{c.company || c.lead_id}</td>
              <td>{mask(c.phone)}</td>
              <td>{hm(c.created_at)}</td>
              <td>{c.language || '—'}</td>
              <td>{hm(c.due_by)}</td>
              <td>{c.dnd === null ? 'Unknown' : c.dnd ? 'On DND' : 'Clear'}</td>
              <td><Pill bad={c.status === 'blocked'}>{queueStatus(c)}</Pill></td>
            </tr>
          ))}
        </Table>
      )}
      <p className="small mut">Only leads who asked for a call appear here. Cold calling is off.</p>
    </div>
  )
}

export function DashboardTab() {
  const s = useCallStats().data
  if (!s) return <Empty>No call data yet.</Empty>
  return (
    <div className="stack">
      <div className="kpis">
        <Kpi label="Call requests today" value={s.requests_today} note={`${s.requests_today_whatsapp} from the WhatsApp Agent`} />
        <Kpi label="Called within 5 min" value={s.called_in_5min} note={s.on_time_pct === null ? 'no calls yet' : `${s.on_time_pct}% on time`} />
        <Kpi label="Connected" value={s.connected} note={s.connect_rate === null ? 'no calls yet' : `${s.connect_rate}% answered`} />
        <Kpi label="Demos booked" value={s.demos} note={s.demo_rate === null ? 'no connected calls yet' : `${s.demo_rate}% of connected`} />
      </div>
      <div className="grid2">
        <Bars title="Calls by language" rows={s.by_language} />
        <section className="card">
          <h3>Recent calls</h3>
          {s.recent.length === 0 ? <p className="small mut">No calls yet.</p> : (
            <table className="tb fit">
              <thead><tr><th scope="col">Lead</th><th scope="col">Language</th><th scope="col">Outcome</th></tr></thead>
              <tbody>
                {s.recent.map((r, i) => (
                  <tr key={i}><td>{r.company}</td><td>{r.language}</td><td><Pill>{r.outcome}</Pill></td></tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      </div>
    </div>
  )
}

export function RecordingsTab({ calls }: { calls: Call[] }) {
  const act = useCallAction()
  const rows = calls.filter((c) => c.attempts > 0)
  const [picked, setPicked] = useState<number | null>(null)
  if (rows.length === 0) return <Empty>No calls recorded yet.</Empty>
  const cur = rows.find((c) => c.id === (picked ?? rows[0].id)) ?? rows[0]
  return (
    <div className="wa-split">
      <Table head={['Lead', 'Date', 'Length', 'Language', 'Outcome', 'Play']}>
        {rows.map((c) => (
          <tr key={c.id} onClick={() => setPicked(c.id)} className={c.id === cur.id ? 'on' : ''}>
            <td>{c.company || c.lead_id}</td>
            <td>{stamp(c.called_at)}</td>
            <td>{mmss(c.duration_s)}</td>
            <td>{c.language || '—'}</td>
            <td><Pill>{c.outcome_label}</Pill></td>
            <td><button type="button" className="chip" disabled title="No audio in mock mode">Play</button></td>
          </tr>
        ))}
      </Table>
      <section className="card stack" aria-label="Transcript">
        <h3>Transcript</h3>
        {cur.transcript.length === 0 && <p className="small mut">No transcript for this call.</p>}
        {cur.transcript.map((t, i) => (
          <div key={i} className={`wa-msg ${t.who === 'ai' ? 'out' : 'in'}`}><b>{t.who === 'ai' ? 'AI' : 'Lead'}:</b> {t.text}</div>
        ))}
        <p className="small mut">Stored with consent. Delete on request. Audio is not recorded in mock mode.</p>
        <button className="chip" disabled={act.deleteRecording.isPending || cur.transcript.length === 0} onClick={() => act.deleteRecording.mutate(cur.id)}>
          Delete this transcript
        </button>
      </section>
    </div>
  )
}

const REMINDER = { sent: 'Sent', due_soon: 'Due within 24 hours', not_yet: 'Not yet' } as const
export function DemosTab({ calls }: { calls: Call[] }) {
  const rows = calls.filter((c) => c.demo_at)
  if (rows.length === 0) return <Empty>No demos booked yet.</Empty>
  return (
    <Table head={['Lead', 'Slot', 'Owner', 'Calendar', 'Reminder']}>
      {rows.map((c) => (
        <tr key={c.id}>
          <td>{c.company || c.lead_id}</td>
          <td>{dayHm(c.demo_at)}</td>
          <td>{c.demo_owner || 'Not assigned'}</td>
          <td><Pill>{c.demo_calendar === 'held' ? 'Held' : 'Pending'}</Pill></td>
          <td>{c.demo_reminder ? REMINDER[c.demo_reminder] : '—'}</td>
        </tr>
      ))}
    </Table>
  )
}

export function DetailsTab({ calls, data }: { calls: Call[]; data: Workspace }) {
  const scores = useScores().data ?? []
  const [id, setId] = useState<number | null>(null)
  if (calls.length === 0) return <Empty>No leads yet.</Empty>
  const c = calls.find((x) => x.id === (id ?? calls[0].id)) ?? calls[0]
  const score = scores.find((x) => x.lead_id === c.lead_id)?.content
  const line = [c.city, c.industry, c.staff && `${c.staff} staff`].filter(Boolean).join(' · ')
  return (
    <div className="stack">
      <select className="input" value={c.id} onChange={(e) => setId(Number(e.target.value))} aria-label="Lead">
        {calls.map((x) => <option key={x.id} value={x.id}>{x.company || x.lead_id}</option>)}
      </select>
      <div className="grid2">
        <section className="card stack" aria-label="Lead card">
          <h3>{c.company || c.lead_id}</h3>
          {line && <p className="small mut">{line}</p>}
          <div><span className="small mut">Contact</span><br />{c.contact || 'Not given'}{c.role ? `, ${c.role}` : ''}</div>
          <div><span className="small mut">Pain in their own words</span><br />{c.pain ? `“${c.pain}”` : 'Not given yet'}</div>
          <p className="small mut">Consent: {c.consent_note || (c.consent ? 'on file' : c.asked_for_call ? 'asked for a call' : 'none on record')}</p>
        </section>
        <section className="card stack" aria-label="Score">
          <h3>{score ? `Score ${score.total} / 100 (profile scorecard)` : 'Not scored yet'}</h3>
          {!score && <p className="small mut">The Qualifier scores this lead after the call.</p>}
          {score && data.profile.scorecard.map((f) => (
            <div key={f.key} className="wa-bar">
              <span className="small">{f.label}</span>
              <div><i style={{ width: `${((score.factors[f.key] ?? 0) / f.weight) * 100}%` }} /></div>
              <b className="small">{score.factors[f.key] ?? 0}/{f.weight}</b>
            </div>
          ))}
        </section>
      </div>
    </div>
  )
}

export function InputsTab({ calls }: { calls: Call[] }) {
  const items = useInbox().data?.items ?? []
  if (items.length === 0) return <Empty>No leads have been passed to the Calling Agent yet.</Empty>
  const name = (id: string) => calls.find((c) => c.lead_id === id)?.company || id
  return (
    <Table head={['Lead', 'From', 'Reason', 'Received', 'Summary', 'Correlation']}>
      {items.map((i) => (
        <tr key={i.id}>
          <td>{name(i.lead_id)}</td><td>{agentName(i.from)}</td><td>{i.reason}</td>
          <td>{hm(i.received_at)}</td><td>{i.payload?.summary ?? '—'}</td><td>{i.correlation_id.slice(0, 8)}</td>
        </tr>
      ))}
    </Table>
  )
}

const RESULT: Record<string, string> = {
  pending_approval: 'Waiting for approval', pending_delivery: 'Queued to send', sent: 'Delivered', rejected: 'Rejected',
}
export function PassedTab({ calls }: { calls: Call[] }) {
  const rows = useOutbox().data ?? []
  const info = (id: string) => calls.find((c) => c.lead_id === id)
  return (
    <div className="stack">
      {rows.length === 0 ? <Empty>No lead has been passed on yet.</Empty> : (
        <Table head={['Lead', 'To', 'Reason', 'Passed', 'Result', 'Correlation']}>
          {rows.map((r) => (
            <tr key={r.id}>
              <td>{info(r.lead_id)?.company || r.lead_id}</td><td>{agentName(r.to)}</td><td>{r.reason}</td>
              <td>{hm(r.created_at)}</td>
              <td>{RESULT[r.status] ?? r.status}{info(r.lead_id)?.call_summary ? `, ${info(r.lead_id)?.call_summary}` : ''}</td>
              <td>{r.correlation_id.slice(0, 8)}</td>
            </tr>
          ))}
        </Table>
      )}
      <p className="small mut">
        Calling can pass a lead only to the Qualifier, to Nurture, and to the Handoff Agent when a lead asks for a price,
        demo, contract or person, is upset, or two questions go unanswered.
      </p>
    </div>
  )
}

export function ReportsTab() {
  const s = useCallStats().data
  if (!s) return <Empty>No call data yet.</Empty>
  return (
    <div className="stack">
      <div className="kpis">
        <Kpi label="Calls this week" value={s.week_calls} note="Last 7 days" />
        <Kpi label="Average call" value={mmss(s.avg_duration_s)} note="Connected calls" />
        <Kpi label="Demo rate" value={s.demo_rate === null ? '—' : `${s.demo_rate}%`} note="Of connected" />
      </div>
      <Bars title="Calls per day" rows={s.per_day.map((d) => ({ name: d.day, value: d.value }))} />
    </div>
  )
}
