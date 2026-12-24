import type { ChatRequest } from '../api/research'

const WAITING: Record<ChatRequest['status'], string> = {
  needs_place: 'Waiting for the place',
  needs_kind: 'Waiting for the kind of organisation',
  not_started: 'Not started',
}

/**
 * The newest request when it has no run yet: a question is still open, or it could not start. It takes the place
 * of the run at the top of the left panel, so an older run is never shown under a new request.
 */
export function RequestCard({ request }: { request: ChatRequest }) {
  return (
    <section className="runquery requestcard" aria-label="Request">
      <h2>{request.title || 'Search'}</h2>
      <p>
        <span className={request.status === 'not_started' ? 'pill off' : 'pill warn'}>{WAITING[request.status] ?? 'Not started'}</span>
      </p>
      {request.reason && <p className="small mut">{request.reason}</p>}
    </section>
  )
}
