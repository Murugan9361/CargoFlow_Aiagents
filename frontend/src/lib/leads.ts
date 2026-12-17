import { STAGES, type Lead } from '../api/types'
import { bandFor, totalScore } from './score'

export interface LeadFilters {
  search: string
  stage: string
  band: string
  city: string
  owner: string
  language: string
}

export const NO_FILTERS: LeadFilters = { search: '', stage: '', band: '', city: '', owner: '', language: '' }
export const UNASSIGNED = 'Unassigned'

export function filterLeads(leads: Lead[], f: LeadFilters): Lead[] {
  const q = f.search.trim().normalize('NFC').toLocaleLowerCase()
  return leads.filter(
    (l) =>
      (!q ||
        [l.company, l.contact.name, l.city, l.type].some((v) =>
          v.normalize('NFC').toLocaleLowerCase().includes(q),
        )) &&
      (!f.stage || l.stage === f.stage) &&
      (!f.band || bandFor(l.score) === f.band) &&
      (!f.city || l.city === f.city) &&
      (!f.owner || (l.owner ?? UNASSIGNED) === f.owner) &&
      (!f.language || l.language === f.language),
  )
}

export type SortKey = 'company' | 'city' | 'stage' | 'score' | 'owner' | 'lastTouchAt'
export type SortDir = 'asc' | 'desc'

const stageIndex = (l: Lead) => STAGES.findIndex((s) => s.id === l.stage)

function value(l: Lead, key: SortKey): string | number | null {
  switch (key) {
    case 'score':
      return l.score ? totalScore(l.score) : null
    case 'stage':
      return stageIndex(l)
    default:
      return l[key]
  }
}

/** Empty values (no score, no owner) sort last in both directions. */
export function sortLeads(leads: Lead[], key: SortKey, dir: SortDir): Lead[] {
  const sign = dir === 'asc' ? 1 : -1
  return [...leads].sort((a, b) => {
    const x = value(a, key)
    const y = value(b, key)
    if (x === null || y === null) return x === y ? 0 : x === null ? 1 : -1
    if (typeof x === 'number' && typeof y === 'number') return sign * (x - y)
    return sign * String(x).localeCompare(String(y))
  })
}

export function paginate<T>(items: T[], page: number, size: number) {
  const pages = Math.max(1, Math.ceil(items.length / size))
  const current = Math.min(Math.max(1, Math.trunc(page) || 1), pages)
  return { items: items.slice((current - 1) * size, current * size), page: current, pages }
}
