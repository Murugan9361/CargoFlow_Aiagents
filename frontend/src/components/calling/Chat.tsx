import { useState } from 'react'
import { useCallAction, useCallingSettings, type Call, type OutcomeBody, type Turn } from '../../api/calling'
import { Empty } from '../States'
import { consentText, dndText, mmss, queueStatus, toUtc } from './format'

const OPEN = ['queued', 'calling', 'no_answer']

/** "AI: hello" and "Lead: yes" lines become turns. Lines with no speaker are ignored. */
export function parseTranscript(text: string): Turn[] {
  return text
    .split('\n')
    .map((l) => /^\s*(ai|lead)\s*:\s*(.+)$/i.exec(l))
    .filter((m): m is RegExpExecArray => !!m)
    .map((m) => ({ who: m[1].toLowerCase() as Turn['who'], text: m[2].trim() }))
}

function Log({ c }: { c: Call }) {
  const act = useCallAction()
  const [text, setText] = useState('')
  const [summary, setSummary] = useState('')
  const [demo, setDemo] = useState('')
  const [owner, setOwner] = useState('')
  const [at, setAt] = useState('')
  const [escalate, setEscalate] = useState('')
  const log = (body: OutcomeBody) =>
    act.outcome.mutate({
      id: c.id,
      body: { summary, transcript: parseTranscript(text), escalate: (escalate || undefined) as OutcomeBody['escalate'], ...body },
    })
  const connected = { outcome: 'connected' as const, duration_s: 180 }
  return (
    <div className="stack">
      <label className="small">
        Transcript (one line each: “AI: …” and “Lead: …”)
        <textarea className="input" rows={4} value={text} onChange={(e) => setText(e.target.value)} />
      </label>
      <input className="input" value={summary} onChange={(e) => setSummary(e.target.value)} placeholder="Call summary, no prices" />
      <div className="row">
        <input className="input" type="datetime-local" value={demo} onChange={(e) => setDemo(e.target.value)} aria-label="Demo time" />
        <input className="input" value={owner} onChange={(e) => setOwner(e.target.value)} placeholder="Who gives the demo" />
        <button className="btn" disabled={act.outcome.isPending || !demo} onClick={() => log({ ...connected, demo_at: toUtc(demo), owner })}>
          Book demo
        </button>
      </div>
      <div className="row">
        <button className="chip" disabled={act.outcome.isPending} onClick={() => log(connected)}>Send to Qualifier</button>
        <select className="input" value={escalate} onChange={(e) => setEscalate(e.target.value)} aria-label="Lead raised">
          <option value="">Lead raised nothing</option>
          {['price', 'demo', 'contract', 'person', 'upset', 'unanswered'].map((x) => (
            <option key={x} value={x}>Lead raised: {x}</option>
          ))}
        </select>
        <button className="chip" disabled={act.outcome.isPending} onClick={() => log({ ...connected, escalate: (escalate || 'person') as OutcomeBody['escalate'] })}>
          Escalate to human
        </button>
      </div>
      <div className="row">
        <button className="chip" disabled={act.outcome.isPending} onClick={() => log({ outcome: 'no_answer' })}>No answer</button>
        <button className="chip" disabled={act.outcome.isPending} onClick={() => log({ outcome: 'busy' })}>Busy</button>
        <input className="input" type="datetime-local" value={at} onChange={(e) => setAt(e.target.value)} aria-label="Callback time" />
        <button className="chip" disabled={act.outcome.isPending || !at} onClick={() => log({ outcome: 'callback', callback_at: toUtc(at) })}>
          Book callback
        </button>
        <button className="chip" disabled={act.outcome.isPending} onClick={() => log({ outcome: 'wrong_number' })}>Wrong number</button>
      </div>
      {act.outcome.isError && <p className="small tone-text-warn" role="alert">{act.outcome.error.message}</p>}
    </div>
  )
}

function Thread({ c }: { c: Call }) {
  const act = useCallAction()
  return (
    <section className="card wa-thread" aria-label="Conversation">
      <div className="row">
        <h3>{c.company || c.lead_id}{c.language ? ` · ${c.language}` : ''}</h3>
        <span className="small mut">
          {c.duration_s ? `${mmss(c.duration_s)} · ` : ''}{dndText(c)} · {consentText(c)}
        </span>
      </div>
      <div className="wa-chat">
        {c.transcript.length === 0 && (
          <p className="small mut">{c.chat_summary || 'No transcript yet. It appears here once the call is logged.'}</p>
        )}
        {c.transcript.map((t, i) => (
          <div key={i} className={`wa-msg ${t.who === 'ai' ? 'out' : 'in'}`}>
            <b>{t.who === 'ai' ? 'AI' : 'Lead'}:</b> {t.text}
          </div>
        ))}
      </div>
      {OPEN.includes(c.status) ? (
        <>
          {c.status !== 'calling' && (
            <div className="row">
              <button className="btn" disabled={act.dial.isPending} onClick={() => act.dial.mutate(c.id)}>Call now</button>
              <span className="small mut">Voice is a mock: this marks the call as started, nothing is dialled.</span>
            </div>
          )}
          <Log c={c} />
        </>
      ) : (
        <p className="small mut">{queueStatus(c)}{c.routed_to ? ` → passed to ${c.routed_to}` : ''}. {c.call_summary}</p>
      )}
    </section>
  )
}

export function ChatTab({ calls }: { calls: Call[] }) {
  const [search, setSearch] = useState('')
  const [picked, setPicked] = useState<number | null>(null)
  const settings = useCallingSettings().data
  const act = useCallAction()
  const words = search.trim().toLowerCase()
  const shown = calls.filter((c) => `${c.company} ${c.contact} ${c.phone}`.toLowerCase().includes(words))
  const current = calls.find((c) => c.id === (picked ?? shown[0]?.id))
  return (
    <div className="stack">
      <label className="wa-auto small">
        <input
          type="checkbox"
          checked={settings?.auto_call ?? true}
          onChange={(e) => act.autoCall.mutate(e.target.checked)}
        />{' '}
        Auto call on (requested leads only)
      </label>
      <p className="small mut">Voice is a mock until a voice adapter is connected: this switch is saved, but nothing dials yet.</p>
      <input className="input" placeholder="Name or phone" value={search} onChange={(e) => setSearch(e.target.value)} />
      <div className="wa-split">
        <section className="card wa-list" aria-label="Calls">
          <h3>Calls</h3>
          {shown.length === 0 && <p className="small mut">No calls here.</p>}
          <ul>
            {shown.map((c) => (
              <li key={c.id}>
                <button type="button" className={c.id === current?.id ? 'on' : ''} onClick={() => setPicked(c.id)}>
                  <b>{c.company || c.lead_id}</b>
                  <span className="small mut">{c.language || 'Language not set'} · {queueStatus(c).toLowerCase()}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
        {current ? <Thread key={current.id} c={current} /> : <Empty>Pick a call.</Empty>}
      </div>
    </div>
  )
}
