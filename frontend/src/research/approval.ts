import { useIsMutating } from '@tanstack/react-query'
import { DECIDE_KEY, useCanReview, useGate, useGateAction, useRunSnapshot, type ResearchRun } from '../api/research'

export const leadCount = (n: number) => `${n} ${n === 1 ? 'lead' : 'leads'}`

/**
 * The chat's side of the approval gate. The run waits on the server; this only reads that state and sends the
 * owner's one decision. Nothing is approved or sent from the page's own memory.
 */
export function useApproval(run: ResearchRun) {
  const snapshot = useRunSnapshot(run.id).data
  const finished = run.status !== 'running'
  const gate = useGate(run.id, finished).data ?? snapshot?.gate
  const act = useGateAction()
  // A click on the bar counts too.
  const busy = useIsMutating({ mutationKey: DECIDE_KEY }) > 0
  const canReview = useCanReview()
  const waiting = gate?.open ? gate.ready : 0

  let done: string | null = act.data?.message ?? null
  if (!done && gate?.state === 'sent') done = `Approved. ${leadCount(gate.sent)} sent to the Outreach Agent.`
  else if (!done && gate?.state === 'cancelled') done = 'Cancelled. Nothing was sent.'
  else if (!done && gate?.state === 'nothing_to_send') done = `Nothing to send. ${gate.note ?? ''}`.trim()

  return {
    gate,
    waiting,
    done,
    error: act.error,
    busy,
    sending: busy || gate?.state === 'sending' || gate?.state === 'approved',
    disabled: !canReview || busy,
    question: gate
      ? `${leadCount(waiting)} verified (${gate.emails} ${gate.emails === 1 ? 'email' : 'emails'}, ${gate.phones} ${
          gate.phones === 1 ? 'phone' : 'phones'
        }). Nothing is sent until you approve. Sending cannot be undone.`
      : '',
    approve: () => act.mutate({ run: run.id, action: 'approve' }),
    notNow: () => act.mutate({ run: run.id, action: 'not-now' }),
  }
}
