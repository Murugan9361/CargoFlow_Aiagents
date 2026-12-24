import { useState } from 'react'
import { useCandidates, type RunSnapshot } from '../api/research'

/** One reason websites were left out at a stage, e.g. "its website never mentions hospitals 79". A click lists them. */
function Reason({ runId, stage, reason, n }: { runId: number; stage: string; reason: string; n: number }) {
  const [open, setOpen] = useState(false)
  const list = useCandidates(runId, stage, open ? reason : null)
  return (
    <>
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
        {reason} {n}
      </button>
      {open && (
        <ul className="drops" aria-label={`Websites: ${reason}`}>
          {list.isPending && <li>Loading…</li>}
          {list.data?.candidates.map((c) => (
            <li key={c.id}>{c.name ? `${c.name} · ` : ''}{c.url ?? c.domain ?? '—'}</li>
          ))}
        </ul>
      )}
    </>
  )
}

/**
 * What became of every website the search found. Closed, it is the server's one line ("212 found · 140 checked ·
 * 61 confirmed · 60 saved"). Opened, it is the same numbers stage by stage, with each reason and its count.
 */
export function Funnel({ snapshot }: { snapshot: RunSnapshot | undefined }) {
  const [open, setOpen] = useState(false)
  const f = snapshot?.funnel
  if (!snapshot || !f || f.discovered === 0 || !f.summary) return null
  const steps = f.breakdown ?? []
  return (
    <section className="funnel" aria-label="What became of every website found">
      <button type="button" className="funnelsum" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span aria-hidden="true">{open ? '▾' : '▸'} </span>
        {f.summary}
      </button>
      {open &&
        (steps.length ? (
          <ul className="funnelsteps">
            {steps.map((step) => (
              <li key={step.stage}>
                <b>{step.label}</b> <span className="funnelcount">{step.n}</span>
                <ul>
                  {step.reasons.map((r) => (
                    <li key={r.reason}>
                      <Reason runId={snapshot.run_id} stage={step.stage} reason={r.reason} n={r.n} />
                    </li>
                  ))}
                </ul>
              </li>
            ))}
          </ul>
        ) : (
          <p className="small mut">No website was left out.</p>
        ))}
    </section>
  )
}
