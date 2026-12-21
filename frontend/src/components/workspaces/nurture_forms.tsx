import { useState } from 'react'
import { Empty, Pill, Table, stamp, useAgentGet, useAgentPost, useDecide } from './ui'

export interface NLead {
  lead_id: string; company: string; contact: string; language: string; track: 'normal' | 'long'; step: number
  next_send_at: string | null; status: string; consent: boolean | null; source: string; last_reply: string
}
export interface NMessage {
  id: number; lead_id: string; content: string; day: number; work_item_id: number | null
  status: 'draft' | 'approved' | 'rejected' | 'sent'; sent_at: string | null
}
export interface NReply { id: number; lead_id: string; text: string; routed_to: string; trigger: string | null; at: string | null }
export interface NOptOut { id: number; lead_id: string; reason: string; at: string | null }
export interface NStats {
  leads: number; active: number; long_track: number; sent: number; waiting_approval: number; replies: number
  reply_rate: number | null; opt_outs: number; by_status: { name: string; value: number }[]
  by_track: { name: string; value: number }[]; replies_by_route: { name: string; value: number }[]; adapter: string
}
const A = 'nurture'
export const useLeads = () => useAgentGet<NLead[]>(A, '/nurture/leads', [])
export const useMessages = () => useAgentGet<NMessage[]>(A, '/nurture/messages', [])
export const useReplies = () => useAgentGet<NReply[]>(A, '/nurture/replies', [])
export const useOptOuts = () => useAgentGet<NOptOut[]>(A, '/nurture/opt-outs', [])
export const useStats = () => useAgentGet<NStats | null>(A, '/nurture/stats', null)

const consentText = (c: boolean | null) => (c === null ? 'Unknown' : c ? 'Yes' : 'No')
const ROUTE: Record<string, string> = { qualifier: 'Qualifier (re-score)', handoff: 'Human (Handoff)', opt_out: 'Stopped (opt-out)' }

export function SchedulesTab() {
  const leads = useLeads().data ?? []
  const msgs = useMessages().data ?? []
  const send = useAgentPost<void, { sent: unknown[]; skipped: { lead_id: string; why: string }[]; adapter: string }>(A, () => '/nurture/send-due')
  const next = (id: string) => msgs.find((m) => m.lead_id === id && m.status === 'approved')
  return (
    <div className="stack">
      <section className="card row">
        <button className="btn" disabled={send.isPending} onClick={() => send.mutate()}>Send what is due now</button>
        <span className="small mut">Mock sending: nothing leaves the system. Only consented leads, approved messages, inside business hours.</span>
      </section>
      {send.data && (
        <p className="small" role="status">
          {send.data.sent.length} sent. {send.data.skipped.length > 0 && `Skipped: ${send.data.skipped.map((s) => `${s.lead_id} (${s.why})`).join(', ')}.`}
        </p>
      )}
      {leads.length === 0 ? (
        <Empty>No leads in Nurture yet. Leads the Calling, Qualifier or WhatsApp agents pass here appear on their own.</Empty>
      ) : (
        <Table head={['Lead', 'Track', 'Step', 'Next message', 'Next send', 'Consent', 'Status']}>
          {leads.map((l) => (
            <tr key={l.lead_id}>
              <td>{l.company || l.lead_id}</td>
              <td>{l.track === 'long' ? 'Long nurture' : 'Normal'}</td>
              <td>{l.step}</td>
              <td>{next(l.lead_id)?.content.slice(0, 50) ?? <span className="mut">No approved message</span>}</td>
              <td>{stamp(l.next_send_at)}</td>
              <td>{consentText(l.consent)}</td>
              <td><Pill bad={l.status === 'opted_out'}>{l.status.replace('_', ' ')}</Pill></td>
            </tr>
          ))}
        </Table>
      )}
    </div>
  )
}

export function ContentTab() {
  const msgs = useMessages().data ?? []
  const leads = useLeads().data ?? []
  const add = useAgentPost<{ lead_id: string; content: string; day: number }>(A, () => '/nurture/messages')
  const decide = useDecide(A)
  const [lead, setLead] = useState('')
  const [text, setText] = useState('')
  const [day, setDay] = useState(3)
  return (
    <div className="stack">
      <form className="card stack" aria-label="New follow-up" onSubmit={(e) => { e.preventDefault(); add.mutate({ lead_id: lead, content: text, day }, { onSuccess: () => setText('') }) }}>
        <h3>New follow-up draft</h3>
        <div className="row">
          <select className="input" required value={lead} onChange={(e) => setLead(e.target.value)} aria-label="Lead">
            <option value="">Pick a lead</option>
            {leads.map((l) => <option key={l.lead_id} value={l.lead_id}>{l.company || l.lead_id}</option>)}
          </select>
          <input className="input" type="number" min={1} max={90} value={day} onChange={(e) => setDay(Number(e.target.value))} aria-label="Day" />
        </div>
        <textarea className="input" rows={3} required value={text} onChange={(e) => setText(e.target.value)} placeholder="Follow-up message, no prices" />
        <div className="row"><button className="btn" disabled={add.isPending || !lead || !text}>Save draft for approval</button></div>
        {add.isError && <p className="small" role="alert">{add.error instanceof Error ? add.error.message : 'Could not save.'}</p>}
      </form>
      {msgs.length === 0 ? <Empty>No follow-up messages yet.</Empty> : (
        <Table head={['Lead', 'Day', 'Message', 'Status', '']}>
          {msgs.map((m) => (
            <tr key={m.id}>
              <td>{m.lead_id}</td>
              <td>{m.day}</td>
              <td>{m.content}</td>
              <td><Pill bad={m.status === 'rejected'}>{m.status}</Pill></td>
              <td>
                {m.status === 'draft' && m.work_item_id != null && (
                  <span className="row">
                    <button className="chip" disabled={decide.isPending} onClick={() => decide.mutate({ id: m.work_item_id as number, approve: true })}>Approve</button>
                    <button className="chip" disabled={decide.isPending} onClick={() => decide.mutate({ id: m.work_item_id as number, approve: false })}>Reject</button>
                  </span>
                )}
              </td>
            </tr>
          ))}
        </Table>
      )}
    </div>
  )
}

export function RepliesTab() {
  const rows = useReplies().data ?? []
  const leads = useLeads().data ?? []
  const reply = useAgentPost<{ lead_id: string; text: string }>(A, () => '/nurture/replies')
  const [lead, setLead] = useState('')
  const [text, setText] = useState('')
  return (
    <div className="stack">
      <form className="card stack" aria-label="Log a reply" onSubmit={(e) => { e.preventDefault(); reply.mutate({ lead_id: lead, text }, { onSuccess: () => setText('') }) }}>
        <h3>Log a lead reply</h3>
        <div className="row">
          <select className="input" required value={lead} onChange={(e) => setLead(e.target.value)} aria-label="Reply from">
            <option value="">Reply from</option>
            {leads.map((l) => <option key={l.lead_id} value={l.lead_id}>{l.company || l.lead_id}</option>)}
          </select>
          <input className="input" required value={text} onChange={(e) => setText(e.target.value)} placeholder="What the lead wrote" />
          <button className="btn" disabled={reply.isPending || !lead || !text}>Record reply</button>
        </div>
        <p className="small mut">Sending stops. A price, demo, contract or person request goes to a human; anything else is re-scored by the Qualifier.</p>
      </form>
      {rows.length === 0 ? <Empty>No replies yet.</Empty> : (
        <Table head={['Lead', 'Reply', 'Went to', 'Why', 'When']}>
          {rows.map((r) => (
            <tr key={r.id}>
              <td>{r.lead_id}</td><td>{r.text}</td>
              <td><Pill bad={r.routed_to === 'handoff'}>{ROUTE[r.routed_to] ?? r.routed_to}</Pill></td>
              <td>{r.trigger ? r.trigger.replace('_', ' ') : '—'}</td><td>{stamp(r.at)}</td>
            </tr>
          ))}
        </Table>
      )}
    </div>
  )
}

export function OptOutsTab() {
  const rows = useOptOuts().data ?? []
  const leads = useLeads().data ?? []
  const out = useAgentPost<{ lead_id: string; reason: string }>(A, () => '/nurture/opt-out')
  const [lead, setLead] = useState('')
  const [reason, setReason] = useState('')
  return (
    <div className="stack">
      <form className="card row" aria-label="Record an opt-out" onSubmit={(e) => { e.preventDefault(); out.mutate({ lead_id: lead, reason: reason || 'Asked to stop' }) }}>
        <select className="input" required value={lead} onChange={(e) => setLead(e.target.value)} aria-label="Opted-out lead">
          <option value="">Pick a lead</option>
          {leads.filter((l) => l.status !== 'opted_out').map((l) => <option key={l.lead_id} value={l.lead_id}>{l.company || l.lead_id}</option>)}
        </select>
        <input className="input" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Reason" />
        <button className="btn" disabled={out.isPending || !lead}>Stop messages now</button>
      </form>
      {rows.length === 0 ? <Empty>Nobody has opted out.</Empty> : (
        <Table head={['Lead', 'Reason', 'When']}>
          {rows.map((r) => <tr key={r.id}><td>{r.lead_id}</td><td>{r.reason}</td><td>{stamp(r.at)}</td></tr>)}
        </Table>
      )}
    </div>
  )
}
