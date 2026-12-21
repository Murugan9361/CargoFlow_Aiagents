import { useState, type FormEvent } from 'react'
import type { WorkItem } from '../../chat/api'
import { Bars, Empty, Kpi, Pill, Table, stamp, useAgentGet, useAgentPost, useDecide, useItems, useSaveItem } from './ui'

const A = 'closing'
const text = (i: WorkItem, k: string) => (typeof i.content[k] === 'string' ? (i.content[k] as string) : '')

interface Stats {
  total: number; waiting: number; approved: number; rejected: number; approval_rate: number | null
  kinds: { name: string; value: number }[]
}

function Decide({ item }: { item: WorkItem }) {
  const d = useDecide(A)
  if (item.status !== 'draft') return <Pill bad={item.status === 'rejected'}>{item.status}</Pill>
  return (
    <span className="row">
      <button className="chip" disabled={d.isPending} onClick={() => d.mutate({ id: item.id, approve: true })}>Approve</button>
      <button className="chip" disabled={d.isPending} onClick={() => d.mutate({ id: item.id, approve: false })}>Reject</button>
    </span>
  )
}

export function DraftsTab() {
  const rows = (useAgentGet<WorkItem[]>(A, '/closing/drafts', []).data ?? [])
  if (rows.length === 0) return <Empty>No follow-ups waiting. Drafts made in chat appear here for approval. Nothing is sent without a person.</Empty>
  return (
    <Table head={['Follow-up', 'Lead', 'Text', 'Made', 'Approval']}>
      {rows.map((i) => (
        <tr key={i.id}><td>{i.title}</td><td>{i.lead_id ?? '—'}</td><td>{text(i, 'body')}</td><td>{stamp(i.created_at)}</td><td><Decide item={i} /></td></tr>
      ))}
    </Table>
  )
}

export function ProposalsTab() {
  const rows = useItems(A, 'proposal').data ?? []
  const make = useAgentPost<{ lead_id: string; company: string; summary: string }>(A, () => '/closing/proposals')
  const [f, setF] = useState({ lead_id: '', company: '', summary: '' })
  const submit = (e: FormEvent) => {
    e.preventDefault()
    make.mutate(f, { onSuccess: () => setF({ lead_id: '', company: '', summary: '' }) })
  }
  return (
    <div className="stack">
      <form className="card stack" onSubmit={submit} aria-label="New proposal">
        <h3>New proposal draft</h3>
        <div className="row">
          <input className="input" required placeholder="Lead id" value={f.lead_id} onChange={(e) => setF({ ...f, lead_id: e.target.value })} />
          <input className="input" required placeholder="Company" value={f.company} onChange={(e) => setF({ ...f, company: e.target.value })} />
        </div>
        <textarea className="input" rows={2} placeholder="Summary from the hand-over brief (no prices)" value={f.summary} onChange={(e) => setF({ ...f, summary: e.target.value })} />
        <div className="row">
          <button className="btn" disabled={make.isPending}>Create draft</button>
          {make.isError && <span className="small" role="alert">{(make.error as Error).message}</span>}
        </div>
        <p className="small mut">The price stays “To be added by the salesperson”. The Google Docs link is a mock until Docs is connected.</p>
      </form>
      {rows.length === 0 ? <Empty>No proposals yet.</Empty> : (
        <Table head={['Proposal', 'Lead', 'Price', 'Document', 'Made', 'Approval']}>
          {rows.map((i) => (
            <tr key={i.id}>
              <td>{i.title}</td><td>{i.lead_id ?? '—'}</td><td>{text(i, 'price') || '—'}</td>
              <td><Pill>Mock link</Pill></td><td>{stamp(i.created_at)}</td><td><Decide item={i} /></td>
            </tr>
          ))}
        </Table>
      )}
    </div>
  )
}

/** Templates and objection answers: a list plus a form that saves a draft for approval. */
export function LibraryTab({ kind, noun, field }: { kind: 'template' | 'objection'; noun: string; field: string }) {
  const rows = useItems(A, kind).data ?? []
  const save = useSaveItem(A)
  const [title, setTitle] = useState('')
  const [body, setBody] = useState('')
  const submit = (e: FormEvent) => {
    e.preventDefault()
    save.mutate({ kind, title, content: { [field]: body } }, { onSuccess: () => { setTitle(''); setBody('') } })
  }
  return (
    <div className="stack">
      <form className="card stack" onSubmit={submit} aria-label={`New ${noun}`}>
        <h3>Add {noun}</h3>
        <input className="input" required placeholder="Title" value={title} onChange={(e) => setTitle(e.target.value)} />
        <textarea className="input" required rows={3} placeholder="Text (no prices)" value={body} onChange={(e) => setBody(e.target.value)} />
        <div className="row">
          <button className="btn" disabled={save.isPending}>Save for approval</button>
          {save.isError && <span className="small" role="alert">{(save.error as Error).message}</span>}
        </div>
      </form>
      {rows.length === 0 ? <Empty>No {noun}s yet. Add one above; it needs approval before it is used.</Empty> : (
        <Table head={['Title', 'Text', 'Made', 'Approval']}>
          {rows.map((i) => (
            <tr key={i.id}><td>{i.title}</td><td>{text(i, field)}</td><td>{stamp(i.created_at)}</td><td><Decide item={i} /></td></tr>
          ))}
        </Table>
      )}
    </div>
  )
}

export function ReportsTab() {
  const s = useAgentGet<Stats | null>(A, '/closing/stats', null).data
  if (!s || s.total === 0) return <Empty>Nothing made yet, so there is nothing to report.</Empty>
  return (
    <div className="stack">
      <div className="kpis">
        <Kpi label="Made" value={s.total} note="drafts, proposals, templates, answers" />
        <Kpi label="Waiting for approval" value={s.waiting} note="nothing is sent before approval" />
        <Kpi label="Approved" value={s.approved} note={`${s.rejected} rejected`} />
        <Kpi label="Approval rate" value={s.approval_rate === null ? '—' : `${s.approval_rate}%`} note="of those decided" />
      </div>
      <Bars title="Made by type" rows={s.kinds} />
    </div>
  )
}
