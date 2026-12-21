/** Data for the Research Agent page: the research-agent service through the gateway, or mock data. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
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
  /** The free discovery sources that are switched on. */
  sources?: string[]
  /** True once the external research API has its address and key on the server. */
  api_configured?: boolean
}

export interface EvidenceField {
  status: 'verified' | 'unverified' | 'not_found'
  value: string | null
  source_url: string | null
  quote?: string | null
}

export interface Evidence {
  checked_at?: string
  /** Set when the organisation was found on OpenStreetMap. */
  attribution?: string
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
    website?: string | null
    email?: string | null
    phone?: string | null
    /** null until a person approves or rejects it. */
    review_status?: 'approved' | 'rejected' | null
    /** State of the pass to Outreach, or null if it was never sent. */
    handoff?: string | null
    /** Why it cannot be approved, or null if it can. */
    blocked_reason?: string | null
    address?: string | null
    latitude?: number | null
    longitude?: number | null
    /** 0 to 100, with the reason for every point. null for made-up data. */
    confidence?: number | null
    confidence_reasons?: string[]
    retrieved_at?: string | null
    sources?: string[]
    /** How far the evidence goes, and why. null for made-up data. */
    verification?: VerificationLevel | null
    verification_reasons?: string[]
  }[]
}

export type ResultRow = ResearchData['recent'][number]

export type VerificationLevel = 'verified' | 'partial' | 'unverified' | 'rejected'
export type VerificationFilter = 'all' | VerificationLevel

export type ReviewFilter = 'all' | 'open' | 'approved' | 'rejected'

export interface ResultPage {
  items: ResultRow[]
  total: number
  page: number
  page_size: number
  /** Approved and not yet with Outreach, across every page. */
  approved_unsent: number[]
  /** Real results at each level, across every page. */
  verification_counts?: Record<VerificationLevel, number>
}

export const PAGE_SIZE = 20

/* While a search runs. The gateway allows 120 requests a minute, and one refresh of the rows,
   totals and charts is four of them. */
const RUN_POLL_MS = 3_000
const DATA_POLL_MS = 10_000

export interface ResearchRun {
  id: number
  /** What was asked for. null for the logistics search. */
  query?: {
    what: string
    city?: string | null
    area?: string | null
    radius_km?: number | null
    limit?: number | null
  } | null
  status: 'running' | 'completed' | 'budget_stopped' | 'failed'
  /** The step a running or failed search is on. */
  stage?: 'discover' | 'websites' | 'verify' | 'dedupe' | 'prepare' | null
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
  const [stats, perDay, byType] = await Promise.all([
    get<ResearchData['stats']>('/stats'),
    get<ResearchData['perDay']>('/companies-per-day'),
    get<ResearchData['byType']>('/by-business-type'),
  ])
  // The rows are fetched a page at a time by useResultPage.
  return { stats, perDay, byType, recent: [] }
}

export function useResearch(filters: ResearchFilters, mode: Mode, enabled: boolean, live = false) {
  const mock = useMockMode()
  return useQuery({
    queryKey: ['research', 'data', mode, mock, filters],
    enabled,
    // While a run is going, show companies as they are saved.
    refetchInterval: live ? DATA_POLL_MS : false,
    // Keep the old numbers on screen while a filter loads, but never across mock and real.
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[2] === mode ? previous : undefined,
    queryFn: () => {
      if (!mock) return fetchData(filters, mode)
      return mode === 'mock' ? mockResearch.data(filters) : Promise.resolve(NO_DATA)
    },
  })
}

/** The demo session has no server, so it searches and pages its sample rows here. */
function demoPage(rows: ResultRow[], q: string, review: ReviewFilter, page: number): ResultPage {
  const text = q.trim().toLowerCase()
  const found = rows.filter(
    (r) =>
      (!text || `${r.company} ${r.city} ${r.business_type}`.toLowerCase().includes(text)) &&
      (review === 'all' || (review === 'open' ? !r.review_status : r.review_status === review)),
  )
  return {
    items: found.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE),
    total: found.length,
    page,
    page_size: PAGE_SIZE,
    approved_unsent: [],
  }
}

export type ContactFilter = 'any' | 'website' | 'phone'

export function useResultPage(
  filters: ResearchFilters,
  mode: Mode,
  options: {
    q: string
    review: ReviewFilter
    page: number
    contact?: ContactFilter
    verification?: VerificationFilter
    /** Only what this search saved. */
    run?: number
    size?: number
  },
  live: boolean,
  enabled = true,
) {
  const mock = useMockMode()
  const { q, review, page, contact = 'any', verification = 'all', run, size = PAGE_SIZE } = options
  return useQuery({
    queryKey: ['research', 'results', mode, mock, filters, q, review, page, contact, verification, run, size],
    enabled,
    refetchInterval: live ? DATA_POLL_MS : false,
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[2] === mode ? previous : undefined,
    queryFn: async (): Promise<ResultPage> => {
      if (mock) {
        const data = mode === 'mock' ? await mockResearch.data(filters) : NO_DATA
        return demoPage(data.recent, q, review, page)
      }
      const query = new URLSearchParams({
        from: filters.from,
        to: filters.to,
        mode,
        review,
        page: String(page),
        page_size: String(size),
        ...(contact !== 'any' && { contact }),
        ...(verification !== 'all' && { verification }),
        ...(run && { run: String(run) }),
        ...(filters.city && { city: filters.city }),
        ...(q.trim() && { q: q.trim() }),
      })
      return gateway.pending<ResultPage>(`${base}/results?${query}`)
    },
  })
}

/** The latest searches and what each was asked for. */
export function useRunHistory(mode: Mode) {
  const mock = useMockMode()
  return useQuery({
    queryKey: ['research', 'history', mode, mock],
    refetchInterval: 15_000,
    queryFn: () => (mock ? Promise.resolve([]) : gateway.pending<ResearchRun[]>(`${base}/runs?mode=${mode}`)),
  })
}

export function useLatestRun(mode: Mode) {
  const mock = useMockMode()
  return useQuery({
    queryKey: ['research', 'run', mode, mock],
    refetchInterval: (query) => (query.state.data?.status === 'running' ? RUN_POLL_MS : 15_000),
    queryFn: async (): Promise<ResearchRun | null> =>
      mock
        ? mode === 'mock'
          ? mockResearch.latestRun()
          : null
        : ((await gateway.pending<ResearchRun[]>(`${base}/runs?mode=${mode}`))[0] ?? null),
  })
}

/** When a search ends, everything read while it ran is out of date: polling has stopped by then. */
export function useRefreshWhenFinished(run: ResearchRun | null | undefined) {
  const client = useQueryClient()
  const running = useRef<number | null>(null)
  useEffect(() => {
    if (run?.status === 'running') running.current = run.id
    else if (run && running.current !== null) {
      running.current = null
      for (const part of ['results', 'data', 'progress', 'history', 'report', 'saved']) {
        void client.invalidateQueries({ queryKey: ['research', part] })
      }
    }
  }, [client, run?.id, run?.status])
}

export function useStartRun() {
  const mock = useMockMode()
  const client = useQueryClient()
  return useMutation({
    // Without `what`, this is the logistics search.
    mutationFn: (
      search?: { city?: string | null; what?: string; area?: string; limit?: number } | ResearchRun['query'],
    ) => (mock ? mockResearch.startRun() : gateway.send<ResearchRun>('POST', `${base}/runs`, search)),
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

export interface RunProgress {
  succeeded: number
  failed: number
  pending: number
  duplicates: number
}

export function useRunProgress(runId: number | null, live = true) {
  const mock = useMockMode()
  return useQuery({
    queryKey: ['research', 'progress', runId, mock],
    enabled: !mock && runId !== null,
    refetchInterval: live ? RUN_POLL_MS : false,
    queryFn: () => gateway.pending<RunProgress>(`${base}/runs/${runId}/progress`),
  })
}

/** False in the demo session: it has no backend, so a decision there would be pretend. */
export function useCanReview(): boolean {
  return !useMockMode()
}

export function useReview() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (v: { id: number; decision: 'approve' | 'reject' }) =>
      gateway.send<unknown>('POST', `${base}/results/${v.id}/${v.decision}`),
    onSettled: () => client.invalidateQueries({ queryKey: ['research'] }),
  })
}

export interface SendRow {
  id: number
  sent: boolean
  status: string | null
  detail: string | null
}

/** Puts approved results in the Outreach inbox. The server checks the approval again. */
export function useSendToOutreach() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (ids: number[]) =>
      gateway.send<SendRow[]>('POST', `${base}/outreach`, { company_ids: ids }, 20_000),
    onSettled: () => client.invalidateQueries({ queryKey: ['research'] }),
  })
}

export interface Decided {
  decision: 'approve' | 'reject'
  /** How many were sent to Outreach, or rejected. */
  done: number
  problems: string[]
}

/**
 * One decision for a whole search. Approval is recorded lead by lead, and only the leads the server
 * recorded as approved are then sent. It checks the approval again when sending.
 */
export function useDecideAll() {
  const client = useQueryClient()
  return useMutation({
    mutationKey: DECIDE_KEY,
    mutationFn: async ({ decision, rows }: { decision: Decided['decision']; rows: ResultRow[] }) => {
      const ids: number[] = []
      const problems: string[] = []
      for (const row of rows) {
        try {
          if (decision === 'reject' || row.review_status !== 'approved') {
            await gateway.send<unknown>('POST', `${base}/results/${row.id}/${decision}`)
          }
          ids.push(row.id)
        } catch (error) {
          problems.push(`${row.company}: ${error instanceof Error ? error.message : 'could not be saved'}`)
        }
      }
      if (decision === 'reject' || !ids.length) {
        return { decision, done: decision === 'reject' ? ids.length : 0, problems }
      }
      const results = await gateway.send<SendRow[]>('POST', `${base}/outreach`, { company_ids: ids }, 20_000)
      for (const r of results.filter((r) => !r.sent)) {
        problems.push(`${rows.find((x) => x.id === r.id)?.company ?? r.id}: ${r.detail ?? 'not sent'}`)
      }
      return { decision, done: results.filter((r) => r.sent).length, problems }
    },
    onSettled: () => client.invalidateQueries({ queryKey: ['research'] }),
  })
}

export const DECIDE_KEY = ['research', 'decide']

/** What became of one organisation a search found. */
export interface Found {
  name: string | null
  source: string
  source_url: string | null
  website: string | null
  website_status: 'pending' | 'processing' | 'opened' | 'failed' | 'none' | 'not_tried'
  outcome: 'checked' | 'not_confirmed' | 'saved' | 'duplicate' | 'merged' | 'over_limit' | null
  company_id?: number
  matched_name?: string
  matched_on?: string
}

export interface RunReport {
  /** False for searches from before this was kept. */
  recorded: boolean
  found: Found[]
  /** Skipped because an earlier search, or this one, already had them. */
  known: { name: string; url: string | null; why: string }[]
}

export function useRunReport(runId: number, live: boolean) {
  const mock = useMockMode()
  return useQuery({
    queryKey: ['research', 'report', runId, mock],
    refetchInterval: live ? RUN_POLL_MS : false,
    queryFn: (): Promise<RunReport> =>
      mock
        ? Promise.resolve({ recorded: false, found: [], known: [] })
        : gateway.pending<RunReport>(`${base}/runs/${runId}/report`),
  })
}

export interface SavedSearch extends ResearchRun {
  /** Organisations this search saved, not counting duplicates. */
  results: number
}

export interface SavedHistory {
  /** Every real search, newest first. */
  searches: SavedSearch[]
  totals: {
    searches: number
    organisations: number
    verified: number
    partial: number
    unverified: number
    rejected: number
    approved: number
    sent: number
  }
}

const NO_HISTORY: SavedHistory = {
  searches: [],
  totals: {
    searches: 0,
    organisations: 0,
    verified: 0,
    partial: 0,
    unverified: 0,
    rejected: 0,
    approved: 0,
    sent: 0,
  },
}

export function useSavedHistory() {
  const mock = useMockMode()
  return useQuery({
    queryKey: ['research', 'saved', mock],
    refetchInterval: 15_000,
    queryFn: () => (mock ? Promise.resolve(NO_HISTORY) : gateway.pending<SavedHistory>(`${base}/history`)),
  })
}
