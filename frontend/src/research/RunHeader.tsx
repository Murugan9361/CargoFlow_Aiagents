import { useStopRun, type ResearchRun, type RunSnapshot } from '../api/research'
import { asked } from './leads'
import { RankingNote } from './Ranking'

/**
 * The run the newest request is about, at the top of the left panel. The title is the run's own title, as the
 * server wrote it from that run's request: never the title of another run.
 */
export function RunHeader({
  run,
  snapshot,
  opening,
  failed,
}: {
  run: ResearchRun | null
  snapshot: RunSnapshot | undefined
  /** A run was named but is not read yet. */
  opening?: boolean
  /** The run that was named could not be read. */
  failed?: string | null
}) {
  const stop = useStopRun()
  if (!run) {
    return (
      <header className="runquery">
        {failed ? (
          <p className="tone-text-bad" role="alert">
            {failed}
          </p>
        ) : opening ? (
          <p className="mut" role="status">
            Loading the latest request...
          </p>
        ) : (
          <p className="mut">Ask in the chat what you want to research. This panel follows the chat.</p>
        )}
      </header>
    )
  }
  const q = snapshot?.query
  const count = q?.count ?? run.query?.limit
  const running = run.status === 'running'
  return (
    <header className="runquery">
      <h2>
        {q?.title || asked(run)}
        {(q?.require ?? []).map((word) => (
          <span
            key={word}
            className="pill runfilter"
            title="A filter from the request, not part of the place"
          >
            With {word}
          </span>
        ))}
      </h2>
      {count != null && (
        <small className="mut">
          {count} requested
          {snapshot?.funnel && snapshot.funnel.discovered > 0
            ? ` · ${snapshot.funnel.discovered - snapshot.funnel.dropped_discover} candidates checked`
            : ''}
        </small>
      )}
      {q?.asked ? (
        <small className="runnote" role="note">
          You asked for {q.asked}; one run holds {q.count}. The rest can follow in another run.
        </small>
      ) : (
        q?.count_defaulted && (
          <small className="runnote" role="note">
            default of {q.count}, no number was given
          </small>
        )
      )}
      {running && snapshot?.progress?.text && (
        <p className="runprogress" role="status">
          <span className="runspin" aria-hidden="true" />
          <b>{snapshot.progress.text}</b>
        </p>
      )}
      <RankingNote ranking={snapshot?.ranking} />
      {running && (
        <button
          type="button"
          className="btn"
          disabled={stop.isPending || stop.isSuccess}
          onClick={() => stop.mutate(run.id)}
        >
          {stop.isSuccess ? 'Stopping...' : "Stop and use what's found"}
        </button>
      )}
    </header>
  )
}
