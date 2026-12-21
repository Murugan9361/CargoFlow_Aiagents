import type { Call } from '../../api/calling'

const utc = (iso: string) => new Date(iso.endsWith('Z') ? iso : `${iso}Z`)
const IST = 'Asia/Kolkata'

/** Server times are UTC without a zone. They are shown in India time. */
export const hm = (iso: string | null) =>
  iso ? utc(iso).toLocaleTimeString('en-GB', { timeZone: IST, hour: '2-digit', minute: '2-digit' }) : '—'
export const dayHm = (iso: string | null) =>
  iso
    ? `${utc(iso).toLocaleDateString('en-GB', { timeZone: IST, weekday: 'short' })} ${hm(iso)}`
    : '—'
export const stamp = (iso: string | null) =>
  iso ? `${utc(iso).toLocaleDateString('en-GB', { timeZone: IST, day: 'numeric', month: 'short' })} ${hm(iso)}` : '—'
export const mmss = (s: number | null) =>
  s === null ? '—' : `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`
export const toUtc = (local: string) => (local ? new Date(local).toISOString() : undefined)

/** Phone numbers are shown with the middle hidden. */
export const mask = (phone: string) =>
  phone.length < 8
    ? phone || '—'
    : `${phone.slice(0, 6)}${phone.slice(6, -3).replace(/\d/g, 'x')}${phone.slice(-3)}`

export const agentName = (id: string) => `${id[0].toUpperCase()}${id.slice(1)} agent`

export const dndText = (c: Call) => (c.dnd === null ? 'DND unknown' : c.dnd ? 'On DND' : 'DND clear')
export const consentText = (c: Call) =>
  c.dnd ? 'do not call' : c.consent ? 'consent on file' : c.asked_for_call ? 'asked for a call' : 'no consent on record'

export function queueStatus(c: Call): string {
  if (c.status === 'queued') return 'Waiting'
  if (c.status === 'calling') return 'Calling'
  if (c.status === 'no_answer') return `Retry ${hm(c.retry_at)}`
  if (c.status === 'callback') return `Callback ${hm(c.callback_at)}`
  if (c.status === 'blocked') return 'Blocked'
  return c.outcome_label
}
