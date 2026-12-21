import type { useApproval } from './approval'

/** The question, its two answers and what came of them. */
export function ApprovalQuestion({ approval }: { approval: ReturnType<typeof useApproval> }) {
  return (
    <>
      {approval.done && <p role="status">{approval.done}</p>}
      {approval.problems.map((problem) => (
        <p key={problem} className="small tone-text-bad" role="alert">
          {problem}
        </p>
      ))}
      {approval.error && (
        <p className="small tone-text-bad" role="alert">
          {approval.error.message}
        </p>
      )}
      {approval.waiting.length > 0 && (
        <>
          <p>
            <b>Do you approve these leads to be sent to the Outreach Agent?</b>
          </p>
          <p className="small mut">{approval.question}</p>
          <div className="approvebuttons">
            <button type="button" className="btn" disabled={approval.disabled} onClick={approval.approve}>
              APPROVE
            </button>
            <button type="button" className="ghost" disabled={approval.disabled} onClick={approval.reject}>
              REJECT
            </button>
          </div>
          {approval.busy && <p className="small mut">Working…</p>}
        </>
      )}
    </>
  )
}
