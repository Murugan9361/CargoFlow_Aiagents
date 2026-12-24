import { useIsMutating } from '@tanstack/react-query'
import { DECIDE_KEY, useCanReview, useGateAction, type RunSnapshot } from '../api/research'
import { BATCH_STATE } from './ReviewGate'

/**
 * The batches of a large run. A complete batch with leads ready can be approved on its own, also while later
 * batches are still being collected. The server approves and sends exactly that batch; nothing is approved here.
 */
export function Batches({ snapshot }: { snapshot: RunSnapshot | undefined }) {
  const act = useGateAction()
  const canReview = useCanReview()
  // A decision made on the bar or in the chat counts too: one at a time.
  const busy = useIsMutating({ mutationKey: DECIDE_KEY }) > 0
  const batches = snapshot?.batches?.length ? snapshot.batches : (snapshot?.gate?.batches ?? [])
  if (!snapshot || !batches.length) return null
  return (
    <section className="batches" aria-label="Batches">
      <p className="reviewhead">
        <b>Batches</b>{' '}
        <small className="mut">
          · a batch with verified rows can be approved on its own
          {snapshot.finished ? '' : ', while the search goes on'}
        </small>
      </p>
      <ul>
        {batches.map((b) => {
          // A batch need not be complete: it can be approved as soon as it holds a verified row nobody has sent.
          const can = b.can_approve ?? b.ready > 0
          const why =
            b.why_not ??
            (b.verified === 0
              ? '0 verified rows in this batch'
              : 'Nothing in this batch is waiting for approval')
          return (
            <li key={b.number} className={`batch batch-${b.state}`}>
              <b>Batch {b.number}</b>
              <span
                className={
                  b.state === 'complete' ? 'pill' : b.state === 'collecting' ? 'pill warn' : 'pill off'
                }
              >
                {BATCH_STATE[b.state] ?? b.state}
              </span>
              <small>
                {b.rows} of {b.size} rows · {b.verified} verified · {b.ready} ready · {b.sent} sent
              </small>
              <button
                type="button"
                className="btn"
                disabled={!canReview || busy || !can}
                title={can ? undefined : why}
                aria-describedby={can ? undefined : `batch-why-${b.number}`}
                onClick={() => act.mutate({ run: snapshot.run_id, action: 'approve', batch: b.number })}
              >
                {busy && act.isPending ? 'Sending...' : `Approve batch ${b.number} · ${b.ready} ready`}
              </button>
              {!can && (
                <small id={`batch-why-${b.number}`} className="mut">
                  {why}
                </small>
              )}
            </li>
          )
        })}
      </ul>
      <div aria-live="polite">
        {act.isPending && <p role="status">Sending...</p>}
        {!act.isPending && act.data?.message && <p role="status">{act.data.message}</p>}
        {act.error && (
          <p className="small tone-text-bad" role="alert">
            {act.error.message}
          </p>
        )}
      </div>
    </section>
  )
}
