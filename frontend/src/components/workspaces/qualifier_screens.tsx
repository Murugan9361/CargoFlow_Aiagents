import { useMemo, useState } from 'react'
import { ChatPanel } from '../../chat/ChatPanel'
import { Bars, Empty, Kpi, Pill, Table, stamp } from './ui'
import {
  useOverride, useQInbox, useRules, useScoreLead, useScoreRows, useScoreStats, useSendTo, type Rules, type ScoreRow,
} from './qualifier_data'

const AGENT: Record<string, string> = { calling: 'Calling', whatsapp: 'WhatsApp', nurture: 'Nurture', outreach: 'Outreach', research: 'Research' }
const sourceText = (s: string) => (s ? AGENT[s] ?? s : '—')
const routeText = (r: { route: string | null; track: string | null }) =>
  r.route === 'handoff' ? 'Handoff Agent' : r.track === 'long_nurture' ? 'Long nurture' : r.route ? 'Nurture Agent' : '—'
const tone = (n: number, r: Rules | null) =>
  r && n >= r.thresholds.hand_over ? 'sc-hi' : r && n >= r.thresholds.nurture ? 'sc-mid' : 'sc-lo'
const Score = ({ n, rules }: { n: number; rules: Rules | null }) => <span className={`sc ${tone(n, rules)}`}>{n}</span>
const latestPerLead = (rows: ScoreRow[]) => {
  const seen = new Set<string>()
  return rows.filter((r) => (seen.has(r.lead_id ?? '') ? false : (seen.add(r.lead_id ?? ''), true)))
}

function ScoreForm() {
  const rules = useRules().data
  const save = useScoreLead()
  const [lead, setLead] = useState('')
  const [notes, setNotes] = useState('')
  const [pts, setPts] = useState<Record<string, number>>({})
  if (!rules) return null
  const sum = rules.scorecard.reduce((n, f) => n + Math.min(pts[f.key] ?? 0, f.weight), 0)
  return (
    <details className="card">
      <summary>Score a lead by hand</summary>
      <form className="stack" aria-label="Score a lead" onSubmit={(e) => { e.preventDefault(); save.mutate({ lead_id: lead, factors: pts, notes }) }}>
        <input className="input" required placeholder="Lead id" value={lead} onChange={(e) => setLead(e.target.value)} />
        <div className="grid2">
          {rules.scorecard.map((f) => (
            <label key={f.key} className="small">
              {f.label} (0 to {f.weight})
              <input className="input" type="number" min={0} max={f.weight} value={pts[f.key] ?? ''}
                onChange={(e) => setPts({ ...pts, [f.key]: Number(e.target.value) })} />
            </label>
          ))}
        </div>
        <input className="input" placeholder="One line on why (no prices)" value={notes} onChange={(e) => setNotes(e.target.value)} />
        <div className="row">
          <b>Total {sum}/100</b>
          <button className="btn" disabled={save.isPending || !lead}>Score and route</button>
          {save.isError && <span className="small" role="alert">{(save.error as Error).message}</span>}
        </div>
      </form>
    </details>
  )
}

const FILTERS = ['All', '70+ sales-ready', 'Below 70', 'Below 40'] as const
export function ScoredTab() {
  const rules = useRules().data ?? null
  const all = latestPerLead(useScoreRows().data ?? [])
  const [f, setF] = useState<(typeof FILTERS)[number]>('All')
  const hi = rules?.thresholds.hand_over ?? 70
  const lo = rules?.thresholds.nurture ?? 40
  const rows = all.filter((r) => f === 'All' || (f === FILTERS[1] ? r.total >= hi : f === 'Below 70' ? r.total < hi : r.total < lo))
  return (
    <div className="stack">
      <div className="row" role="group" aria-label="Filter by score">
        {FILTERS.map((x) => (
          <button key={x} type="button" className={`chip ${f === x ? 'on' : ''}`} aria-pressed={f === x} onClick={() => setF(x)}>
            {x === FILTERS[1] ? `${hi}+ sales-ready` : x === 'Below 70' ? `Below ${hi}` : x === 'Below 40' ? `Below ${lo}` : x}
          </button>
        ))}
      </div>
      {rows.length === 0 ? <Empty>No leads scored yet. Leads other agents pass here appear in Chat; score them there or by hand below.</Empty> : (
        <Table head={['Lead', 'Source', 'Score', 'Route', 'Last touch', 'Reason']}>
          {rows.map((r) => (
            <tr key={r.id}>
              <td>{r.lead_id || '—'}</td><td>{sourceText(r.source)}</td><td><Score n={r.total} rules={rules} /></td>
              <td>{routeText(r)}</td><td>{stamp(r.created_at)}</td><td>{r.notes || '—'}</td>
            </tr>
          ))}
        </Table>
      )}
      <ScoreForm />
    </div>
  )
}

/** Leads on the left (scored ones and ones still waiting), the picked lead's breakdown and actions on the right. */
export function ChatTab() {
  const rules = useRules().data ?? null
  const scored = latestPerLead(useScoreRows().data ?? [])
  const waiting = (useQInbox().data?.items ?? []).filter((i) => i.status === 'waiting')
  const sendTo = useSendTo()
  const override = useOverride()
  const [q, setQ] = useState('')
  const [pick, setPick] = useState<string | null>(null)
  const [newTotal, setNewTotal] = useState('')
  const [why, setWhy] = useState('')
  const [asking, setAsking] = useState(false)
  const list = useMemo(() => {
    const ids = new Set(scored.map((r) => r.lead_id))
    const pending = waiting.filter((w) => !ids.has(w.lead_id))
    return [
      ...scored.map((r) => ({ id: r.lead_id ?? '', sub: sourceText(r.source), score: r.total })),
      ...pending.map((w) => ({ id: w.lead_id, sub: `${sourceText(w.from)}, not scored yet`, score: null as number | null })),
    ].filter((x) => x.id.toLowerCase().includes(q.toLowerCase()))
  }, [scored, waiting, q])
  const cur = list.find((x) => x.id === pick) ?? list[0]
  const row = scored.find((r) => r.lead_id === cur?.id)
  const inbox = waiting.find((w) => w.lead_id === cur?.id)
  if (list.length === 0 && !q) return <Empty>No leads yet. Leads the Calling, WhatsApp or Nurture agents pass here appear on their own.</Empty>
  return (
    <div className="stack">
      <p className="small mut">Every lead passed here is scored against the Business Profile scorecard. A missing factor scores 0.</p>
      <input className="input" placeholder="Lead id" aria-label="Search leads" value={q} onChange={(e) => setQ(e.target.value)} />
      <div className="grid2">
        <section className="card" aria-label="Leads">
          <h3>Leads</h3>
          {list.map((x) => (
            <button key={x.id} type="button" className={`qrow ${cur?.id === x.id ? 'on' : ''}`} onClick={() => setPick(x.id)}>
              <span><b>{x.id}</b><br /><span className="small mut">{x.sub}</span></span>
              {x.score !== null && <Score n={x.score} rules={rules} />}
            </button>
          ))}
        </section>
        <section className="card stack" aria-label="Lead score">
          {!cur ? <Empty>No lead matches.</Empty> : (
            <>
              <h3>{cur.id}</h3>
              {inbox?.payload.summary && <p className="bubble">{inbox.payload.summary}</p>}
              {row ? (
                <>
                  <p className="bubble ai">
                    <b>Score {row.total} / 100.</b>{' '}
                    {rules?.scorecard.map((f) => `${f.label.toLowerCase()} ${row.factors[f.key] ?? 0}/${f.weight}`).join(', ')}.
                    {row.unknown.length > 0 && ` Not known yet: ${row.unknown.join(', ')}.`}
                  </p>
                  <p className="bubble ai">
                    Next action: {row.route === 'handoff' ? 'route to Handoff Agent' : 'route to Nurture Agent'} (
                    {row.route === 'handoff' ? `score ${rules?.thresholds.hand_over ?? 70}+` : row.track === 'long_nurture' ? 'long track' : 'normal track'}).
                    {row.notes && ` Reason: ${row.notes}`}
                  </p>
                  <div className="row">
                    <button className="btn" disabled={sendTo.isPending} onClick={() => sendTo.mutate({ lead_id: cur.id, to: 'handoff' })}>Send to Handoff</button>
                    <button className="chip" disabled={sendTo.isPending} onClick={() => sendTo.mutate({ lead_id: cur.id, to: 'nurture' })}>Send to Nurture</button>
                    <button className="chip" onClick={() => setAsking(!asking)}>Override score (reason needed)</button>
                  </div>
                  {asking && (
                    <form className="row" onSubmit={(e) => { e.preventDefault(); override.mutate({ lead_id: cur.id, new_total: Number(newTotal), reason: why }) }}>
                      <input className="input" type="number" min={0} max={100} required placeholder="New score" value={newTotal} onChange={(e) => setNewTotal(e.target.value)} />
                      <input className="input" required minLength={5} placeholder="Reason (kept in the audit log)" value={why} onChange={(e) => setWhy(e.target.value)} />
                      <button className="btn" disabled={override.isPending}>Ask for approval</button>
                      {override.isSuccess && <span className="small">Saved as a draft. It changes nothing until a person approves it.</span>}
                      {override.isError && <span className="small" role="alert">{(override.error as Error).message}</span>}
                    </form>
                  )}
                  {sendTo.isError && <p className="small" role="alert">{(sendTo.error as Error).message}</p>}
                </>
              ) : (
                <p className="small mut">Not scored yet. Open “Scored leads”, then “Score a lead by hand”, or ask the AI assistant to score it from the conversation.</p>
              )}
            </>
          )}
        </section>
      </div>
    </div>
  )
}

export function HistoryTab() {
  const rules = useRules().data ?? null
  const rows = useScoreRows().data ?? []
  const leads = latestPerLead(rows)
  const [pick, setPick] = useState<string | null>(null)
  if (rows.length === 0) return <Empty>No score history yet.</Empty>
  const cur = leads.find((r) => r.lead_id === pick) ?? leads[0]
  const mine = rows.filter((r) => r.lead_id === cur.lead_id).reverse()
  return (
    <div className="grid2">
      <section className="card" aria-label="Lead">
        <h3>Lead</h3>
        {leads.map((r) => (
          <button key={r.id} type="button" className={`qrow ${cur.lead_id === r.lead_id ? 'on' : ''}`} onClick={() => setPick(r.lead_id)}>
            <b>{r.lead_id || '—'}</b><Score n={r.total} rules={rules} />
          </button>
        ))}
      </section>
      <section className="card">
        <h3>Score history: {cur.lead_id || '—'}</h3>
        <div className="tablewrap">
          <table className="tb fit">
            <thead><tr><th scope="col">When</th><th scope="col">Trigger</th><th scope="col">Old</th><th scope="col">New</th><th scope="col">Why</th></tr></thead>
            <tbody>
              {mine.map((r) => (
                <tr key={r.id}><td>{stamp(r.created_at)}</td><td>{r.trigger || 'Scored'}</td><td>{r.previous.length ? r.previous[r.previous.length - 1] : 0}</td><td>{r.total}</td><td>{r.notes || '—'}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="small mut">Every score and its reason is kept. Rescoring never overwrites history.</p>
      </section>
    </div>
  )
}

export function ScorecardTab() {
  const rules = useRules().data
  if (!rules) return <Empty>The scorecard is not available yet.</Empty>
  const total = rules.scorecard.reduce((n, f) => n + f.weight, 0)
  const t = rules.thresholds
  return (
    <div className="grid2">
      <section className="card">
        <div className="row"><h3>Scorecard (active business profile)</h3><Pill>{`Weights total ${total}`}</Pill></div>
        <div className="tablewrap">
          <table className="tb fit">
            <thead><tr><th scope="col">Factor</th><th scope="col">What earns the points</th><th scope="col">Points</th></tr></thead>
            <tbody>{rules.scorecard.map((f) => <tr key={f.key}><td>{f.label}</td><td>{f.hint || '—'}</td><td>{f.weight}</td></tr>)}</tbody>
          </table>
        </div>
        <p className="small mut">Consent is a gate, not points: no consent means no outbound contact. From the “{rules.profile.name}” profile.</p>
      </section>
      <section className="card">
        <h3>Thresholds</h3>
        <p className="row"><span>Sales-ready</span><b>{t.hand_over}+</b></p>
        <p className="row"><span>Nurture</span><b>Below {t.hand_over}</b></p>
        <p className="row"><span>Long nurture</span><b>Below {t.nurture}</b></p>
        <p className="small mut">Read-only here. Weights and thresholds are edited in the Business Profile; publishing and roll-back arrive with that page.</p>
      </section>
    </div>
  )
}

export function RulesTab() {
  const rules = useRules().data
  if (!rules) return <Empty>The routing rules are not available yet.</Empty>
  const { hand_over: hi, nurture: lo } = rules.thresholds
  const cards = [
    ['sc-hi', `Score ${hi}+ to Handoff Agent`, 'Qualified lead goes to a salesperson'],
    ['sc-mid', `Below ${hi} to Nurture Agent`, 'Keep warming with follow-ups'],
    ['sc-lo', `Below ${lo} to Long nurture`, 'Slow, low-frequency follow-up'],
  ]
  return (
    <div className="stack">
      <div className="grid3">
        {cards.map(([c, h, s]) => <section key={h} className={`card rulecard ${c}`}><b>{h}</b><p className="small mut">{s}</p></section>)}
      </div>
      <Table head={['Rule', 'Trigger', 'Goes to', 'Mode']}>
        <tr><td>Sales-ready</td><td>Score {hi} or more</td><td>Handoff Agent</td><td>Auto</td></tr>
        <tr><td>Keep warm</td><td>Score below {hi}</td><td>Nurture Agent</td><td>Auto</td></tr>
        <tr><td>Long nurture</td><td>Score below {lo}</td><td>Nurture (slow rhythm)</td><td>Auto</td></tr>
        <tr><td>Re-score</td><td>Reply from Nurture Agent</td><td>Back to the Qualifier</td><td>Auto</td></tr>
        <tr><td>Manual override</td><td>Person changes a score</td><td>Needs a reason, audit logged</td><td>Needs approval</td></tr>
      </Table>
    </div>
  )
}

export function AssistantTab({ examples }: { examples: string[] }) {
  return (
    <section className="card" aria-label="AI assistant">
      <h3>AI assistant for the Qualifier agent</h3>
      <ChatPanel agent="qualifier" examples={examples} hint="Ask about scores, routing or leads" />
    </section>
  )
}

export function ReportsTab() {
  const s = useScoreStats().data
  const rules = useRules().data
  const rows = useScoreRows().data ?? []
  if (!s || rows.length === 0) return <Empty>No score data yet.</Empty>
  const hi = rules?.thresholds.hand_over ?? 70
  const lo = rules?.thresholds.nurture ?? 40
  const latest = latestPerLead(rows)
  const week = rows.filter((r) => r.created_at && Date.now() - new Date(`${r.created_at}Z`).getTime() < 7 * 864e5).length
  const ready = latest.filter((r) => r.total >= hi).length
  const re = latest.filter((r) => r.previous.length > 0)
  const d = (r: ScoreRow) => r.total - r.previous[r.previous.length - 1]
  const up = re.filter((r) => d(r) >= 10).length
  const down = re.filter((r) => d(r) <= -10).length
  return (
    <div className="stack">
      <div className="kpis">
        <Kpi label="Leads scored this week" value={week} note="after every touch" />
        <Kpi label={`Sales-ready (${hi}+)`} value={`${Math.round((ready / latest.length) * 100)}%`} note={`${ready} leads`} />
        <Kpi label="Average score" value={s.average ?? '—'} note="out of 100" />
        <Kpi label="Re-scores" value={re.length} note="leads scored more than once" />
      </div>
      <div className="grid2">
        <Bars title="Leads by score band" rows={[
          { name: `${hi} and above`, value: ready },
          { name: `${lo} to ${hi - 1}`, value: latest.filter((r) => r.total >= lo && r.total < hi).length },
          { name: `Below ${lo}`, value: latest.filter((r) => r.total < lo).length },
        ]} />
        <Table head={['Change', 'Leads']}>
          <tr><td>Up 10 or more</td><td>{up}</td></tr>
          <tr><td>Stable</td><td>{re.length - up - down}</td></tr>
          <tr><td>Down 10 or more</td><td>{down}</td></tr>
        </Table>
      </div>
    </div>
  )
}
