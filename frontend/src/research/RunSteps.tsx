import type { ResearchRun, RunSnapshot, StageState } from '../api/research'
import { MODULES, type Module } from './modules'

const LABEL: Record<StageState, string> = {
  pending: 'Pending',
  running: 'Running...',
  done: 'Done',
  failed: 'Failed',
}

/** Each stage's own counts, in words. Every number comes from the server. */
function countsOf(key: Module, c: Record<string, number> | undefined, wanted?: number): string {
  if (!c) return ''
  switch (key) {
    case 'query':
      return `${c.requested} requested`
    case 'discover':
      return c.sources_total
        ? `Found ${c.found}${wanted ? ` of ${wanted}` : ''} · ${c.seconds ?? 0} s · sources: ${c.sources_ok} of ${c.sources_total} answering`
        : `${c.found} found`
    case 'verify':
      return `${c.verified} verified · ${c.with_contact} with contact`
    case 'review':
      return `${c.ready} ready · ${c.duplicates_removed} duplicates removed`
    default:
      return `${c.approved} approved · ${c.sent} sent`
  }
}

/** The sentences of a finished search's note that say part of it did not work. */
const problems = (alert: string | null) =>
  alert
    ?.match(/[^.]+ was unavailable:[^.]*\./g)
    ?.join('')
    .trim()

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
  const partly = run?.status === 'completed' ? problems(run.alert) : undefined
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
              className={`runstep runstep-${state === 'running' ? 'active' : state === 'pending' ? 'waiting' : state}${selected === key ? ' on' : ''}`}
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
                <span className="runlabel">{LABEL[state]}</span>
                {stage && state !== 'pending' && <span className="runcount"> · {countsOf(key, stage.counts, snapshot?.query.count)}</span>}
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
      {partly && (
        <p className="small tone-text-warn" role="alert">
          {partly}
        </p>
      )}
    </section>
  )
}
