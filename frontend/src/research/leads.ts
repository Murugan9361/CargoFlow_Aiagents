import { useResultPage, type ResearchRun, type ResultRow } from '../api/research'
import { istDay } from '../lib/time'

// The server saves at most 50 in one search.
const ALL = 100

/** Everything one search saved. */
export function useRunLeads(run: ResearchRun) {
  const dates = { from: istDay(new Date(run.started_at)), to: istDay(new Date()), city: '' }
  // Read only once the search is complete, so a half-saved list is never shown or approved.
  const options = { q: '', review: 'all' as const, page: 1, run: run.id, size: ALL }
  return useResultPage(dates, 'web', options, false, run.status === 'completed')
}

export const wasSent = (row: ResultRow) => !!row.handoff && row.handoff !== 'rejected'

/** Can still be approved and sent. The server checks this again. */
export const canGoToOutreach = (row: ResultRow) =>
  !row.blocked_reason && row.result !== 'Duplicate' && row.review_status !== 'rejected' && !wasSent(row)

/** What a search was for, in a line. */
export function asked(run: ResearchRun): string {
  const q = run.query
  if (!q) return 'Logistics companies'
  const place = [q.area, q.city].filter(Boolean).join(', ')
  const where = place ? `${q.radius_km ? `within ${q.radius_km} km of` : 'in'} ${place}` : 'on given websites'
  return `${q.what[0].toUpperCase()}${q.what.slice(1)} ${where}`
}
