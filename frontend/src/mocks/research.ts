/** Mock data for the Research Agent page. Every company here is invented. */
import type { ResearchData, ResearchFilters, ResearchRun } from '../api/research'
import { istDay, shiftDay } from '../lib/time'

type Row = ResearchData['recent'][number] & { day: string; verified: boolean }

// One week of the reference screen: 428 companies, Monday to Sunday.
const PER_WEEKDAY = [34, 62, 71, 58, 80, 74, 49] // index = Date#getUTCDay(), Sunday first
const RESULTS: [string, number][] = [
  ['Enriched', 311],
  ['Duplicate', 57],
  ['No phone found', 28],
  ['No decision maker', 20],
  ['Out of profile', 12],
]
const TYPES: [string, number][] = [
  ['Forwarder', 132],
  ['CHA', 88],
  ['NVOCC', 51],
  ['3PL', 22],
  ['Courier', 18],
]
const CITY_SHARES: [string, number][] = [
  ['Chennai', 45],
  ['Mumbai', 25],
  ['Tuticorin', 15],
  ['Nhava Sheva', 15],
]
const NAMES = [
  'BlueWave',
  'Harbourline',
  'SouthGate',
  'Coromandel',
  'முருகன்',
  'Pearl Coast',
  'Konkan',
  'காவேரி',
  'Eastport',
  'Deccan',
  'வைகை',
  'Sahyadri',
  'Marina',
]
const SUFFIX: Record<string, string> = {
  Forwarder: 'Freight Forwarders',
  CHA: 'Clearing Agency',
  NVOCC: 'Container Lines',
  '3PL': 'Logistics',
  Courier: 'Couriers',
}

/** `total` labels in the given proportions, evenly interleaved so any slice looks like the whole. */
function spread(parts: [string, number][], total: number): string[] {
  const sum = parts.reduce((s, [, n]) => s + n, 0)
  const given = parts.map(() => 0)
  return Array.from({ length: total }, (_, i) => {
    let best = 0
    let gap = -Infinity
    parts.forEach(([, n], p) => {
      const behind = (n / sum) * (i + 1) - given[p]!
      if (behind > gap) [best, gap] = [p, behind]
    })
    given[best]!++
    return parts[best]![0]
  })
}

function build(today: string): Row[] {
  const rows: Row[] = []
  const results = spread(RESULTS, 428)
  const types = spread(TYPES, 311)
  const cities = spread(CITY_SHARES, 428)
  for (let week = 0; week < 5; week++) {
    let n = 0
    let enriched = 0
    for (let back = 6; back >= 0; back--) {
      const day = shiftDay(today, -(week * 7 + back))
      const count = PER_WEEKDAY[new Date(`${day}T00:00:00Z`).getUTCDay()]!
      for (let i = 0; i < count; i++, n++) {
        const result = results[n]!
        const type = result === 'Enriched' ? types[enriched++]! : TYPES[n % TYPES.length]![0]
        const minute = String(i % 60).padStart(2, '0')
        rows.push({
          id: rows.length + 1,
          company: `${NAMES[n % NAMES.length]} ${SUFFIX[type]}`,
          city: cities[n]!,
          business_type: result === 'Duplicate' ? null : type,
          result,
          found_at: `${day}T03:${minute}:00Z`,
          day,
          verified: result === 'Enriched' || result === 'No phone found',
        })
      }
    }
  }
  return rows
}

let rows: Row[] | null = null
let run: ResearchRun | null = null
const wait = () => new Promise<void>((resolve) => setTimeout(resolve, 250))

export const mockResearch = {
  async data(f: ResearchFilters): Promise<ResearchData> {
    const state = localStorage.getItem('cargoflow.mockState')
    if (state === 'loading') await new Promise<never>(() => {})
    await wait()
    if (state === 'error') throw new Error('Simulated error (cargoflow.mockState = error).')
    rows ??= build(istDay(new Date()))
    const found =
      state === 'empty'
        ? []
        : rows.filter((r) => r.day >= f.from && r.day <= f.to && (!f.city || r.city === f.city))
    const count = (test: (r: Row) => boolean) => found.filter(test).length
    const perDay: ResearchData['perDay'] = []
    for (let day = f.from; day <= f.to; day = shiftDay(day, 1)) {
      perDay.push({ date: day, count: count((r) => r.day === day) })
    }
    return {
      stats: {
        companies_found: found.length,
        leads_enriched: count((r) => r.result === 'Enriched'),
        verified_contacts: count((r) => r.verified),
        duplicates_removed: count((r) => r.result === 'Duplicate'),
      },
      perDay,
      byType: TYPES.map(([t]) => ({
        business_type: t,
        count: count((r) => r.result === 'Enriched' && r.business_type === t),
      })),
      recent: [...found].sort((a, b) => b.found_at.localeCompare(a.found_at)).slice(0, 20),
    }
  },
  async latestRun(): Promise<ResearchRun | null> {
    return run
  },
  async startRun(): Promise<ResearchRun> {
    await wait()
    const now = new Date().toISOString()
    run = { id: (run?.id ?? 0) + 1, status: 'completed', alert: null, started_at: now, finished_at: now }
    return run
  },
}
