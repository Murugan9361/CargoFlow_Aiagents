import { Fragment, type ReactNode } from 'react'
import { useCanReview, useReview, type ResultRow } from '../api/research'
import { safeLink } from '../components/Verification'
import { wasSent } from './leads'

export type Tone = 'pill' | 'pill warn' | 'pill off'

const LEVEL: Record<string, [Tone, string]> = {
  verified: ['pill', '✓ Verified'],
  partial: ['pill warn', 'Partially verified'],
  unverified: ['pill warn', 'Unverified'],
  rejected: ['pill off', 'Rejected'],
}

export const Badge = ({ of: [tone, label] }: { of: [Tone, string] }) => <span className={tone}>{label}</span>

export function Out({ to, label }: { to: string | null | undefined; label?: string }) {
  if (!to) return <>—</>
  const text = label ?? to.replace(/^https?:\/\//, '').replace(/\/$/, '')
  const href = safeLink(to.includes('://') ? to : `https://${to}`)
  return href ? (
    <a className={label ? 'srclink' : undefined} href={href} target="_blank" rel="noopener noreferrer">
      {text} ↗
    </a>
  ) : (
    <>{text}</>
  )
}

export function Sources({ row }: { row: ResultRow }) {
  const links = (row.sources ?? []).filter((url) => safeLink(url))
  if (!links.length) return <>—</>
  return (
    <span className="leadsources">
      {links.map((url, i) => (
        <Out key={url} to={url} label={`Source ${i + 1}`} />
      ))}
    </span>
  )
}

export function Tiles({ of }: { of: [label: string, value: number][] }) {
  return (
    <dl className="tiles">
      {of.map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  )
}

/** A table that becomes one card per row on a phone. */
export function Grid({
  head,
  rows,
}: {
  head: string[]
  rows: { key: string | number; cells: ReactNode[] }[]
}) {
  if (!rows.length) return null
  return (
    <table className="tb fit results dash">
      <thead>
        <tr>
          {head.map((h) => (
            <th key={h} scope="col">
              {h}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={row.key}>
            {row.cells.map((cell, i) => (
              <td key={head[i]} data-label={head[i]}>
                {cell}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

export function LevelBadge({ row }: { row: ResultRow }) {
  return <Badge of={LEVEL[row.verification ?? 'unverified']!} />
}

function decision(r: ResultRow): [[Tone, string], string] {
  const outreach = wasSent(r)
    ? r.handoff === 'sent'
      ? `Sent to Outreach${r.handoff_at ? ` · ${new Date(r.handoff_at).toLocaleString()}` : ''}`
      : 'Queued for Outreach'
    : 'Not sent'
  if (r.review_status === 'approved') return [['pill', 'Approved'], outreach]
  if (r.review_status === 'rejected') return [['pill off', 'Rejected'], outreach]
  if (r.blocked_reason) return [['pill off', 'Cannot be approved'], outreach]
  return [['pill warn', 'Waiting for you'], outreach]
}

/** Approve or Reject one organisation. A row that cannot be approved says why and its Approve button is off. */
function RowButtons({ row }: { row: ResultRow }) {
  const review = useReview()
  const canReview = useCanReview()
  if (row.review_status || wasSent(row) || row.result === 'Duplicate') return null
  const reason = row.blocked_reason
  return (
    <div className="approvebuttons">
      <button
        type="button"
        className="btn"
        disabled={!canReview || !!reason || review.isPending}
        title={reason ?? undefined}
        onClick={() => review.mutate({ id: row.id, decision: 'approve' })}
      >
        Approve
      </button>
      <button
        type="button"
        className="ghost"
        disabled={!canReview || review.isPending}
        onClick={() => review.mutate({ id: row.id, decision: 'reject' })}
      >
        Reject
      </button>
      {review.error && (
        <small className="tone-text-bad" role="alert">
          {review.error.message}
        </small>
      )}
    </div>
  )
}

/** Saved organisations with their contacts, sources and what was decided. */
export function LeadsTable({ rows }: { rows: ResultRow[] }) {
  return (
    <Grid
      head={['Organisation', 'Contact details', 'Sources', 'Approval and Outreach']}
      rows={rows.map((r) => {
        const [badge, outreach] = decision(r)
        return {
          key: r.id,
          cells: [
            <>
              <b>{r.company}</b>
              <br />
              <LevelBadge row={r} />
            </>,
            <>
              {[r.phone, r.email, r.address].filter(Boolean).map((line) => (
                <Fragment key={line}>
                  {line}
                  <br />
                </Fragment>
              ))}
              {r.website ? <Out to={r.website} /> : !r.phone && !r.email && 'No public contact'}
            </>,
            <Sources row={r} />,
            <>
              <Badge of={badge} />
              <small className="stamp">{outreach}</small>
              {r.blocked_reason && !r.review_status && (
                <small className="stagenote amber" role="note">
                  {r.blocked_reason}
                </small>
              )}
              <RowButtons row={r} />
            </>,
          ],
        }
      })}
    />
  )
}
