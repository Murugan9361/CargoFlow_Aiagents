import { useEffect, useRef } from 'react'
import type { ResearchRun } from '../api/research'
import { useApproval } from './approval'
import { ApprovalQuestion } from './ApprovalQuestion'

/** The chat asking for one decision on the leads of the latest search. */
export function ApprovalPrompt({ run }: { run: ResearchRun }) {
  const approval = useApproval(run)
  const asking = approval.waiting.length > 0

  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    // The leads arrive after the conversation has scrolled: bring the question into view.
    const prompt = ref.current
    const log = prompt?.closest('.chatlog')
    if (asking && prompt && log) {
      log.scrollTop += prompt.getBoundingClientRect().top - log.getBoundingClientRect().top - 8
    }
  }, [asking])

  if (run.status !== 'completed') {
    return (
      <div className="chatline chatline-agent">
        <p>
          {run.status === 'running'
            ? 'Researching now. I will ask for your approval when the result is ready.'
            : 'The research did not finish, so I am not asking for approval. Please try again.'}
        </p>
      </div>
    )
  }
  if (!approval.done && !asking && !approval.error) return null
  return (
    <div ref={ref} className="chatline chatline-agent approvals" role="group" aria-label="Approval">
      <ApprovalQuestion approval={approval} />
    </div>
  )
}
