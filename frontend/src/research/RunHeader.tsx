import { useStopRun, type ResearchRun, type RunSnapshot } from '../api/research'
import { asked } from './leads'

/** What the chat asked for, at the top of the left panel. It appears as soon as the run exists. */
export function RunHeader({ run, snapshot }: { run: ResearchRun | null; snapshot: RunSnapshot | undefined }) {
  const stop = useStopRun()
  if (!run) {
    return (
      <header className="runquery">
        <p className="mut">Ask in the chat what you want to research. This panel follows the chat.</p>
      </header>
    )
  }
  const count = snapshot?.query.count ?? run.query?.limit
  return (
    <header className="runquery">
      <h2>{asked(run)}</h2>
      {count !== undefined && <small className="mut">{count} requested</small>}
      {run.status === 'running' && (
        <button type="button" className="btn" disabled={stop.isPending || stop.isSuccess} onClick={() => stop.mutate(run.id)}>
          {stop.isSuccess ? 'Stopping...' : "Stop and use what's found"}
        </button>
      )}
    </header>
  )
}
