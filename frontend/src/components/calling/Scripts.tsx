import { useState } from 'react'
import { useScriptAction, useScripts, type Script } from '../../api/calling'
import { Empty } from '../States'

function Editor({ s, languages }: { s: Script; languages: string[] }) {
  const act = useScriptAction()
  const [body, setBody] = useState(s.body)
  const dirty = body !== s.body
  const err = [act.save, act.publish, act.rollback].find((m) => m.isError)?.error as Error | undefined
  return (
    <section className="card stack" aria-label={s.name}>
      <div className="row">
        <h3>{s.name}</h3>
        <span className="small mut">{languages.join(' · ')}</span>
      </div>
      <textarea className="input" rows={6} value={body} onChange={(e) => setBody(e.target.value)} aria-label="Script text" />
      <p className="small mut">Rules: always disclose AI, never quote a price, hand over if the lead asks for a person.</p>
      <div className="row">
        <button className="btn" disabled={act.save.isPending || !dirty} onClick={() => act.save.mutate({ key: s.key, body })}>Save draft</button>
        <button className="btn" disabled={act.publish.isPending || dirty} onClick={() => act.publish.mutate(s.key)}>Publish</button>
        <button className="chip" disabled={act.test.isPending || dirty} onClick={() => act.test.mutate(s.key)}>Test call</button>
        <button className="chip" disabled={act.rollback.isPending || !s.can_roll_back} onClick={() => act.rollback.mutate(s.key)}>Roll back</button>
      </div>
      {dirty && <p className="small mut">Save the draft before publishing or testing.</p>}
      {act.test.data && (
        <div role="status" className="banner">
          <b>{act.test.data.text}</b>
          <br />
          <span className="small">{act.test.data.note}</span>
        </div>
      )}
      {err && <p className="small tone-text-warn" role="alert">{err.message}</p>}
    </section>
  )
}

export function ScriptsTab() {
  const { data } = useScripts()
  const [key, setKey] = useState<string | null>(null)
  if (!data?.scripts.length) return <Empty>No scripts yet.</Empty>
  const current = data.scripts.find((s) => s.key === (key ?? data.scripts[0].key)) ?? data.scripts[0]
  return (
    <div className="wa-split">
      <section className="card wa-list" aria-label="Scripts">
        <h3>Scripts</h3>
        <ul>
          {data.scripts.map((s) => (
            <li key={s.key}>
              <button type="button" className={s.key === current.key ? 'on' : ''} onClick={() => setKey(s.key)}>
                <b>{s.name}</b>
                <span className="small mut">{s.status === 'draft' ? 'Draft' : 'Published'} v{s.status === 'draft' ? s.version : s.published_version}</span>
              </button>
            </li>
          ))}
        </ul>
      </section>
      <Editor key={`${current.key}-${current.version}-${current.status}`} s={current} languages={data.languages} />
    </div>
  )
}
