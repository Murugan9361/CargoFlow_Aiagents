/**
 * "Awaiting your approval": what the Research Agent submitted, before anything is drafted or sent. Each card is one
 * Research run. A person approves every organisation, or unticks some and approves the rest, or rejects; only then
 * does the service draft, and only for the approved leads. The page shows what the service answers and nothing
 * else: no count here is computed from anything but the submission itself.
 */
import { useCallback, useState, type ReactNode } from 'react'
import { Empty, ErrorState, Loading } from '../../../components/States'
import { istDate } from '../../../lib/time'
import { useOutreach } from '../DataContext'
import {
  submissionApi,
  utc,
  when,
  type ApproveResult,
  type RejectResult,
  type SourceRef,
  type Submission,
  type SubmissionLead,
} from '../live'
import { dash, type Tone } from '../model'
import { useDecision, useDraftingPoll, useSubmissions } from '../submissions'
import { CheckAll, CheckCell, Chip } from '../ui'

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`

/** Only a web address becomes a link: anything else (javascript:, data:, a bare word) stays text. */
function webAddress(url: string | null | undefined): string | null {
  if (!url) return null
  try {
    const u = new URL(url.trim())
    return u.protocol === 'http:' || u.protocol === 'https:' ? url.trim() : null
  } catch {
    return null
  }
}

const sentence = (parts: (string | false | null | undefined)[]) => parts.filter(Boolean).join(' ')

/** What the service left out of an approval, so a person sees it instead of a silent gap. Null when nothing. */
function approveNote(r: ApproveResult): string | null {
  if (!r.skipped.length && !r.already) return null
  return sentence([
    `Approved ${r.approved.length}.`,
    r.already > 0 && `${r.already} already approved.`,
    r.skipped.length > 0 && `Not approved: ${r.skipped.map((s) => `lead ${s.id}: ${s.why}`).join('; ')}.`,
  ])
}
function rejectNote(r: RejectResult): string | null {
  if (!r.skipped.length) return null
  return `Rejected ${r.rejected.length}. Not rejected: ${r.skipped.map((s) => `lead ${s.id}: ${s.why}`).join('; ')}.`
}

export function AwaitingApproval() {
  const subs = useSubmissions()
  // A card stays where it is after a decision, so its result and its drafting progress are not lost from view.
  const [decided, setDecided] = useState<number[]>([])
  const keep = useCallback((runId: number) => setDecided((d) => (d.includes(runId) ? d : [...d, runId])), [])

  const list = subs.data
  const cards = (list ?? []).filter((s) => s.awaiting > 0 || decided.includes(s.run_id))
  const approved = (list ?? []).filter(
    (s) => s.awaiting === 0 && s.approved > 0 && !decided.includes(s.run_id),
  )

  return (
    <section className="stack" aria-labelledby="os-awaiting-title">
      <h3 id="os-awaiting-title">Awaiting your approval</h3>
      {!list ? (
        subs.isError ? (
          <ErrorState error={subs.error} onRetry={() => void subs.refetch()} />
        ) : (
          <Loading />
        )
      ) : (
        <>
          {subs.isError && (
            <p className="ob-note ob-note-bad" role="alert">
              Could not refresh the list:{' '}
              {subs.error instanceof Error ? subs.error.message : 'the service did not answer'}.
            </p>
          )}
          {cards.length === 0 ? (
            <Empty>
              Nothing is waiting for your approval. Leads from the Research Agent appear here before any email
              is drafted.
            </Empty>
          ) : (
            <div className="os-subs">
              {cards.map((s) => (
                <SubmissionCard key={s.run_id} sub={s} onDecided={keep} />
              ))}
            </div>
          )}
          {approved.length > 0 && (
            <details className="card">
              <summary>{`Approved submissions (${approved.length})`}</summary>
              <ul className="ob-list">
                {approved.map((s) => (
                  <li key={s.run_id}>
                    <span>
                      <b>{s.title}</b>
                      <span className="stamp">From Research run {s.run_id}</span>
                      <ProgressLine sub={s} />
                    </span>
                  </li>
                ))}
              </ul>
            </details>
          )}
        </>
      )}
    </section>
  )
}

/** "Approved 22 by admin at … · drafting 8 of 19": read again every 3 s until drafting is done. */
function ProgressLine({ sub }: { sub: Submission }) {
  const poll = useDraftingPoll(sub)
  const d = sub.drafting
  const head = `Approved ${sub.approved} by ${dash(sub.approved_by)} at ${when(sub.approved_at)}`
  const progress =
    d.state === 'done'
      ? `drafted ${d.written} of ${d.total}` +
        (d.needs_review > 0 ? `, ${d.needs_review} need review` : '') +
        (d.skipped > 0 ? `, ${d.skipped} skipped` : '')
      : `drafting ${d.written} of ${d.total}`
  return (
    <>
      <p className="small">{`${head} · ${progress}`}</p>
      {poll.isError && (
        <p className="small ob-note ob-note-bad" role="alert">
          Could not read the drafting progress:{' '}
          {poll.error instanceof Error ? poll.error.message : 'the service did not answer'}.
        </p>
      )}
    </>
  )
}

function SubmissionCard({ sub, onDecided }: { sub: Submission; onDecided: (runId: number) => void }) {
  const { actor } = useOutreach()
  const [reviewing, setReviewing] = useState(false)
  const [unticked, setUnticked] = useState<number[]>([])
  const [armed, setArmed] = useState(false)
  const decided = useCallback(() => onDecided(sub.run_id), [onDecided, sub.run_id])
  const decision = useDecision(decided)

  const waiting = sub.leads.filter((l) => l.approval_status === 'pending_approval')
  const ticked = waiting.filter((l) => !unticked.includes(l.id)).map((l) => l.id)
  const toggle = (id: number) => setUnticked((u) => (u.includes(id) ? u.filter((x) => x !== id) : [...u, id]))

  const approve = () =>
    void decision
      .run(
        'approve',
        () => submissionApi.approve(sub.run_id, reviewing ? ticked : undefined, actor),
        approveNote,
      )
      .then((ok) => {
        if (ok) {
          setReviewing(false)
          setUnticked([])
        }
      })
  const reject = () => {
    setArmed(false)
    void decision.run('reject', () => submissionApi.reject(sub.run_id, undefined, actor), rejectNote)
  }

  const chip: { tone: Tone; label: string } =
    sub.awaiting > 0
      ? { tone: 'amber', label: 'Awaiting approval' }
      : sub.approved > 0
        ? { tone: 'green', label: 'Approved' }
        : { tone: 'grey', label: 'Rejected' }

  return (
    <section className="card stack" aria-label={`Submission: ${sub.title}`}>
      <div className="os-sub-head">
        <h4>{sub.title}</h4>
        <Chip tone={chip.tone}>{chip.label}</Chip>
      </div>
      <p className="small mut">{`From Research run ${sub.run_id} · submitted ${when(sub.submitted_at)} by ${sub.submitted_by}`}</p>
      <p>{`${plural(sub.total, 'organisation')} · ${sub.with_email} with email · ${sub.phone_only} phone only`}</p>
      {sub.awaiting > 0 && <p className="small">Nothing is drafted or sent until you approve.</p>}
      {sub.approved > 0 && <ProgressLine sub={sub} />}
      {sub.awaiting === 0 && sub.approved === 0 && sub.rejected > 0 && (
        <p className="small">{`Rejected ${plural(sub.rejected, 'organisation')}. Nothing is drafted or sent for them.`}</p>
      )}

      {decision.error && (
        <p className="ob-note ob-note-bad" role="alert">
          {decision.error}
        </p>
      )}
      {decision.note && (
        <p className="ob-note ob-note-ok" role="status">
          {decision.note}
        </p>
      )}

      {sub.awaiting > 0 && (
        <div className="ob-actions">
          <button
            type="button"
            className="btn"
            disabled={decision.busy || (reviewing && ticked.length === 0)}
            aria-busy={decision.busy}
            onClick={approve}
          >
            {reviewing ? `Approve ${ticked.length} selected` : `Approve all ${sub.awaiting}`}
          </button>
          <button
            type="button"
            className="ghost"
            aria-expanded={reviewing}
            disabled={decision.busy}
            onClick={() => setReviewing((r) => !r)}
          >
            {reviewing ? 'Hide the list' : 'Review and untick'}
          </button>
          {armed ? (
            <>
              <span className="small">
                {`Reject ${sub.awaiting === 1 ? 'the 1 organisation' : `all ${sub.awaiting} organisations`}?`}
              </span>
              <button type="button" className="btn" disabled={decision.busy} onClick={reject}>
                Confirm reject
              </button>
              <button
                type="button"
                className="ghost"
                disabled={decision.busy}
                onClick={() => setArmed(false)}
              >
                Cancel
              </button>
            </>
          ) : (
            <button type="button" className="ghost" disabled={decision.busy} onClick={() => setArmed(true)}>
              Reject
            </button>
          )}
        </div>
      )}

      {reviewing && sub.awaiting > 0 && (
        <div className="tablewrap">
          <table className="tb fit ob-table">
            <thead>
              <tr>
                <CheckAll
                  label="Select every organisation shown"
                  ids={waiting.map((l) => l.id)}
                  selected={ticked}
                  setAll={(ids, on) => setUnticked(on ? [] : ids)}
                />
                <th scope="col">Organisation</th>
                <th scope="col">Email and phone</th>
                <th scope="col">Website</th>
                <th scope="col">Evidence</th>
                <th scope="col">Status</th>
              </tr>
            </thead>
            <tbody>
              {sub.leads.map((l) => (
                <ReviewRow key={l.id} lead={l} ticked={ticked.includes(l.id)} onToggle={() => toggle(l.id)} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

const STATUS: Record<SubmissionLead['approval_status'], { tone: Tone; label: string }> = {
  pending_approval: { tone: 'amber', label: 'Awaiting' },
  approved: { tone: 'green', label: 'Approved' },
  rejected: { tone: 'grey', label: 'Rejected' },
}

function ReviewRow({
  lead,
  ticked,
  onToggle,
}: {
  lead: SubmissionLead
  ticked: boolean
  onToggle: () => void
}) {
  const status = STATUS[lead.approval_status]
  const site = webAddress(lead.website)
  return (
    <tr>
      {lead.approval_status === 'pending_approval' ? (
        <CheckCell label={`Select ${lead.company_name}`} checked={ticked} onChange={onToggle} />
      ) : (
        <td className="os-check" />
      )}
      <td data-label="Organisation">
        <b>{lead.company_name}</b>
      </td>
      <td data-label="Email and phone" className="ob-wrap small">
        {lead.email && <div>{lead.email}</div>}
        {lead.phone && <div>{lead.phone}</div>}
        {!lead.email && !lead.phone && '-'}
      </td>
      <td data-label="Website" className="ob-wrap small">
        {!lead.website ? (
          '-'
        ) : site ? (
          <a href={site} target="_blank" rel="noopener noreferrer">
            {lead.website}
          </a>
        ) : (
          lead.website
        )}
      </td>
      <td data-label="Evidence" className="small">
        <Evidence lead={lead} />
      </td>
      <td data-label="Status">
        <Chip tone={status.tone}>{status.label}</Chip>
      </td>
    </tr>
  )
}

/** Where each value was read: a link to the page, and the day it was fetched. A value with no source says so. */
function Evidence({ lead }: { lead: SubmissionLead }) {
  const items: ReactNode[] = []
  if (lead.email)
    items.push(
      lead.email_source ? (
        <Source key="email" label="email: page" source={lead.email_source} />
      ) : (
        <span key="email" className="os-warn">
          email: no source recorded
        </span>
      ),
    )
  if (lead.phone)
    items.push(
      lead.phone_source ? (
        <Source key="phone" label="phone: page" source={lead.phone_source} />
      ) : (
        <span key="phone" className="os-warn">
          phone: no source recorded
        </span>
      ),
    )
  const shown = new Set([lead.email && lead.email_source?.url, lead.phone && lead.phone_source?.url])
  lead.evidence
    .filter((e) => !shown.has(e.url))
    .forEach((e, i) => items.push(<Source key={`page-${i}`} label="source: page" source={e} />))
  if (items.length === 0) return <>-</>
  return <div className="os-evidence">{items}</div>
}

function Source({ label, source }: { label: string; source: SourceRef }) {
  const href = webAddress(source.url)
  const day = source.fetched_at ? istDate(new Date(utc(source.fetched_at))) : null
  return (
    <span className="os-source">
      {href ? (
        <a href={href} target="_blank" rel="noopener noreferrer" title={source.url}>
          {label}
        </a>
      ) : (
        <span className="os-warn" title={source.url}>
          {label.replace('page', 'not a web address')}
        </span>
      )}
      {day && <span className="stamp">{day}</span>}
    </span>
  )
}
