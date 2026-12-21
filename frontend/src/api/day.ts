/** Calendar days in India, for "today" and "yesterday". */
const ZONE = 'Asia/Kolkata'
/** The service stores UTC and may leave the zone off. */
const utc = (stamp: string) => new Date(/(Z|[+-]\d\d:\d\d)$/.test(stamp) ? stamp : `${stamp}Z`)
const dayKey = (date: Date) => date.toLocaleDateString('en-CA', { timeZone: ZONE })

/** Calendar days between a stored time and now: 0 is today. */
export const daysAgo = (stamp: string, now = new Date()) =>
  Math.round((Date.parse(dayKey(now)) - Date.parse(dayKey(utc(stamp)))) / 86_400_000)

export const activeOn = (stamp: string, day: Date) => dayKey(utc(stamp)) === dayKey(day)
export const shortDate = (date: Date) =>
  date.toLocaleDateString('en-IN', { timeZone: ZONE, day: 'numeric', month: 'short' })
export const timeOf = (stamp: string) =>
  utc(stamp).toLocaleTimeString('en-IN', { timeZone: ZONE, hour: 'numeric', minute: '2-digit' })
export const dateOf = (stamp: string) => shortDate(utc(stamp))
export const newestFirst = <T extends { updated_at: string }>(rows: T[]) =>
  [...rows].sort((a, b) => utc(b.updated_at).getTime() - utc(a.updated_at).getTime())

/** Today, yesterday and everything before, leaving out the empty groups. */
export function byDay<T extends { updated_at: string }>(rows: T[], now = new Date()) {
  const before = new Date(now.getTime() - 86_400_000)
  const sorted = newestFirst(rows)
  const today = sorted.filter((r) => activeOn(r.updated_at, now))
  const yesterday = sorted.filter((r) => activeOn(r.updated_at, before))
  return [
    { title: `Today · ${shortDate(now)}`, rows: today, stamp: timeOf },
    { title: `Yesterday · ${shortDate(before)}`, rows: yesterday, stamp: timeOf },
    {
      title: 'Before',
      rows: sorted.filter((r) => !today.includes(r) && !yesterday.includes(r)),
      stamp: dateOf,
    },
  ].filter((group) => group.rows.length)
}
