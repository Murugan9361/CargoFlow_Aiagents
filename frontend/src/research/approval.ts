import { useIsMutating } from '@tanstack/react-query'
import { DECIDE_KEY, useCanReview, useDecideAll, type ResearchRun } from '../api/research'
import { canGoToOutreach, useRunLeads, wasSent } from './leads'

export const leadCount = (n: number) => `${n} ${n === 1 ? 'lead' : 'leads'}`

/** The one decision on a search's leads, as the chat and the fifth module both show it. */
export function useApproval(run: ResearchRun) {
  const rows = useRunLeads(run).data?.items ?? []
  const decide = useDecideAll()
  // A click in the other place counts too.
  const busy = useIsMutating({ mutationKey: DECIDE_KEY }) > 0
  const canReview = useCanReview()
  const completed = run.status === 'completed'
  const waiting = completed ? rows.filter(canGoToOutreach) : []
  const sent = rows.filter(wasSent).length
  const rejected = rows.filter((r) => r.review_status === 'rejected').length
  const notVerified = waiting.filter((r) => r.verification !== 'verified').length
  const outcome = decide.data

  // What happened, from this click if there was one, otherwise from what is stored.
  let done: string | null = null
  if (outcome?.decision === 'approve')
    done = `Approved. ${leadCount(outcome.done)} sent to the Outreach Agent.`
  else if (outcome) done = 'Rejected. Nothing was sent.'
  else if (completed && !waiting.length && sent)
    done = `Approved. ${leadCount(sent)} sent to the Outreach Agent.`
  else if (completed && !waiting.length && rejected) done = 'Rejected. Nothing was sent.'

  return {
    waiting,
    done,
    problems: outcome?.problems ?? [],
    error: decide.error,
    busy,
    disabled: !canReview || busy,
    question: `${leadCount(waiting.length)}${
      notVerified > 0 ? `, ${notVerified} not fully verified` : ''
    }. Sending cannot be undone.`,
    approve: () => decide.mutate({ decision: 'approve', rows: waiting }),
    reject: () => decide.mutate({ decision: 'reject', rows: waiting }),
  }
}
