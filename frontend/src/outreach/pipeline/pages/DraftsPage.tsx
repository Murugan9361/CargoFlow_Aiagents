import { useEffect, useState } from 'react'
import { Empty } from '../../../components/States'
import { useAction, useData, useOutreach } from '../DataContext'
import { liveApi, type DraftJob } from '../live'
import {
  DRAFT_TONE,
  LEVEL_TONE,
  dash,
  factValues,
  findLead,
  leadName,
  sectorsIn,
  type Draft,
  type DraftStatus,
  type Sector,
} from '../model'
import {
  ActionNote,
  CheckAll,
  CheckCell,
  Chip,
  Facts,
  LiveButton,
  PageIntro,
  Search,
  Select,
  SelectionBar,
  SidePanel,
  matches,
  rowProps,
  useRowSelection,
} from '../ui'

const STATUSES: readonly DraftStatus[] = ['ok', 'needs_review']
const EDITABLE = ['draft', 'pending_approval', 'approved', 'rejected']
const WAITING = ['draft', 'pending_approval']

export function DraftsPage() {
  const data = useData()
  const { actor, refresh } = useOutreach()
  const action = useAction()
  const picked = useRowSelection('emailIds')
  const [sector, setSector] = useState<Sector | 'all'>('all')
  const [status, setStatus] = useState<DraftStatus | 'all'>('all')
  const [q, setQ] = useState('')
  const [openId, setOpenId] = useState<number | null>(null)
  const [job, setJob] = useState<DraftJob | null>(null)

  // While "Draft all emails" runs in the background, follow its progress and refresh when it is done.
  useEffect(() => {
    if (job?.state !== 'running') return
    const t = setInterval(() => {
      liveApi
        .draftJob()
        .then((j) => {
          setJob(j)
          if (j.state !== 'running') void refresh()
        })
        .catch(() => undefined)
    }, 1500)
    return () => clearInterval(t)
  }, [job?.state, refresh])

  const isPicked = (d: Draft) => picked.has(d.id)
  const rows = data.drafts.filter((d) => {
    const l = findLead(data, d.leadId)
    return (
      (sector === 'all' || l?.sector === sector) &&
      (status === 'all' || d.status === status) &&
      matches(q, l?.name ?? null, l?.organisation ?? null, d.subject)
    )
  })
  const chosen = data.drafts.filter(isPicked)
  const approvable = chosen.filter((d) => WAITING.includes(d.emailStatus) && d.problems.length === 0)
  const rejectable = chosen.filter((d) => [...WAITING, 'approved'].includes(d.emailStatus))
  const n = (k: number) => `${k} draft${k === 1 ? '' : 's'}`
  const review = data.drafts.filter((d) => d.status === 'needs_review')
  const open = data.drafts.find((d) => d.id === openId) ?? null
  const awaiting = data.leads.filter((l) => l.approval === 'pending_approval').length
  const nothingApproved = data.leads.length > 0 && !data.leads.some((l) => l.approval === 'approved')

  return (
    <div className="stack">
      <PageIntro
        title="Drafts"
        description="One plain-text email per lead, drafted from the lead's own details."
      >
        <LiveButton
          label={
            job?.state === 'running' ? `Drafting ${job.done ?? 0} of ${job.total ?? 0}…` : 'Draft all emails'
          }
          title="Draft one email per lead?"
          detail="Claude writes one email for every valid lead that has no approved or sent email yet, using only the lead's fields and the sector profile (the template writes it when no key is set). Unapproved drafts are rewritten. Nothing is sent."
          busy={action.busy}
          disabled={job?.state === 'running' || nothingApproved}
          hint={nothingApproved ? 'Every lead is still awaiting approval. Approve them on the Sector Batches tab first.' : undefined}
          onConfirm={() => void action.run(() => liveApi.generateDrafts(actor)).then((j) => j && setJob(j))}
        />
      </PageIntro>
      <ActionNote error={action.error} message={action.message} />
      {awaiting > 0 && (
        <p className="small mut">
          {`${awaiting} lead${awaiting === 1 ? ' is' : 's are'} awaiting your approval and ${awaiting === 1 ? 'is' : 'are'} not drafted. Approve ${awaiting === 1 ? 'it' : 'them'} on the Sector Batches tab.`}
        </p>
      )}
      {job?.state === 'done' && (
        <div className="ob-note ob-note-ok" role="status">
          Drafted {job.written} of {job.total} by {job.writer === 'claude' ? 'Claude' : 'the template'};{' '}
          {job.needs_review} need review
          {job.skipped?.length ? `, ${job.skipped.length} skipped` : ''}.
          {job.skipped?.map((x) => (
            <span key={x.lead_id} className="stamp">
              Lead {x.lead_id}: {x.reason}
            </span>
          ))}
        </div>
      )}

      <SelectionBar count={chosen.length}>
        <div className="ob-actions">
          <LiveButton
            ghost
            label="Approve selected"
            title={`Approve ${n(approvable.length)}?`}
            detail="They join the paced send queue. They go out only when an email provider is connected (sending is off until then), within the daily limit. Drafts that fail the server check are left out."
            busy={action.busy}
            disabled={!approvable.length}
            onConfirm={() =>
              void action.run(
                () =>
                  liveApi.approveDrafts(
                    approvable.map((d) => d.id),
                    actor,
                  ),
                (r) => `${r.approved?.length ?? 0} approved, ${r.refused?.length ?? 0} refused.`,
              )
            }
          />
          <LiveButton
            ghost
            label="Reject selected"
            title={`Reject ${n(rejectable.length)}?`}
            detail="They will not be sent. A rejected draft can be written again."
            busy={action.busy}
            disabled={!rejectable.length}
            onConfirm={() =>
              void action.run(
                () =>
                  liveApi.rejectDrafts(
                    rejectable.map((d) => d.id),
                    actor,
                  ),
                (r) => `${r.rejected?.length ?? 0} rejected.`,
              )
            }
          />
        </div>
      </SelectionBar>

      <div className="pills">
        <Chip tone="blue">{data.drafts.length} drafts</Chip>
        <Chip tone="green">{data.drafts.length - review.length} ok</Chip>
        <Chip tone="amber">{review.length} needs_review</Chip>
      </div>

      {review.slice(0, 5).map((d) => (
        <div key={d.id} className="ob-note ob-note-bad" role="status">
          Draft {d.leadId} ({leadName(findLead(data, d.leadId))}): {d.reviewNote ?? 'Needs a review.'}
        </div>
      ))}

      <section className="card">
        <div className="filters">
          <Select label="Sector" value={sector} options={sectorsIn(data)} onChange={setSector} />
          <Select label="Status" value={status} options={STATUSES} onChange={setStatus} />
          <Search value={q} onChange={setQ} placeholder="Lead, organisation or subject" />
        </div>
        <p className="small mut ob-gap">
          {rows.length} of {data.drafts.length} drafts. Click a row to preview the email.
        </p>
        {data.drafts.length === 0 ? (
          <Empty>No drafts yet. Leads arrive from the Research Agent; then use "Draft all emails".</Empty>
        ) : rows.length === 0 ? (
          <Empty>No draft matches these filters.</Empty>
        ) : (
          <div className="tablewrap">
            <table className="tb fit ob-table">
              <thead>
                <tr>
                  <CheckAll
                    label="Select every draft shown"
                    ids={rows.map((d) => d.id)}
                    selected={chosen.map((d) => d.id)}
                    setAll={picked.setAll}
                  />
                  <th scope="col">No</th>
                  <th scope="col">Lead</th>
                  <th scope="col">Organisation</th>
                  <th scope="col">Sector</th>
                  <th scope="col">Subject</th>
                  <th scope="col" className="r">
                    Words
                  </th>
                  <th scope="col">Personalization</th>
                  <th scope="col">Status</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((d) => {
                  const l = findLead(data, d.leadId)
                  return (
                    <tr
                      key={d.id}
                      {...rowProps(
                        () => setOpenId(d.id),
                        `Preview draft ${d.leadId}`,
                        `${d.status === 'needs_review' ? 'os-row-review' : ''} ${isPicked(d) ? 'os-row-on' : ''}`,
                      )}
                    >
                      <CheckCell
                        label={`Select draft ${d.leadId}`}
                        checked={isPicked(d)}
                        onChange={() => picked.toggle(d.id)}
                      />
                      <td data-label="No">{d.leadId}</td>
                      <td data-label="Lead">
                        <b>{dash(l?.name)}</b>
                      </td>
                      <td data-label="Organisation">{dash(l?.organisation)}</td>
                      <td data-label="Sector">{dash(l?.sector)}</td>
                      <td data-label="Subject">{d.subject}</td>
                      <td data-label="Words" className="r">
                        {d.words}
                      </td>
                      <td data-label="Personalization">
                        <Chip tone={LEVEL_TONE[d.personalization]}>{d.personalization}</Chip>
                      </td>
                      <td data-label="Status">
                        <Chip tone={DRAFT_TONE[d.status]}>{d.status}</Chip>
                        <span className="stamp">{d.emailStatus.replace('_', ' ')}</span>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <SidePanel
        title={open ? `Draft ${open.leadId}: ${leadName(findLead(data, open.leadId))}` : 'Draft'}
        open={!!open}
        onClose={() => setOpenId(null)}
      >
        {open && <DraftPreview key={open.id} draft={open} />}
      </SidePanel>
    </div>
  )
}

export function DraftPreview({ draft }: { draft: Draft }) {
  const data = useData()
  const { actor } = useOutreach()
  const action = useAction()
  const l = findLead(data, draft.leadId)
  const [subject, setSubject] = useState(draft.subject)
  const [body, setBody] = useState(draft.body)
  const editable = EDITABLE.includes(draft.emailStatus)
  const changed = subject !== draft.subject || body !== draft.body

  return (
    <div className="stack">
      {draft.reviewNote && <div className="ob-note ob-note-bad">{draft.reviewNote}</div>}
      <ActionNote error={action.error} message={action.message} />
      <Facts
        rows={[
          { label: 'To', value: `${dash(l?.name)} <${dash(l?.email)}>` },
          { label: 'Subject', value: <b>{draft.subject}</b> },
          { label: 'Word count', value: draft.words },
          {
            label: 'Personalization',
            value: <Chip tone={LEVEL_TONE[draft.personalization]}>{draft.personalization}</Chip>,
          },
          {
            label: 'Status',
            value: <Chip tone={DRAFT_TONE[draft.status]}>{draft.status}</Chip>,
          },
          { label: 'Email', value: draft.emailStatus.replace('_', ' ') },
          {
            label: 'Approved',
            value: draft.approvedAt ? `${draft.approvedAt} by ${dash(draft.approvedBy)}` : '-',
          },
        ]}
      />
      {editable ? (
        <div className="stack">
          <label className="field">
            Subject
            <input className="input" value={subject} onChange={(e) => setSubject(e.target.value)} />
          </label>
          <label className="field">
            Body
            <textarea
              className="input ob-textarea"
              rows={16}
              value={body}
              onChange={(e) => setBody(e.target.value)}
            />
          </label>
          <p className="small mut">
            The server checks again on save: 80–120 words, subject under 8 words, no pricing, and the four
            closing lines at the end.
          </p>
          <div className="ob-actions">
            <button
              type="button"
              className="ghost"
              disabled={!changed || action.busy}
              onClick={() =>
                void action.run(
                  () => liveApi.saveDraft(draft.id, subject, body, actor),
                  (r) =>
                    r.problems.length
                      ? `Saved. Still needs work: ${r.problems.join('; ')}`
                      : 'Saved. Checks passed.',
                )
              }
            >
              Save
            </button>
            <LiveButton
              label="Approve"
              title="Approve this email?"
              detail="It joins the send queue. It goes out only when an email provider is connected (sending is off until then), within the daily limit. A draft that fails the server check is refused."
              busy={action.busy}
              disabled={changed || draft.problems.length > 0 || draft.emailStatus === 'approved'}
              onConfirm={() =>
                void action.run(
                  () => liveApi.approveDrafts([draft.id], actor),
                  (r) =>
                    r.approved?.length ? 'Approved and queued.' : `Refused: ${r.refused?.[0]?.reason ?? ''}`,
                )
              }
            />
            <LiveButton
              ghost
              label="Reject"
              title="Reject this email?"
              detail="It will not be sent. Drafting again rewrites it."
              busy={action.busy}
              disabled={draft.emailStatus === 'rejected'}
              onConfirm={() =>
                void action.run(
                  () => liveApi.rejectDrafts([draft.id], actor),
                  () => 'Rejected.',
                )
              }
            />
          </div>
          {draft.problems.length > 0 && (
            <p className="small">Approve stays off until these are fixed: {draft.problems.join('; ')}.</p>
          )}
        </div>
      ) : (
        <pre className="os-body">{draft.body}</pre>
      )}
      <div>
        <h4>Facts used</h4>
        {draft.factsUsed.length ? (
          <Facts rows={factValues(l, draft.factsUsed)} />
        ) : (
          <p className="small mut">-</p>
        )}
      </div>
    </div>
  )
}
