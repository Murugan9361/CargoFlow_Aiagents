import { useResultPage, type ResearchRun, type ResultRow } from '../api/research'
import { istDay } from '../lib/time'

// One page of what a search saved: the most the results endpoint gives at once.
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

const ACRONYMS = new Set(['it', 'bpo', 'hr', 'ai', 'ngo', 'ca', 'cha', 'nvocc', '3pl', 'sme', 'msme'])

/** "it companies" -> "IT companies": sentence case, with known acronyms in capitals. */
export function kindTitle(what: string): string {
  const words = what.split(' ').map((w) => (ACRONYMS.has(w.toLowerCase()) ? w.toUpperCase() : w))
  return `${words[0][0].toUpperCase()}${words[0].slice(1)}${words.length > 1 ? ' ' + words.slice(1).join(' ') : ''}`
}

/**
 * What a search was for, in a line, from that search's own stored request. Used where the server sends no title
 * (the list of earlier searches); an open run shows the title the server wrote for it.
 */
export function asked(run: ResearchRun): string {
  const q = run.query
  if (!q?.what) return 'Search'
  const place = [q.area, q.city].filter(Boolean).join(', ')
  const where = q.world ? 'worldwide' : place ? `in ${place}` : 'on given websites'
  return `${kindTitle(q.what)} ${where}`
}
