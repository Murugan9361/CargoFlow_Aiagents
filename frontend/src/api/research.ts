/** Data for the Research Agent page: the research-agent service through the gateway, or mock data. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useSession } from '../auth/session'
import { mockResearch } from '../mocks/research'
import { gateway } from './client'
import { USE_MOCKS } from './config'

export const CITIES = ['Chennai', 'Tuticorin', 'Mumbai', 'Nhava Sheva'] as const

/** `mock` is generated development data. `web` is real companies found by web search. */
export type Mode = 'mock' | 'web'

export interface ServerMode {
  mode: Mode
  /** Settings the server still needs before it can run a real search. */
  missing: string[]
}

export interface EvidenceField {
  status: 'verified' | 'unverified' | 'not_found'
  value: string | null
  source_url: string | null
  quote?: string | null
}

export interface Evidence {
  checked_at?: string
  fields?: Partial<Record<string, EvidenceField>>
}

export interface ResearchFilters {
  /** IST calendar dates, YYYY-MM-DD, both inclusive. */
  from: string
  to: string
  /** Empty string means all cities. */
  city: string
}

export interface ResearchData {
  stats: {
    companies_found: number
    leads_enriched: number
    verified_contacts: number
    duplicates_removed: number
  }
  perDay: { date: string; count: number }[]
  byType: { business_type: string; count: number }[]
  recent: {
    id: number
    company: string
    city: string | null
    business_type: string | null
    result: string
    found_at: string
    evidence?: Evidence | null
  }[]
}

export interface ResearchRun {
  id: number
  status: 'running' | 'completed' | 'budget_stopped' | 'failed'
  alert: string | null
  started_at: string
  finished_at: string | null
}

const base = '/api/research'

/** A real sign-in talks to the backend. A mock session (USE_MOCKS only) stays on mock data. */
function useMockMode(): boolean {
  const session = useSession()
  return USE_MOCKS && session?.mode !== 'gateway'
}

/** The demo session has no backend, so it has no real companies. Sample data must never stand in for them. */
const NO_DATA: ResearchData = {
  stats: { companies_found: 0, leads_enriched: 0, verified_contacts: 0, duplicates_removed: 0 },
  perDay: [],
  byType: [],
  recent: [],
}

/** Which mode the Research Agent is running in. */
export function useServerMode() {
  const mock = useMockMode()
  return useQuery({
    queryKey: ['research', 'mode', mock],
    refetchInterval: 15_000,
    queryFn: (): Promise<ServerMode> =>
      mock ? Promise.resolve({ mode: 'mock', missing: [] }) : gateway.pending<ServerMode>(`${base}/mode`),
  })
}

/** The cities a real search can be run for. */
export function useSearchCities(enabled: boolean) {
  const mock = useMockMode()
  return useQuery({
    queryKey: ['research', 'cities', mock],
    enabled: enabled && !mock,
    staleTime: Infinity,
    queryFn: () => gateway.pending<string[]>(`${base}/cities`),
  })
}

async function fetchData(f: ResearchFilters, mode: Mode): Promise<ResearchData> {
  const query = new URLSearchParams({ from: f.from, to: f.to, mode, ...(f.city && { city: f.city }) })
  const get = <T>(path: string) => gateway.pending<T>(`${base}${path}?${query}`)
  const [stats, perDay, byType, recent] = await Promise.all([
    get<ResearchData['stats']>('/stats'),
    get<ResearchData['perDay']>('/companies-per-day'),
    get<ResearchData['byType']>('/by-business-type'),
    get<ResearchData['recent']>('/recent'),
  ])
  return { stats, perDay, byType, recent }
}

export function useResearch(filters: ResearchFilters, mode: Mode, enabled: boolean) {
  const mock = useMockMode()
  return useQuery({
    queryKey: ['research', 'data', mode, mock, filters],
    enabled,
    // Keep the old numbers on screen while a filter loads, but never across mock and real.
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[2] === mode ? previous : undefined,
    queryFn: () => {
      if (!mock) return fetchData(filters, mode)
      return mode === 'mock' ? mockResearch.data(filters) : Promise.resolve(NO_DATA)
    },
  })
}

export function useLatestRun(mode: Mode) {
  const mock = useMockMode()
  return useQuery({
    queryKey: ['research', 'run', mode, mock],
    refetchInterval: (query) => (query.state.data?.status === 'running' ? 3000 : 15_000),
    queryFn: async (): Promise<ResearchRun | null> =>
      mock
        ? mode === 'mock'
          ? mockResearch.latestRun()
          : null
        : ((await gateway.pending<ResearchRun[]>(`${base}/runs?mode=${mode}`))[0] ?? null),
  })
}

export function useStartRun() {
  const mock = useMockMode()
  const client = useQueryClient()
  return useMutation({
    mutationFn: (city?: string) =>
      mock
        ? mockResearch.startRun()
        : gateway.send<ResearchRun>('POST', `${base}/runs`, city ? { city } : undefined),
    onSettled: () => client.invalidateQueries({ queryKey: ['research'] }),
  })
}

/** The Research Agent's real on/off switch. Only queried with a real sign-in. */
export function useResearchSwitch() {
  const session = useSession()
  const client = useQueryClient()
  const live = session?.mode === 'gateway'
  const key = ['research', 'switch']
  const query = useQuery({
    queryKey: key,
    enabled: live,
    queryFn: () => gateway.pending<{ enabled: boolean }>(`${base}/settings`),
  })
  const mutation = useMutation({
    mutationFn: (enabled: boolean) =>
      gateway.send<{ enabled: boolean }>('PUT', `${base}/settings`, { enabled }),
    onSuccess: (data) => client.setQueryData(key, data),
  })
  return {
    live,
    enabled: query.data?.enabled,
    set: mutation.mutate,
    busy: query.isPending || mutation.isPending,
  }
}
