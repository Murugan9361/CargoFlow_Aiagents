import { useState } from 'react'
import { Empty } from '../../../components/States'
import { useAction, useData, useOutreach } from '../DataContext'
import { liveApi, type BatchResult } from '../live'
import { DRAFT_TONE, batches, dash, findLead, isApproved, type Draft, type Sector } from '../model'
import { ActionNote, Chip, LiveButton, PageIntro } from '../ui'
import { AwaitingApproval } from './AwaitingApproval'

type Decision = 'approved' | 'rejected'
const CHECKS = ['Length (80–120 words)', 'Mandatory lines present', 'Opt-out line present']

/** A live draft's decision, from its email status. */
function decisionOf(d: Draft): Decision | 'waiting' {
  if (d.emailStatus === 'rejected' || d.emailStatus === 'cancelled') return 'rejected'
  return isApproved(d) ? 'approved' : 'waiting'
}

export function BatchesPage() {
  const data = useData()
  const { actor, selection, select } = useOutreach()
  const action = useAction()
  const views = batches(data)
  // The batch on screen is the one being reviewed.
  const reviewing = selection.sector
  const setReviewing = (s: Sector | null) => select({ sector: s })
  const [refused, setRefused] = useState<BatchResult['refused']>([])

  const batchDecision = (sector: Sector, state: string): Decision | 'waiting' =>
    state === 'approved' ? 'approved' : state === 'rejected' ? 'rejected' : 'waiting'
  const draftDecision = (d: Draft): Decision | 'waiting' => decisionOf(d)
  const shown = views.find((b) => b.sector === reviewing)

  return (
    <div className="stack">
      <PageIntro
        title="Sector Batches"
        description="Drafts grouped by sector, so a reviewer can approve or separate them one batch at a time."
      />
      <AwaitingApproval />
      <p className="small mut">
        Approving queues the drafts for sending. A draft that fails the server check is refused and listed.
      </p>
      <ActionNote error={action.error} message={action.message} />
      {refused && refused.length > 0 && (
        <div className="ob-note ob-note-bad" role="alert">
          Not approved:
          {refused.map((r) => (
            <span key={r.email_id} className="stamp">
              Draft {data.drafts.find((d) => d.id === r.email_id)?.leadId ?? r.email_id}: {r.reason}
            </span>
          ))}
        </div>
      )}

      {views.every((b) => b.state === 'empty') ? (
        <Empty>No drafts yet. Write them on the Drafts tab first; they are grouped here by sector.</Empty>
      ) : (
        <div className="ob-cards">
          {views.map((b) => {
            const decision = batchDecision(b.sector, b.state)
            const waiting = b.drafts.filter((d) => draftDecision(d) === 'waiting').length
            return (
              <section key={b.sector} className={`card stack${reviewing === b.sector ? ' os-card-on' : ''}`}>
                <h3>
                  {b.sector} Batch ({b.drafts.length})
                  {decision === 'approved' ? (
                    <Chip tone="green">Approved</Chip>
                  ) : decision === 'rejected' ? (
                    <Chip tone="red">Rejected</Chip>
                  ) : (
                    <Chip tone="amber">{waiting} waiting</Chip>
                  )}
                </h3>
                {decision === 'approved' && b.approvedBy && (
                  <p className="small mut">
                    Approved by {b.approvedBy}, {b.approvedAt}
                  </p>
                )}
                <div>
                  <span className="small mut">First draft subject</span>
                  <p>{dash(b.firstSubject)}</p>
                </div>
                <ul className="os-checks">
                  {CHECKS.map((c) => {
                    const failing = b.drafts.filter((d) => d.problems.length > 0).length
                    return (
                      <li key={c}>
                        {failing ? (
                          <Chip tone="amber">{failing} to fix</Chip>
                        ) : (
                          <Chip tone="green">Passed</Chip>
                        )}{' '}
                        {c}
                      </li>
                    )
                  })}
                </ul>
                {b.needsReview > 0 && (
                  <p className="small">
                    <Chip tone="amber">{b.needsReview} needs_review</Chip>
                  </p>
                )}
                <div className="ob-actions">
                  <button
                    type="button"
                    className={reviewing === b.sector ? 'ghost on' : 'ghost'}
                    aria-pressed={reviewing === b.sector}
                    disabled={!b.drafts.length}
                    onClick={() => setReviewing(reviewing === b.sector ? null : b.sector)}
                  >
                    Review
                  </button>
                  <>
                    <LiveButton
                      label="Approve batch"
                      title={`Approve the ${b.sector} batch?`}
                      detail={`${waiting} waiting drafts join the send queue. Drafts that fail the server check are refused and listed.`}
                      busy={action.busy}
                      disabled={!waiting}
                      onConfirm={() =>
                        void action
                          .run(
                            () => liveApi.approveBatch(b.sector, actor),
                            (r) => `${r.approved?.length ?? 0} approved, ${r.refused?.length ?? 0} refused.`,
                          )
                          .then((r) => setRefused(r?.refused ?? []))
                      }
                    />
                    <LiveButton
                      ghost
                      label="Reject"
                      title={`Reject the ${b.sector} batch?`}
                      detail="Every draft of this sector that has not been sent is rejected and will not be sent."
                      busy={action.busy}
                      disabled={
                        !b.drafts.some((d) =>
                          ['pending_approval', 'draft', 'approved'].includes(d.emailStatus),
                        )
                      }
                      onConfirm={() =>
                        void action.run(
                          () => liveApi.rejectBatch(b.sector, actor),
                          (r) => `${r.rejected?.length ?? 0} rejected.`,
                        )
                      }
                    />
                  </>
                </div>
              </section>
            )
          })}
        </div>
      )}

      {shown && shown.drafts.length > 0 && (
        <section className="card">
          <h3>{shown.sector} batch: drafts</h3>
          <div className="tablewrap">
            <table className="tb fit ob-table">
              <thead>
                <tr>
                  <th scope="col">No</th>
                  <th scope="col">Lead</th>
                  <th scope="col">Subject</th>
                  <th scope="col">Draft status</th>
                  <th scope="col">Decision</th>
                  <th scope="col">
                    <span className="ob-sr">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {shown.drafts.map((d) => {
                  const l = findLead(data, d.leadId)
                  const decision = draftDecision(d)
                  const sent = !['pending_approval', 'draft', 'approved', 'rejected'].includes(d.emailStatus)
                  return (
                    <tr key={d.id} className={d.status === 'needs_review' ? 'os-row-review' : ''}>
                      <td data-label="No">{d.leadId}</td>
                      <td data-label="Lead">
                        <b>{dash(l?.name)}</b>
                        <span className="stamp">{l?.organisation}</span>
                      </td>
                      <td data-label="Subject">
                        {d.subject}
                        {d.reviewNote && <span className="stamp">{d.reviewNote}</span>}
                      </td>
                      <td data-label="Draft status">
                        <Chip tone={DRAFT_TONE[d.status]}>{d.status}</Chip>
                      </td>
                      <td data-label="Decision">
                        {decision === 'approved' ? (
                          <Chip tone="green">Approved</Chip>
                        ) : decision === 'rejected' ? (
                          <Chip tone="red">Rejected</Chip>
                        ) : (
                          <Chip tone="amber">Waiting</Chip>
                        )}
                        {d.status === 'needs_review' && decision === 'approved' && (
                          <span className="stamp">Greeting confirmed by the reviewer</span>
                        )}
                        {sent && <span className="stamp">Already {d.emailStatus.replace('_', ' ')}</span>}
                      </td>
                      <td className="ob-actions">
                        <>
                          <LiveButton
                            ghost
                            label="Approve"
                            title="Approve this draft?"
                            detail="It joins the send queue."
                            busy={action.busy}
                            disabled={decision === 'approved' || sent || d.problems.length > 0}
                            onConfirm={() => void action.run(() => liveApi.approveDrafts([d.id], actor))}
                          />
                          <LiveButton
                            ghost
                            label="Reject"
                            title="Reject this draft?"
                            detail="It will not be sent."
                            busy={action.busy}
                            disabled={decision === 'rejected' || sent}
                            onConfirm={() => void action.run(() => liveApi.rejectDrafts([d.id], actor))}
                          />
                        </>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  )
}
