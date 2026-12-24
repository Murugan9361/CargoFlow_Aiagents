import { useEffect, useRef } from 'react'
import type { ResearchRun } from '../api/research'
import { useApproval } from './approval'
import { ApprovalQuestion } from './ApprovalQuestion'

/** The chat's approval card for the latest search. It asks; only the owner's click or "approve" sends. */
export function ApprovalPrompt({ run }: { run: ResearchRun }) {
  const approval = useApproval(run)
  const asking = approval.waiting > 0

  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    // The leads arrive after the conversation has scrolled: bring the question into view.
    const prompt = ref.current
    const log = prompt?.closest('.chatlog')
    if (asking && prompt && log) {
      log.scrollTop += prompt.getBoundingClientRect().top - log.getBoundingClientRect().top - 8
    }
  }, [asking])

  if (run.status === 'running') {
    return (
      <div className="chatline chatline-agent">
        <p>Researching now. I will ask for your approval when the result is ready. Nothing is sent before that.</p>
      </div>
    )
  }
  if (run.status !== 'completed' && !asking) {
    return (
      <div className="chatline chatline-agent">
        <p>The research did not finish, so I am not asking for approval. Please try again.</p>
      </div>
    )
  }
  if (!approval.done && !asking && !approval.error && !approval.sending) return null
  return (
    <div ref={ref} className="chatline chatline-agent approvals" role="group" aria-label="Approval">
      <ApprovalQuestion approval={approval} />
    </div>
  )
}
