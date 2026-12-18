import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { decideWorkItem, loadWorkItems } from '../chat/api'

/** Drafts, scores and briefs the agent made from chat. Drafts wait here for a person; nothing is sent. */
export function WorkItems({ agent }: { agent: string }) {
  const queryClient = useQueryClient()
  const items = useQuery({ queryKey: ['work-items', agent], queryFn: () => loadWorkItems(agent) })
  const decide = useMutation({
    mutationFn: (v: { id: number; approve: boolean }) => decideWorkItem(agent, v.id, v.approve),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['work-items'] }),
  })
  const rows = items.data ?? []
  if (!rows.length) return null
  return (
    <section className="card" aria-label="Made in chat">
      <h3>Made in chat</h3>
      <ul className="workitems">
        {rows.map((item) => (
          <li key={item.id}>
            <div>
              <strong>{item.title}</strong> <span className="small mut">· {item.kind.replace('_', ' ')}</span>
              <span
                className={`st ${item.status === 'rejected' ? 'tone-bad' : item.status === 'draft' ? 'tone-warn' : 'tone-ok'}`}
              >
                {item.status === 'draft' ? 'Waiting for approval' : item.status}
              </span>
            </div>
            <pre className="small">{JSON.stringify(item.content, null, 2)}</pre>
            {item.status === 'draft' && (
              <div className="row">
                <button
                  className="btn"
                  disabled={decide.isPending}
                  onClick={() => decide.mutate({ id: item.id, approve: true })}
                >
                  Approve
                </button>
                <button
                  className="btn"
                  disabled={decide.isPending}
                  onClick={() => decide.mutate({ id: item.id, approve: false })}
                >
                  Reject
                </button>
              </div>
            )}
          </li>
        ))}
      </ul>
    </section>
  )
}
