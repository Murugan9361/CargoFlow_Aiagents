/** Data for the Research Agent page: the research-agent service through the gateway. Nothing here is made up. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { useSession } from '../auth/session'
import { gateway } from './client'
import { GATEWAY_URL } from './config'
import { parseEvents } from './sse'

export const CITIES = ['Chennai', 'Tuticorin', 'Mumbai', 'Nhava Sheva'] as const

/** `web` is real organisations found by real search. There is no other mode. */
export type Mode = 'web'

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

/** Which mode the Research Agent is running in. */
export function useServerMode() {
  return useQuery({
    queryKey: ['research', 'mode'],
    refetchInterval: 15_000,
    queryFn: (): Promise<ServerMode> => gateway.pending<ServerMode>(`${base}/mode`),
  })
}

/** The cities a real search can be run for. */
export function useSearchCities(enabled: boolean) {
  return useQuery({
    queryKey: ['research', 'cities'],
    enabled,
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
  return useQuery({
    queryKey: ['research', 'data', mode, filters],
    enabled,
    // While a run is going, show companies as they are saved.
    refetchInterval: live ? DATA_POLL_MS : false,
    // Keep the old numbers on screen while a filter loads.
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[2] === mode ? previous : undefined,
    queryFn: () => fetchData(filters, mode),
  })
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
  const { q, review, page, contact = 'any', verification = 'all', run, size = PAGE_SIZE } = options
  return useQuery({
    queryKey: ['research', 'results', mode, filters, q, review, page, contact, verification, run, size],
    enabled,
    refetchInterval: live ? DATA_POLL_MS : false,
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[2] === mode ? previous : undefined,
    queryFn: async (): Promise<ResultPage> => {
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
  return useQuery({
    queryKey: ['research', 'history', mode],
    refetchInterval: 15_000,
    queryFn: () => gateway.pending<ResearchRun[]>(`${base}/runs?mode=${mode}`),
  })
}

export function useLatestRun(mode: Mode) {
  return useQuery({
    queryKey: ['research', 'run', mode],
    refetchInterval: (query) => (query.state.data?.status === 'running' ? RUN_POLL_MS : 15_000),
    queryFn: async (): Promise<ResearchRun | null> =>
      (await gateway.pending<ResearchRun[]>(`${base}/runs?mode=${mode}`))[0] ?? null,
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
  const client = useQueryClient()
  return useMutation({
    // Without `what`, this is the logistics search.
    mutationFn: (
      search?: { city?: string | null; what?: string; area?: string; limit?: number } | ResearchRun['query'],
    ) => gateway.send<ResearchRun>('POST', `${base}/runs`, search),
    onSettled: () => client.invalidateQueries({ queryKey: ['research'] }),
  })
}

/** "Stop and use what's found": the run keeps what it saved and finishes with a note. */
export function useStopRun() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (runId: number) => gateway.send<{ stopping: boolean }>('POST', `${base}/runs/${runId}/stop`),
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
  return useQuery({
    queryKey: ['research', 'progress', runId],
    enabled: runId !== null,
    refetchInterval: live ? RUN_POLL_MS : false,
    queryFn: () => gateway.pending<RunProgress>(`${base}/runs/${runId}/progress`),
  })
}

/** False in the demo login: it has no backend, so a decision there would be pretend. */
export function useCanReview(): boolean {
  return useSession()?.mode === 'gateway'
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
  /** Every source and search engine this run asked, and whether it answered, failed or was skipped. */
  sources?: { name: string; state: string; reason?: string | null; results?: number }[]
}

export function useRunReport(runId: number, live: boolean) {
  return useQuery({
    queryKey: ['research', 'report', runId],
    refetchInterval: live ? RUN_POLL_MS : false,
    queryFn: (): Promise<RunReport> => gateway.pending<RunReport>(`${base}/runs/${runId}/report`),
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

export function useSavedHistory() {
  return useQuery({
    queryKey: ['research', 'saved'],
    refetchInterval: 15_000,
    queryFn: () => gateway.pending<SavedHistory>(`${base}/history`),
  })
}

export type StageState = 'pending' | 'running' | 'done' | 'failed'
export interface StageView {
  key: 'query' | 'discover' | 'verify' | 'review' | 'outreach'
  name: string
  state: StageState
  counts: Record<string, number>
}
export interface RowView {
  id: number
  name: string
  city: string | null
  verified: boolean
  review_status: string | null
}
/** The whole state of one run, as GET /runs/{id} returns it. Events move it forward. */
export interface RunSnapshot {
  run_id: number
  session_id: string | null
  status: ResearchRun['status']
  stage: ResearchRun['stage']
  alert: string | null
  query: { organisation_type: string | null; place: string | null; city: string | null; count: number }
  started_at: string | null
  stages: StageView[]
  counts: { organisations: number; with_contact: number; verified: number; duplicates_removed: number; approved: number; sent: number }
  rows: RowView[]
  finished: boolean
  /** The chat's answer about a finished run, written from the counts by the server. */
  summary: string | null
}

export type RunEventType =
  | 'run.started'
  | 'stage.started'
  | 'stage.progress'
  | 'row.added'
  | 'row.updated'
  | 'stage.done'
  | 'stage.failed'
  | 'run.finished'
const EVENT_TYPES: RunEventType[] = [
  'run.started', 'stage.started', 'stage.progress', 'row.added', 'row.updated', 'stage.done', 'stage.failed', 'run.finished',
]

/** One typed event applied to the snapshot. Applying the same event twice changes nothing more. */
export interface RunEventData {
  run_id: number
  stage?: string
  counts?: Record<string, number>
  row?: RowView
  reason?: string
  status?: ResearchRun['status']
  summary?: string | null
}

export function applyEvent(snap: RunSnapshot, type: string, data: RunEventData): RunSnapshot {
  if (data.run_id !== snap.run_id) return snap
  const stages = (change: (s: StageView) => StageView) =>
    snap.stages.map((s) => (s.key === data.stage ? change(s) : s))
  switch (type) {
    case 'stage.started':
      return { ...snap, stages: stages((s) => ({ ...s, state: 'running' })) }
    case 'stage.progress':
      return { ...snap, stages: stages((s) => ({ ...s, counts: data.counts ?? s.counts })) }
    case 'stage.done':
      return { ...snap, stages: stages((s) => ({ ...s, state: 'done', counts: data.counts ?? s.counts })) }
    case 'stage.failed':
      return { ...snap, alert: data.reason ?? null, stages: stages((s) => ({ ...s, state: 'failed' })) }
    case 'row.added': {
      const row = data.row
      return !row || snap.rows.some((r) => r.id === row.id) ? snap : { ...snap, rows: [...snap.rows, row] }
    }
    case 'row.updated': {
      const row = data.row
      return row ? { ...snap, rows: snap.rows.map((r) => (r.id === row.id ? row : r)) } : snap
    }
    case 'run.finished':
      return { ...snap, finished: true, status: data.status ?? snap.status, summary: data.summary ?? null, counts: snap.counts }
    default:
      return snap
  }
}

/** The run a chat session started, if any. A new session has none, so the left panel starts empty. */
export function useSessionRun(sessionId: string | null) {
  return useQuery({
    queryKey: ['research', 'run', 'session', sessionId],
    enabled: !!sessionId,
    refetchInterval: (query) => (query.state.data?.status === 'running' ? RUN_POLL_MS : 15_000),
    queryFn: async (): Promise<ResearchRun | null> =>
      (await gateway.pending<ResearchRun[]>(`${base}/runs?mode=web&session=${encodeURIComponent(sessionId!)}`))[0] ?? null,
  })
}

/** GET /runs/{id}: how a reload (or a page opened late) gets the same state the events would have built. */
export function useRunSnapshot(runId: number | null) {
  return useQuery({
    queryKey: ['research', 'snapshot', runId],
    enabled: runId !== null,
    queryFn: () => gateway.pending<RunSnapshot>(`${base}/runs/${runId}`),
  })
}

/**
 * Follows a run live with server-sent events (read with fetch so the sign-in header can be sent).
 * SSE, not WebSocket: the page only listens. Every event is applied to the cached snapshot, with no page refresh.
 */
export function useRunEvents(runId: number | null, running: boolean) {
  const client = useQueryClient()
  const session = useSession()
  const token = session?.mode === 'gateway' ? session.token : null
  useEffect(() => {
    if (!running || runId === null || !token) return
    const stop = new AbortController()
    void (async () => {
      try {
        const response = await fetch(`${GATEWAY_URL}${base}/runs/${runId}/events`, {
          headers: { Authorization: `Bearer ${token}` },
          signal: stop.signal,
        })
        if (!response.ok || !response.body) return
        const reader = response.body.getReader()
        const decoder = new TextDecoder()
        let buffer = ''
        for (;;) {
          const { done, value } = await reader.read()
          if (done) return
          buffer += decoder.decode(value, { stream: true })
          const parsed = parseEvents<RunEventData>(buffer)
          buffer = parsed.rest
          for (const item of parsed.events) {
            if (!EVENT_TYPES.includes(item.event as RunEventType)) continue
            client.setQueryData<RunSnapshot | undefined>(['research', 'snapshot', runId], (old) =>
              old ? applyEvent(old, item.event, item.data) : old,
            )
            if (item.event === 'run.finished') {
              void client.invalidateQueries({ queryKey: ['research', 'run'] })
              void client.invalidateQueries({ queryKey: ['research', 'snapshot', runId] })
            }
            if (item.event.startsWith('row.') || item.event === 'run.finished') {
              for (const part of ['results', 'data', 'progress', 'report']) {
                void client.invalidateQueries({ queryKey: ['research', part] })
              }
            }
          }
        }
      } catch {
        // The poll of the run is still running, so a dropped stream loses nothing.
      }
    })()
    return () => stop.abort()
  }, [client, runId, running, token])
}

export interface RestoredChat {
  key: string
  lines: { role: 'user' | 'agent'; text: string; at: string }[]
}

/**
 * The conversation behind an earlier search, for the chat box while that search is open. A search that was
 * not started from the chat has none, so its request is shown from what the search recorded.
 */
export function useRunChat(runId: number | undefined, query: ResearchRun['query']): RestoredChat | undefined {
  const saved = useQuery({
    queryKey: ['research', 'chat', runId],
    enabled: runId !== undefined,
    queryFn: () => gateway.pending<{ role: string; content: string; at: string }[]>(`${base}/runs/${runId}/chat`),
  })
  const open = useSavedHistory().data?.searches.find((s) => s.id === runId)
  if (runId === undefined || !saved.data) return undefined
  if (saved.data.length) {
    return {
      key: `run-${runId}`,
      lines: saved.data.map((l) => ({ role: l.role === 'user' ? 'user' : 'agent', text: l.content, at: l.at })),
    }
  }
  const q = open?.query ?? query
  if (!q || !open) return undefined
  const place = [q.area, q.city].filter(Boolean).join(', ')
  return {
    key: `run-${runId}`,
    lines: [{ role: 'user', text: `find ${q.limit ?? ''} ${q.what}${place ? ` in ${place}` : ''}`.replace(/\s+/g, ' '), at: open.started_at }],
  }
}
