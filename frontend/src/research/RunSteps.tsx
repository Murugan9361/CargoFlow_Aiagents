import type { ResearchRun } from '../api/research'
import { MODULES, type Module } from './modules'

type State = 'waiting' | 'active' | 'done' | 'failed'
const LABEL: Record<State, string> = {
  waiting: 'Waiting...',
  active: 'Processing...',
  done: 'Done',
  failed: 'Failed',
}

/** Each step as the server reports it. Nothing is timed or guessed here. */
function stateOf(run: ResearchRun | null, i: number): State {
  if (!run) return 'waiting'
  if (run.status === 'completed') return 'done'
  const at = MODULES.findIndex(([key]) => key === run.stage)
  if (at < 0 || i > at) return 'waiting'
  if (i < at) return 'done'
  return run.status === 'running' ? 'active' : 'failed'
}

/** The sentences of a finished search's note that say part of it did not work. */
const problems = (alert: string | null) =>
  alert
    ?.match(/[^.]+ was unavailable:[^.]*\./g)
    ?.join('')
    .trim()

/** The five modules. Choosing one only changes what is shown below: it starts nothing. */
export function RunSteps({
  run,
  selected,
  onSelect,
}: {
  run: ResearchRun | null
  selected: Module
  onSelect: (module: Module) => void
}) {
  const failed = run && run.status !== 'running' && run.status !== 'completed'
  const partly = run?.status === 'completed' ? problems(run.alert) : undefined
  return (
    <section className="runsteps" aria-label="Research progress">
      <div className="runtabs" role="tablist" aria-label="Research modules">
        {MODULES.map(([key, name, icon], i) => {
          const state = stateOf(run, i)
          return (
            <button
              key={key}
              type="button"
              role="tab"
              id={`tab-${key}`}
              aria-selected={selected === key}
              aria-controls="module-dashboard"
              className={`runstep runstep-${state}${selected === key ? ' on' : ''}`}
              onClick={() => onSelect(key)}
            >
              <span className="runicon" aria-hidden="true">
                <svg viewBox="0 0 24 24">
                  <path d={icon} />
                </svg>
              </span>
              <b>{name}</b>
              <small>
                {state === 'active' && <span className="runspin" aria-hidden="true" />}
                {LABEL[state]}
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
