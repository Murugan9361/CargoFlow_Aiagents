import { Fragment, useEffect, useMemo, useState } from 'react'
import {
  useCanReview,
  useGate,
  useGateAction,
  type Batch,
  type ContactProof,
  type GateView,
  type RowEvidence,
  type RowView,
  type RunSnapshot,
} from '../api/research'
import { Badge, type Tone } from './parts'
import { bare, FieldLine, ProofLine } from './Proof'
import { dayOf, timeOf } from './when'

/** "4:52 pm IST", whatever the browser's own time zone is. */
export const timeIST = timeOf

const leads = (n: number) => `${n} ${n === 1 ? 'lead' : 'leads'}`

export const BATCH_STATE: Record<Batch['state'], string> = {
  complete: 'Complete',
  collecting: 'Collecting',
  waiting: 'Waiting',
}

function status(row: RowView): [Tone, string] {
  if (row.sent_at) return ['pill', `Sent to Outreach · ${timeIST(row.sent_at)}`]
  if (row.review_status === 'rejected') return ['pill off', 'Rejected']
  if (row.review_status === 'approved') return ['pill', 'Approved']
  return row.verified ? ['pill', '✓ Verified'] : ['pill warn', 'Unverified']
}

/** One email or phone, the page it was read from, and the words around it on that page. */
function Contact({ item }: { item: ContactProof }) {
  return (
    <ProofLine value={<span>{item.value}</span>} item={item} unconfirmed={item.source_type === 'secondary'} />
  )
}

/** A row that carries no per-field proof (it did not come from the web): its contacts as they were stored. */
function Contacts({ row }: { row: RowView }) {
  const emails = row.emails?.length ? row.emails : row.email ? [{ value: row.email }] : []
  const phones = row.phones?.length ? row.phones : row.phone ? [{ value: row.phone }] : []
  if (!emails.length && !phones.length) return <span className="mut">No public email or phone</span>
  return (
    <>
      {[...emails, ...phones].map((item) => (
        <Contact key={item.value} item={item} />
      ))}
    </>
  )
}

/** Website, kind, location, address, email and phone, each with where it was read. */
function Fields({ row, evidence }: { row: RowView; evidence: RowEvidence }) {
  // Further emails and phones found on its pages. The one already shown as the field is not repeated.
  const more = (all: ContactProof[] | undefined, shown: string | null | undefined) =>
    (all ?? []).filter((item) => item.value !== shown).map((item) => <Contact key={item.value} item={item} />)
  return (
    <dl className="fields">
      <FieldLine label="Website" field={evidence.website} show={bare} />
      <FieldLine label="Kind" field={evidence.kind} />
      <FieldLine label="Location" field={evidence.location} />
      <FieldLine label="Address" field={evidence.address} />
      <FieldLine label="Email" field={evidence.email}>
        {more(row.emails, evidence.email?.value)}
      </FieldLine>
      <FieldLine label="Phone" field={evidence.phone}>
        {more(row.phones, evidence.phone?.value)}
      </FieldLine>
    </dl>
  )
}

/** The name with its own source, its place in the ranking, how it was found and which country it is in. */
function Organisation({ row, evidence }: { row: RowView; evidence: RowEvidence | null }) {
  const name = evidence?.name
  const named = !!name && name.status !== 'not_found' && !!name.value
  return (
    <>
      {named ? (
        <ProofLine value={<b>{row.name}</b>} item={name} unconfirmed={name.status !== 'verified'} />
      ) : (
        <b>{row.name}</b>
      )}
      {!evidence && row.website && (
        <>
          <br />
          <small className="mut">{bare(row.website)}</small>
        </>
      )}
      {row.rank != null && (
        <ProofLine value={<span className="rank">{`#${row.rank}`}</span>} item={evidence?.ranking ?? {}} />
      )}
      {row.listed_only && <span className="pill warn">Named by the list only</span>}
      {row.found_via && (
        <ProofLine
          value={<small className="mut">Found through</small>}
          item={{ ...row.found_via, source_url: row.found_via.url }}
        />
      )}
      {row.country_name && (
        <small className="rowcountry">
          <span>{row.country_name}</span>
          {row.country_basis && <span className="mut"> · from {row.country_basis}</span>}
        </small>
      )}
      {row.blocked && <span className="pill off">Blocked country</span>}
    </>
  )
}

/** Why a row has no checkbox, in the owner's words. */
function whyNot(row: RowView): string {
  const reason = (row.reason ?? '').replace(/^Cannot be approved: /, '')
  if (/no email or phone/i.test(reason)) return 'Cannot be approved: no public email or phone'
  return `Cannot be approved: ${reason.replace(/\.$/, '') || 'not verified'}`
}

/**
 * Review, then one decision. Every organisation the run found is listed with where each value came from; only
 * Verified rows have a checkbox. The bar stays at the bottom while the run waits. Nothing is sent before a button
 * here (or "approve" in the chat). A large run is listed batch by batch while it is still being collected.
 */
export function ReviewGate({ snapshot }: { snapshot: RunSnapshot | undefined }) {
  const runId = snapshot?.run_id ?? null
  const finished = !!snapshot?.finished
  const live = useGate(runId, finished).data
  const gate: GateView | undefined = live ?? snapshot?.gate
  const act = useGateAction()
  const canReview = useCanReview()
  const rows = useMemo(() => snapshot?.rows ?? [], [snapshot?.rows])
  const readyIds = useMemo(
    // A row is offered only if the server would send it: Verified, not from a blocked country, not sent or rejected.
    () =>
      rows
        .filter((r) => r.verified && !r.blocked && !r.sent_at && r.review_status !== 'rejected')
        .map((r) => r.id),
    [rows],
  )
  // Every Verified row starts ticked. A new set of rows starts again.
  const key = readyIds.join(',')
  const [ticked, setTicked] = useState<Set<number>>(new Set(readyIds))
  useEffect(() => setTicked(new Set(key ? key.split(',').map(Number) : [])), [key])
  const [hidden, setHidden] = useState(false)
  useEffect(() => setHidden(false), [runId])

  const batches = snapshot?.batches?.length ? snapshot.batches : (gate?.batches ?? [])
  // A run that is still collecting is listed only when it has batches: one of them may already be approved.
  if (!snapshot || !gate || (!finished && !batches.length)) return null
  const chosen = readyIds.filter((id) => ticked.has(id))
  const busy = act.isPending
  const sending = busy || gate.state === 'sending' || gate.state === 'approved'
  const run = (action: 'approve' | 'reject' | 'not-now', ids?: number[]) =>
    act.mutate(
      { run: snapshot.run_id, action, ids },
      { onSuccess: () => action === 'not-now' && setHidden(true) },
    )
  const toggle = (id: number) =>
    setTicked((old) => {
      const next = new Set(old)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  const outreach = live?.outreach
  const offline = !!outreach && outreach.online === false && outreach.queued > 0

  return (
    <div className="reviewgate" role="region" aria-label="Review and approval">
      <p className="reviewhead">
        <b>Review list</b>{' '}
        <small className="mut">
          · {rows.length} found · {gate.ready} ready for your approval
        </small>
      </p>
      {!finished && (
        <p className="stagenote" role="note">
          The search is still running. A complete batch can be approved from the batches above; the rest
          follows.
        </p>
      )}
      {gate.state === 'nothing_to_send' && (
        <p className="stagenote amber" role="note">
          <b>Nothing to send.</b> {gate.note}
        </p>
      )}
      {gate.state === 'cancelled' && (
        <p className="stagenote" role="note">
          Cancelled. Nothing was sent.
        </p>
      )}
      {rows.length > 0 && (
        <table className="tb fit results dash reviewtable">
          <thead>
            <tr>
              <th scope="col">
                <span className="sr-only">Send</span>
              </th>
              <th scope="col">#</th>
              <th scope="col">Organisation</th>
              <th scope="col">Details and sources</th>
              <th scope="col">Status</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row, i) => {
              const tickable = finished && readyIds.includes(row.id)
              const evidence = row.evidence && Object.keys(row.evidence).length ? row.evidence : null
              const batch = batches.find((b) => b.number === (row.batch ?? 1))
              const heads = !!batch && (i === 0 || (rows[i - 1]!.batch ?? 1) !== (row.batch ?? 1))
              const checked = dayOf(row.checked_at)
              return (
                <Fragment key={row.id}>
                  {heads && (
                    <tr className="batchrow">
                      <th scope="rowgroup" colSpan={5}>
                        Batch {batch.number} · {BATCH_STATE[batch.state] ?? batch.state} · {batch.rows} of{' '}
                        {batch.size} rows
                      </th>
                    </tr>
                  )}
                  <tr>
                    <td data-label="Send">
                      {tickable && (
                        <input
                          type="checkbox"
                          aria-label={`Send ${row.name}`}
                          checked={ticked.has(row.id)}
                          disabled={sending || !canReview}
                          onChange={() => toggle(row.id)}
                        />
                      )}
                    </td>
                    <td data-label="#">{row.number ?? i + 1}</td>
                    <td data-label="Organisation">
                      <Organisation row={row} evidence={evidence} />
                    </td>
                    <td data-label="Details and sources">
                      {evidence ? <Fields row={row} evidence={evidence} /> : <Contacts row={row} />}
                    </td>
                    <td data-label="Status">
                      <Badge of={status(row)} />
                      {!row.verified && !row.sent_at && row.review_status !== 'rejected' && (
                        <small className="stagenote amber" role="note">
                          {whyNot(row)}
                        </small>
                      )}
                      {row.stale && !row.sent_at && (
                        <small className="stagenote amber" role="note">
                          Will be re-checked before sending
                        </small>
                      )}
                      {row.caution && !row.sent_at && (
                        <small className="stagenote" role="note">
                          {row.caution}
                        </small>
                      )}
                      {checked && (
                        <small className="stamp">
                          Checked {checked}
                          {row.checked_by ? ` · by ${row.checked_by}` : ''}
                        </small>
                      )}
                      {row.compliance_note && (
                        <details className="compliance">
                          <summary>Compliance note</summary>
                          <p>{row.compliance_note}</p>
                        </details>
                      )}
                    </td>
                  </tr>
                </Fragment>
              )
            })}
          </tbody>
        </table>
      )}

      {gate.open && !hidden && (
        <div className="approvalbar" role="group" aria-label="Approve and send">
          <div>
            <b>
              {gate.ready} ready to send to the Outreach Agent
              {gate.approval_where === 'outreach' ? ' for approval there' : ''}
            </b>
            <small className="mut">
              {chosen.length} selected · {gate.with_email ?? gate.emails} with email · {gate.phone_only ?? 0}{' '}
              phone only · nothing is sent until you approve
            </small>
          </div>
          <div className="approvebuttons">
            <button
              type="button"
              className="btn"
              disabled={!canReview || sending || !chosen.length}
              onClick={() => run('approve', chosen)}
            >
              {sending ? 'Sending...' : `Approve selected (${chosen.length})`}
            </button>
            <button
              type="button"
              className="btn"
              disabled={!canReview || sending || !gate.ready}
              onClick={() => run('approve')}
            >
              {sending ? 'Sending...' : `Approve all verified (${gate.ready})`}
            </button>
            <button
              type="button"
              className="ghost"
              disabled={!canReview || sending || !chosen.length}
              onClick={() => run('reject', chosen)}
            >
              Reject selected
            </button>
            <button type="button" className="ghost" disabled={sending} onClick={() => run('not-now')}>
              Not now
            </button>
          </div>
        </div>
      )}
      {gate.open && hidden && (
        <p className="small mut" role="status">
          {leads(gate.ready)} still waiting for your approval.{' '}
          <button type="button" className="chip" onClick={() => setHidden(false)}>
            Review now
          </button>
        </p>
      )}
      <div className="gatestatus" aria-live="polite">
        {sending && <p role="status">Sending...</p>}
        {!sending && gate.sent > 0 && (
          <p role="status">
            Sent {gate.sent} to the Outreach Agent
            {gate.approval_where === 'outreach' ? ' for approval there' : ''}
            {gate.sent_at ? ` at ${timeIST(gate.sent_at)}` : ''}.
          </p>
        )}
        {offline && (
          <p className="stagenote amber" role="note">
            Outreach is offline: {outreach.queued} queued. They will arrive when it is back.
          </p>
        )}
        {!sending && act.data?.message && <p className="small mut">{act.data.message}</p>}
        {act.error && (
          <p className="small tone-text-bad" role="alert">
            {act.error.message}
          </p>
        )}
      </div>
    </div>
  )
}
