import type { ResearchRun, RunSnapshot, StageState } from '../api/research'
import { MODULES, type Module } from './modules'

const LABEL: Record<StageState, string> = {
  pending: 'Pending',
  running: 'Running...',
  done: 'Done',
  failed: 'Failed',
  skipped: 'Skipped',
  waiting: 'Waiting for your approval',
}

/** Each stage's own counts, in words. Every number comes from the server. */
function countsOf(key: Module, c: Record<string, number> | undefined): string {
  if (!c) return ''
  switch (key) {
    case 'query':
      return `${c.requested} requested`
    case 'discover':
      // The requested number is the target; what was offered is a count of candidates, never "N of M".
      return `${c.found} candidates · ${c.seconds ?? 0} s${c.sources_total ? ` · sources: ${c.sources_ok} of ${c.sources_total} answering` : ''}`
    case 'verify':
      return `${c.checked ?? 0} checked · ${c.verified} verified · ${c.with_contact} with contact`
    case 'review':
      return `${c.saved ?? c.ready} saved · ${c.ready} ready · ${c.duplicates_removed} duplicates removed`
    default:
      return c.ready && c.sent === 0 ? `${c.ready} ready` : `${c.approved} approved · ${c.sent} sent`
  }
}

/** The five stages. Choosing one only changes what is shown below: it starts nothing. */
export function RunSteps({
  run,
  snapshot,
  selected,
  onSelect,
}: {
  run: ResearchRun | null
  snapshot: RunSnapshot | undefined
  selected: Module
  onSelect: (module: Module) => void
}) {
  const failed = run && run.status !== 'running' && run.status !== 'completed'
  return (
    <section className="runsteps" aria-label="Research progress">
      <div className="runtabs" role="tablist" aria-label="Research stages">
        {MODULES.map(([key, name, icon]) => {
          const stage = snapshot?.stages.find((s) => s.key === key)
          const state: StageState = stage?.state ?? 'pending'
          return (
            <button
              key={key}
              type="button"
              role="tab"
              id={`tab-${key}`}
              aria-selected={selected === key}
              aria-controls="module-dashboard"
              className={`runstep runstep-${state === 'running' ? 'active' : state === 'pending' ? 'waiting' : (state === 'done' && stage?.tone === 'amber') || state === 'waiting' ? 'amber' : state}${selected === key ? ' on' : ''}`}
              onClick={() => onSelect(key)}
            >
              <span className="runicon" aria-hidden="true">
                <svg viewBox="0 0 24 24">
                  <path d={icon} />
                </svg>
              </span>
              <b>{name}</b>
              <small>
                {state === 'running' && <span className="runspin" aria-hidden="true" />}
                <span className="runlabel">
                  {state === 'done' && stage?.tone === 'amber'
                    ? `Done · ${stage.counts.passed ?? 0} passed`
                    : LABEL[state]}
                </span>
                {stage && state !== 'pending' && (
                  <span className="runcount"> · {countsOf(key, stage.counts)}</span>
                )}
              </small>
            </button>
          )
        })}
      </div>
      {failed && (
        <p className="small tone-text-bad" role="alert">
          The research did not finish. {run.alert}
        </p>
      )}
      {snapshot?.stages
        .filter(
          (x) =>
            x.note && x.state !== 'waiting' && (x.tone === 'amber' || x.tone === 'grey' || x.tone === 'red'),
        )
        .map((x) => (
          <p key={x.key} className={`stagenote ${x.tone}`} role="note">
            <b>{x.name}:</b> {x.note}
          </p>
        ))}
    </section>
  )
}
