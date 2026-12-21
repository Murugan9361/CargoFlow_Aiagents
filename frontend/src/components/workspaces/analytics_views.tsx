import { Bars, Empty, Kpi, Pill, Table, stamp, useAgentGet, useAgentPost, useDecide, useItems } from './ui'

const A = 'analytics'
interface Stage { stage: string; leads: number | null; conversion_pct: number | null; from: string | null }
export interface Funnel {
  stages: Stage[]
  nurture: number
  biggest_drop: { stage: string; from: string; conversion_pct: number } | null
  unavailable: string[]
}
interface Lost { rows: { lead_id: string; from: string; to: string; reason: string; status: string; created_at: string | null }[]; total: number; by_agent: { name: string; value: number }[]; unavailable: string[] }
interface Fix { title: string; severity: 'high' | 'medium' | 'low'; numbers: string; action: string }

const EMPTY_FUNNEL: Funnel = { stages: [], nurture: 0, biggest_drop: null, unavailable: [] }
const Down = ({ list }: { list: string[] }) =>
  list.length ? <p className="small mut" role="status">Not reachable: {list.join(', ')}. Their numbers are missing, not zero.</p> : null

export function FunnelTab() {
  const f = useAgentGet<Funnel>(A, '/analytics/funnel', EMPTY_FUNNEL).data ?? EMPTY_FUNNEL
  if (f.stages.length === 0) return <Empty>No funnel data yet.</Empty>
  const d = f.biggest_drop
  return (
    <div className="stack">
      <div className="kpis">
        <Kpi label="Biggest drop-off" value={d ? `${d.from} → ${d.stage}` : '—'} note={d ? `${d.conversion_pct}% get through` : 'not enough data'} />
        <Kpi label="Passed to nurture" value={f.nurture} note="long-term follow-up" />
      </div>
      <section className="card" aria-label="Funnel">
        <h3>Funnel</h3>
        {f.stages.map((s) => (
          <div key={s.stage} className="wa-bar">
            <span className="small">{s.stage}</span>
            <div><i style={{ width: `${(s.leads ?? 0) / Math.max(1, ...f.stages.map((x) => x.leads ?? 0)) * 100}%` }} /></div>
            <b className="small">{s.leads ?? 'n/a'}{s.conversion_pct !== null ? ` · ${s.conversion_pct}%` : ''}</b>
          </div>
        ))}
      </section>
      <Down list={f.unavailable} />
    </div>
  )
}

export function AbTab() {
  const ab = useAgentGet<{ tests: { name: string; a: number; b: number }[]; message: string }>(A, '/analytics/ab', { tests: [], message: 'No A/B tests recorded yet.' }).data
  if (!ab || ab.tests.length === 0) return <Empty>{ab?.message ?? 'No A/B tests recorded yet.'}</Empty>
  return (
    <Table head={['Test', 'A', 'B']}>
      {ab.tests.map((t) => <tr key={t.name}><td>{t.name}</td><td>{t.a}</td><td>{t.b}</td></tr>)}
    </Table>
  )
}

export function LostTab() {
  const l = useAgentGet<Lost>(A, '/analytics/lost', { rows: [], total: 0, by_agent: [], unavailable: [] }).data
  if (!l || l.total === 0) return <Empty>No lost or dropped leads reported by the agents.</Empty>
  return (
    <div className="stack">
      <Bars title="Dropped by agent" rows={l.by_agent} />
      <Table head={['Lead', 'From', 'Passed to', 'Reason', 'When']}>
        {l.rows.map((r, i) => (
          <tr key={`${r.lead_id}-${i}`}><td>{r.lead_id}</td><td>{r.from}</td><td><Pill>{r.to}</Pill></td><td>{r.reason || '—'}</td><td>{stamp(r.created_at)}</td></tr>
        ))}
      </Table>
      <Down list={l.unavailable} />
    </div>
  )
}

export function FixTab() {
  const fixes = useAgentGet<Fix[]>(A, '/analytics/fixes', []).data ?? []
  if (fixes.length === 0) return <Empty>Nothing to fix from the numbers so far.</Empty>
  return (
    <ol className="stack" aria-label="Fix list">
      {fixes.map((x, i) => (
        <li key={i} className="card">
          <h3>{i + 1}. {x.title} <Pill bad={x.severity === 'high'}>{x.severity}</Pill></h3>
          <p className="small">{x.numbers}</p>
          <p className="small mut">{x.action}</p>
        </li>
      ))}
    </ol>
  )
}

interface Posted { posted?: boolean; mock?: boolean; note?: string; text?: string }
export function SlackTab() {
  const items = useItems(A, 'report').data ?? []
  const make = useAgentPost<void>(A, () => '/analytics/report')
  const decide = useDecide(A)
  const post = useAgentPost<number>(A, (id) => `/analytics/report/${id}/post`)
  return (
    <div className="stack">
      <div className="row">
        <button className="btn" disabled={make.isPending} onClick={() => make.mutate()}>Build this week's report</button>
        <span className="small mut">A report needs approval before it is posted. Without a Slack webhook it is only recorded as a mock post.</span>
      </div>
      {items.length === 0 ? <Empty>No reports yet.</Empty> : items.map((it) => {
        const c = it.content as Posted
        return (
          <section key={it.id} className="card" aria-label={it.title}>
            <h3>{it.title} <Pill>{it.status}</Pill></h3>
            <pre className="small" style={{ whiteSpace: 'pre-wrap' }}>{c.text ?? ''}</pre>
            {c.note && <p className="small mut">{c.note}</p>}
            <div className="row">
              {it.status === 'draft' && (
                <>
                  <button className="btn" onClick={() => decide.mutate({ id: it.id, approve: true })}>Approve</button>
                  <button className="chip" onClick={() => decide.mutate({ id: it.id, approve: false })}>Reject</button>
                </>
              )}
              {it.status === 'approved' && <button className="btn" disabled={post.isPending} onClick={() => post.mutate(it.id)}>Post to Slack</button>}
            </div>
          </section>
        )
      })}
    </div>
  )
}
