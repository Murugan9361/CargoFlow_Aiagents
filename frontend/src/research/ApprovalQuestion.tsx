import { useState } from 'react'
import type { useApproval } from './approval'

/** The approval card in the chat: how many are ready, Approve and send, Not now, and what came of it. */
export function ApprovalQuestion({ approval }: { approval: ReturnType<typeof useApproval> }) {
  const [later, setLater] = useState(false)
  return (
    <>
      {approval.sending && <p role="status">Sending...</p>}
      {!approval.sending && approval.done && <p role="status">{approval.done}</p>}
      {approval.error && (
        <p className="small tone-text-bad" role="alert">
          {approval.error.message}
        </p>
      )}
      {approval.waiting > 0 && !approval.sending && !later && (
        <>
          <p>
            <b>Waiting for your approval: {approval.waiting} ready to send to the Outreach Agent.</b>
          </p>
          <p className="small mut">{approval.question}</p>
          <div className="approvebuttons">
            <button type="button" className="btn" disabled={approval.disabled} onClick={approval.approve}>
              Approve and send
            </button>
            <button
              type="button"
              className="ghost"
              disabled={approval.busy}
              onClick={() => {
                approval.notNow()
                setLater(true)
              }}
            >
              Not now
            </button>
          </div>
          <p className="small mut">You can also type: approve all verified · approve 1, 3 · reject 2 · show ready</p>
        </>
      )}
    </>
  )
}
