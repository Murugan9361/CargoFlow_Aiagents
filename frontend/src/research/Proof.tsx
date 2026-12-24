import type { ReactNode } from 'react'
import type { FieldProof } from '../api/research'
import { safeLink } from '../components/Verification'
import { dayOf } from './when'

export const NOT_FOUND = 'Not found on a public source'
export const UNCONFIRMED = 'secondary source, unconfirmed'

/** Anything that was read on a page: where, what kind of source, when, and the exact words. */
export interface Sourced {
  source_url?: string | null
  source_type?: string | null
  fetched_at?: string | null
  snippet?: string | null
  method?: string | null
  note?: string | null
}

/** primary: the organisation's own site or a public body. Anything else is shown as it was sent. */
export function SourceBadge({ type }: { type?: string | null }) {
  if (!type) return null
  return <span className={`srcbadge ${type === 'primary' ? 'primary' : 'other'}`}>{type}</span>
}

/**
 * One value with its proof on one line: the value, whether it is confirmed, the kind of source, a link to the page,
 * the day it was read, and the exact words behind a click. Nothing is shown that the server did not send.
 */
export function ProofLine({ value, item, unconfirmed }: { value?: ReactNode; item: Sourced; unconfirmed?: boolean }) {
  const href = safeLink(item.source_url)
  const read = dayOf(item.fetched_at)
  const note = item.note ?? (unconfirmed && item.source_type === 'secondary' ? UNCONFIRMED : null)
  return (
    <div className={`proof${unconfirmed ? ' unconfirmed' : ''}`}>
      {value}
      {unconfirmed && <span className="pill warn">Unconfirmed</span>}
      <SourceBadge type={item.source_type} />
      {href && (
        <a className="srclink" href={href} target="_blank" rel="noopener noreferrer">
          Source ↗
        </a>
      )}
      {read && <small className="mut">read {read}</small>}
      {note && <small className="proofnote">{note}</small>}
      {item.snippet && (
        <details>
          <summary>Exact words</summary>
          <q>{item.snippet}</q>
          {item.method && <small className="mut"> · read as: {item.method}</small>}
        </details>
      )}
    </div>
  )
}

/** A web address as text, without its scheme. */
export const bare = (url: string) => url.replace(/^https?:\/\//, '').replace(/\/$/, '')

/**
 * One field of a row. A value that was not found says so. A value known only from a secondary source is marked as
 * not confirmed. When two sources give different values, both are shown, each with its own source.
 */
export function FieldLine({
  label,
  field,
  show = (value) => value,
  children,
}: {
  label: string
  field: FieldProof | undefined
  /** How the value is written, such as a web address without its scheme. */
  show?: (value: string) => string
  /** More values of the same kind, such as a second phone number. */
  children?: ReactNode
}) {
  const found = !!field && field.status !== 'not_found' && !!field.value
  const second = found ? safeLink(field.also_listed_in) : null
  return (
    <div className="field">
      <dt>{label}</dt>
      <dd>
        {found ? (
          <ProofLine value={<span className="fieldvalue">{show(field.value!)}</span>} item={field} unconfirmed={field.status !== 'verified'} />
        ) : (
          <span className="mut">{NOT_FOUND}</span>
        )}
        {second && (
          <small className="mut">
            The same value is on{' '}
            <a className="srclink" href={second} target="_blank" rel="noopener noreferrer">
              a second page ↗
            </a>
          </small>
        )}
        {found && !!field.conflicts?.length && (
          <div className="conflict" role="note">
            <small>
              <b>Sources disagree.</b> Another page gives:
            </small>
            {field.conflicts.map((other, i) => (
              <ProofLine key={`${other.value}-${i}`} value={<span className="fieldvalue">{show(other.value)}</span>} item={other} unconfirmed />
            ))}
          </div>
        )}
        {children}
      </dd>
    </div>
  )
}
