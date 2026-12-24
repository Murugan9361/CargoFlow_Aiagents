/** Data for the Research Agent page: the research-agent service through the gateway. Nothing here is made up. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { getSession, useSession } from '../auth/session'
import { gateway } from './client'
import { GATEWAY_URL } from './config'
import { parseEvents } from './sse'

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
  /** Set when a second public page names the organisation. */
  attribution?: string
  fields?: Partial<Record<string, EvidenceField>>
}

export interface ResearchFilters {
  /** IST calendar dates, YYYY-MM-DD, both inclusive. */
  from: string
  to: string
  /** Empty string means every place. */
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
    /** When it was sent to Outreach. */
    handoff_at?: string | null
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

/* While a search runs. The gateway allows 120 requests a minute to everything on one machine, and the page's
   chat, its other tabs and every click share that. A running search is kept under 50 a minute: the run and its
   list are read every 5 seconds, the report every 8, and the live row events say when more is worth reading. */
const RUN_POLL_MS = 5_000
const REPORT_POLL_MS = 8_000
const DATA_POLL_MS = 10_000
/** Rows arrive one by one. The lists are read again at most this often, not once per row. */
export const EVENT_REFRESH_MS = 5_000

export interface ResearchRun {
  id: number
  /** What was asked for, as the run stored it. */
  query?: {
    what: string
    /** The place as typed: a city, a region or a country. */
    city?: string | null
    area?: string | null
    limit?: number | null
    country?: string | null
    world?: boolean | null
    ranking?: string | null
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
  const id = run?.id
  const status = run?.status
  useEffect(() => {
    if (id === undefined) return
    if (status === 'running') running.current = id
    else if (running.current !== null) {
      running.current = null
      for (const part of ['results', 'data', 'progress', 'history', 'report', 'saved']) {
        void client.invalidateQueries({ queryKey: ['research', part] })
      }
    }
  }, [client, id, status])
}

/** What POST /runs takes. `what` is required; the place is free text and nothing is chosen from a list. */
export interface StartRun {
  what: string
  /** The place as typed: a city, a region or a country. */
  city?: string
  area?: string
  country?: string
  world?: boolean
  limit?: number
  ranking?: string
  exclude?: string[]
  websites?: string[]
  require?: string[]
}

export function useStartRun() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (search: StartRun) => gateway.send<ResearchRun>('POST', `${base}/runs`, search),
    onSettled: () => client.invalidateQueries({ queryKey: ['research'] }),
  })
}

export interface CandidateView {
  id: number
  url: string | null
  domain: string | null
  name: string | null
  stage: string
  status: string
  reason: string | null
}

/** The websites behind one line of the funnel. */
export function useCandidates(runId: number, stage: string, reason: string | null) {
  return useQuery({
    queryKey: ['research', 'candidates', runId, stage, reason],
    enabled: reason !== null,
    queryFn: () =>
      gateway.pending<{ candidates: CandidateView[] }>(
        `${base}/runs/${runId}/candidates?stage=${encodeURIComponent(stage)}&reason=${encodeURIComponent(reason ?? '')}`,
      ),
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

/** GET and PUT /settings. A country here only stops leads being sent; it never limits where a search runs. */
export interface ResearchSettings {
  enabled: boolean
  /** Two-letter codes of the countries whose leads are never sent to Outreach. */
  blocked_countries?: string[]
  /** Blocked by the service's own configuration: shown, and not removable from the page. */
  blocked_by_config?: string[]
  guidance?: string
  /** Where a person approves: here ("research", the default) or in the Outreach Agent, where the rows arrive as submissions. */
  approval_where?: ApprovalWhere
  /** Why the model cannot be used right now, or null. Approval still works then: contacts are checked by code. */
  basic_mode?: BasicMode | null
}

export type ApprovalWhere = 'research' | 'outreach'

/** The model is unavailable (a bad key, no credits, a provider that is down): the page says so and offers Test connection. */
export interface BasicMode {
  state: 'unavailable'
  kind: string
  /** "The model key is invalid. Running in basic mode." */
  message: string
  still_works: string
  needs_model: string[]
}

const SETTINGS_KEY = ['research', 'switch']

/** The Research Agent's real on/off switch. Only queried with a real sign-in. */
export function useResearchSwitch() {
  const session = useSession()
  const client = useQueryClient()
  const live = session?.mode === 'gateway'
  const query = useQuery({
    queryKey: SETTINGS_KEY,
    enabled: live,
    queryFn: () => gateway.pending<ResearchSettings>(`${base}/settings`),
  })
  const mutation = useMutation({
    // Without `blocked_countries` the server leaves that list as it is.
    mutationFn: (enabled: boolean) => gateway.send<ResearchSettings>('PUT', `${base}/settings`, { enabled }),
    onSuccess: (data) => client.setQueryData(SETTINGS_KEY, data),
  })
  return {
    live,
    enabled: query.data?.enabled,
    set: mutation.mutate,
    busy: query.isPending || mutation.isPending,
  }
}

/** The settings of the Research page. Only read with a real sign-in. */
export function useResearchSettings() {
  const live = useSession()?.mode === 'gateway'
  return useQuery({
    queryKey: SETTINGS_KEY,
    enabled: live,
    queryFn: () => gateway.pending<ResearchSettings>(`${base}/settings`),
  })
}

/** Saves where approval happens. The on/off switch is sent back unchanged; the server audits the change. */
export function useSaveApprovalWhere() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (v: { enabled: boolean; where: ApprovalWhere }) =>
      gateway.send<ResearchSettings>('PUT', `${base}/settings`, {
        enabled: v.enabled,
        approval_where: v.where,
      }),
    onSuccess: (data) => {
      client.setQueryData(SETTINGS_KEY, data)
      void client.invalidateQueries({ queryKey: ['research', 'gate'] })
    },
  })
}

/** Saves the countries whose leads must not be sent. The on/off switch is sent back unchanged. */
export function useSaveBlockedCountries() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (v: { enabled: boolean; codes: string[] }) =>
      gateway.send<ResearchSettings>('PUT', `${base}/settings`, {
        enabled: v.enabled,
        blocked_countries: v.codes,
      }),
    onSuccess: (data) => {
      client.setQueryData(SETTINGS_KEY, data)
      // A row's "Blocked country" badge comes from the run, so the runs are read again.
      void client.invalidateQueries({ queryKey: ['research', 'snapshot'] })
      void client.invalidateQueries({ queryKey: ['research', 'gate'] })
    },
  })
}

export interface Country {
  /** Two capital letters. */
  code: string
  name: string
}

/** Every country, for the blocked-countries setting. Fetched from the server: the page holds no list. */
export function useCountries(enabled = true) {
  const live = useSession()?.mode === 'gateway'
  return useQuery({
    queryKey: ['research', 'countries'],
    enabled: live && enabled,
    staleTime: Infinity,
    queryFn: () => gateway.pending<Country[]>(`${base}/countries`),
  })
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

/** The gate with Outreach's side of it. Polled quickly only while leads are on their way. */
export function useGate(runId: number | null, enabled = true) {
  return useQuery({
    queryKey: ['research', 'gate', runId],
    enabled: enabled && runId !== null,
    refetchInterval: (query) => {
      const gate = query.state.data
      const moving =
        gate && (gate.state === 'sending' || gate.state === 'approved' || (gate.outreach?.queued ?? 0) > 0)
      return moving ? 4_000 : 20_000
    },
    queryFn: () => gateway.pending<GateView>(`${base}/runs/${runId}/gate`),
  })
}

export type GateAction = 'approve' | 'reject' | 'cancel' | 'not-now'
export interface GateResult {
  message: string
  sent?: number
  skipped?: { id: number; number: number; reason: string }[]
  gate: GateView
}

/**
 * One decision on a run, made by the server in one step: it approves, sends each approved lead once and says
 * exactly what happened. Sending the same request twice sends nothing twice.
 */
export function useGateAction() {
  const client = useQueryClient()
  return useMutation({
    mutationKey: DECIDE_KEY,
    mutationFn: ({
      run,
      action,
      ids,
      batch,
    }: {
      run: number
      action: GateAction
      ids?: number[]
      batch?: number
    }) =>
      gateway.send<GateResult>(
        'POST',
        `${base}/runs/${run}/${action}`,
        // With `batch`, only that batch is approved; the server allows it while later batches are still collected.
        action === 'approve' || action === 'reject'
          ? {
              ...(ids && { company_ids: ids }),
              ...(action === 'approve' && batch !== undefined && { batch }),
            }
          : undefined,
        60_000,
      ),
    onSettled: () => client.invalidateQueries({ queryKey: ['research'] }),
  })
}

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
    refetchInterval: live ? REPORT_POLL_MS : false,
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

export type StageState = 'pending' | 'running' | 'done' | 'failed' | 'skipped' | 'waiting'
export interface StageView {
  key: 'query' | 'discover' | 'verify' | 'review' | 'outreach'
  name: string
  state: StageState
  counts: Record<string, number>
  /** amber: input but nothing passed; grey: skipped; red: failed. The note says why, from the server's own numbers. */
  tone?: 'amber' | 'grey' | 'red' | null
  note?: string | null
}

export interface FunnelDrop {
  stage: 'discover' | 'verify' | 'review'
  reason: string
  n: number
}
/** One stage of the funnel with why websites were left out there. */
export interface FunnelStep {
  stage: FunnelDrop['stage']
  label: string
  n: number
  reasons: { reason: string; n: number }[]
}
export interface Funnel {
  discovered: number
  dropped_discover: number
  dropped_verify: number
  dropped_review: number
  confirmed: number
  saved: number
  undecided: number
  /** Verified rows a person may approve now. */
  ready?: number
  drops: FunnelDrop[]
  /** One line to read at a glance, written by the server from the numbers above. */
  summary?: string
  /** The same numbers, stage by stage and reason by reason. */
  breakdown?: FunnelStep[]
}

/** primary: the organisation's own site or a public body. secondary: a directory, a list or the press. */
export type SourceType = 'primary' | 'secondary'

/** One email or phone with the page it was read from and the words around it. */
export interface ContactProof {
  value: string
  source_url?: string | null
  snippet?: string | null
  kind?: string | null
  source_type?: SourceType | null
  fetched_at?: string | null
  /** How it was read, such as "text" or "list entry". */
  method?: string | null
}

/** Another value for the same field, read on another page. */
export interface FieldConflict {
  value: string
  source_url?: string | null
  source_type?: SourceType | null
  fetched_at?: string | null
  snippet?: string | null
  note?: string | null
}

/** One value of a row with where it came from. A value that was not found says so in `note`. */
export interface FieldProof {
  status: 'verified' | 'unverified' | 'not_found'
  value: string | null
  source_url?: string | null
  source_type?: SourceType | null
  fetched_at?: string | null
  /** The exact words on the page. */
  snippet?: string | null
  method?: string | null
  note?: string | null
  conflicts?: FieldConflict[]
  /** A second page that shows the same value. */
  also_listed_in?: string | null
}

export const EVIDENCE_FIELDS = ['name', 'website', 'kind', 'location', 'address', 'email', 'phone'] as const
export type EvidenceKey = (typeof EVIDENCE_FIELDS)[number]

/** Every value of a row with its proof. Empty for a row that did not come from the web. */
export type RowEvidence = Partial<Record<EvidenceKey, FieldProof>> & {
  /** Where the row's place in a published ranking was read. */
  ranking?: {
    value: number | string
    source_url?: string | null
    source_type?: string | null
    fetched_at?: string | null
    snippet?: string | null
  }
}

/** One batch of a large run. A complete batch can be approved while later ones are still collected. */
export interface Batch {
  number: number
  state: 'complete' | 'collecting' | 'waiting'
  rows: number
  size: number
  verified: number
  ready: number
  sent: number
  /** At least one verified row waits in it. A batch need not be complete to be approved. */
  can_approve?: boolean
  /** Why not, when it cannot: "0 verified rows in this batch". */
  why_not?: string | null
}

/** The published ranking a "top" or "best" request rests on, or the plain statement that there is none. */
export type Ranking =
  | {
      status: 'found'
      source_url: string
      /** Who published it, such as "government" or "accreditation body". */
      source_type: string
      title: string
      /** The date the ranking gives for itself, or "not stated". */
      published: string
      fetched_at: string
      word?: string | null
      entries?: { rank: number; name: string; snippet?: string | null; url?: string | null }[]
    }
  | {
      status: 'none'
      note: string
      criteria: string
      looked_at?: { url: string; reason: string }[]
      word?: string | null
    }

/** A list or directory page that was read only for names. */
export interface Listing {
  url: string
  title?: string | null
  fetched_at?: string | null
  read?: boolean
  names?: number
  source_type?: string | null
}

export type FlowState =
  | 'collecting'
  | 'awaiting_approval'
  | 'approved'
  | 'sending'
  | 'sent'
  | 'nothing_to_send'
  | 'failed'
  | 'cancelled'

/** Where a run is in "collect, wait for approval, send". Stored by the server, so a reload finds it unchanged. */
export interface GateView {
  state: FlowState
  label: string
  note: string | null
  ready: number
  ready_ids: number[]
  emails: number
  phones: number
  /** Of the rows ready to send: those with a public email, and those with a phone and no email. */
  with_email?: number
  phone_only?: number
  /** Where a person approves: here, or in the Outreach Agent. */
  approval_where?: ApprovalWhere
  sent: number
  queued_unpublished: number
  approved_by: string | null
  approved_at: string | null
  sent_at: string | null
  open: boolean
  /** The batches of a large run. Empty for a small one. */
  batches?: Batch[]
  /** Whether Outreach is listening, and how many published leads it has taken in. Only from GET /runs/{id}/gate. */
  outreach?: { online: boolean | null; published: number; arrived: number; queued: number }
}
export interface RowView {
  id: number
  name: string
  city: string | null
  verified: boolean
  website?: string | null
  /** Only a value confirmed on the organisation's own site. null otherwise. */
  email?: string | null
  phone?: string | null
  /** The code rule: the official website is confirmed and an email or phone was read from it. */
  approvable?: boolean
  blocker?: string | null
  /** A note that does not stop approval, such as "Its website does not show <place>." */
  caution?: string | null
  /** "code" (checked without the model) or "code and model". */
  checked_by?: string | null
  /** Why it cannot be approved, or null. */
  reason?: string | null
  note?: string | null
  review_status: string | null
  /** The row's number in the Review table, from 1: what "approve 1 and 3" in the chat means. */
  number?: number
  emails?: ContactProof[]
  phones?: ContactProof[]
  sent_at?: string | null
  batch?: number
  /** Its place in the published ranking, when the request asked for one and a source gives it. */
  rank?: number | null
  /** Named by a list or ranking page only: its own website did not confirm it. */
  listed_only?: boolean
  country?: string | null
  country_name?: string | null
  /** How the country is known: "its own website", "its web address" or "the country that was searched". */
  country_basis?: string | null
  compliance_note?: string | null
  /** Its country is blocked from sending. */
  blocked?: boolean
  checked_at?: string | null
  /** Older than the re-check limit: it is read again before it is sent. */
  stale?: boolean
  found_via?: {
    url: string
    fetched_at?: string | null
    source_type?: string | null
    snippet?: string | null
  } | null
  evidence?: RowEvidence
}

/** What a run was asked for. `title` is the run's own title and is what the panel shows. */
export interface RunQuery {
  title?: string
  organisation_type: string | null
  /** The area or neighbourhood. */
  place: string | null
  /** The place as typed: a city, a region or a country. */
  city: string | null
  country?: string | null
  country_name?: string | null
  region?: string | null
  world?: boolean
  ranking?: 'top' | 'best' | 'largest' | 'leading' | null
  radius_km?: number | null
  count: number
  /** No number was given, so the default was used. */
  count_defaulted?: boolean
  /** What was asked for, when it was more than one run holds. */
  asked?: number | null
  local_terms?: string[]
  language?: string | null
  /** Filters from the request ("with contact", "with email"), shown as a tag. They are not part of the title. */
  require?: string[]
}

/** The whole state of one run, as GET /runs/{id} returns it. Events move it forward. */
export interface RunSnapshot {
  run_id: number
  session_id: string | null
  status: ResearchRun['status']
  stage: ResearchRun['stage']
  alert: string | null
  query: RunQuery
  started_at: string | null
  stages: StageView[]
  counts: {
    organisations: number
    with_contact: number
    verified: number
    /** Verified and not yet sent. Never more than `verified`. */
    ready?: number
    duplicates_removed: number
    approved: number
    sent: number
    checked?: number
    not_checked?: number
  }
  rows: RowView[]
  funnel?: Funnel
  gate?: GateView
  /** One line about a run in progress. null once it is not running. */
  progress?: { stage: string; text: string } | null
  batches?: Batch[]
  ranking?: Ranking | null
  listings?: Listing[]
  limits?: { max_per_run: number; batch_size: number; recheck_days: number }
  guidance?: string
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
  | 'gate.updated'
const EVENT_TYPES: RunEventType[] = [
  'run.started',
  'stage.started',
  'stage.progress',
  'row.added',
  'row.updated',
  'stage.done',
  'stage.failed',
  'run.finished',
  'gate.updated',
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
  gate?: GateView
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
    case 'gate.updated':
      // The batches travel with the gate, so the strip moves with it.
      return data.gate ? { ...snap, gate: data.gate, batches: data.gate.batches ?? snap.batches } : snap
    case 'run.finished':
      return {
        ...snap,
        finished: true,
        status: data.status ?? snap.status,
        summary: data.summary ?? null,
        counts: snap.counts,
      }
    default:
      return snap
  }
}

/** The runs a chat session started, newest first. A new session has none, so the left panel starts empty. */
export function useSessionRuns(sessionId: string | null) {
  return useQuery({
    queryKey: ['research', 'run', 'session', sessionId],
    enabled: !!sessionId,
    refetchInterval: (query) =>
      query.state.data?.some((r) => r.status === 'running') ? RUN_POLL_MS : 15_000,
    queryFn: async (): Promise<ResearchRun[]> => {
      const runs = await gateway.pending<ResearchRun[]>(
        `${base}/runs?mode=web&session=${encodeURIComponent(sessionId!)}`,
      )
      return Array.isArray(runs) ? runs : []
    },
  })
}

/**
 * GET /runs/{id}: how a reload (or a page opened late) gets the same state the events would have built.
 * While the run is going it is read again every few seconds: the progress line, the funnel and the ranking are
 * not carried by the events.
 */
export function useRunSnapshot(runId: number | null) {
  return useQuery({
    queryKey: ['research', 'snapshot', runId],
    enabled: runId !== null,
    refetchInterval: (query) => (query.state.data?.finished === false ? RUN_POLL_MS : false),
    queryFn: () => gateway.pending<RunSnapshot>(`${base}/runs/${runId}`),
  })
}

/** A run as the lists describe it, built from its own snapshot: for a run the chat opened from another session. */
export function runOf(snap: RunSnapshot): ResearchRun {
  const q = snap.query
  return {
    id: snap.run_id,
    status: snap.status,
    stage: snap.stage,
    alert: snap.alert,
    query: q?.organisation_type
      ? {
          what: q.organisation_type,
          city: q.city,
          area: q.place,
          limit: q.count,
          country: q.country,
          world: q.world,
          ranking: q.ranking,
        }
      : null,
    started_at: snap.started_at ?? '',
    finished_at: null,
  }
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
    // One refresh for a burst of row events: the first event starts a short wait, the rest join it.
    let wait: ReturnType<typeof setTimeout> | undefined
    const refreshLists = () => {
      wait = undefined
      for (const part of ['results', 'data', 'progress', 'report']) {
        void client.invalidateQueries({ queryKey: ['research', part] })
      }
    }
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
            if (item.event === 'run.finished') {
              clearTimeout(wait)
              refreshLists()
            } else if (item.event.startsWith('row.')) {
              wait ??= setTimeout(refreshLists, EVENT_REFRESH_MS)
            }
          }
        }
      } catch {
        // The poll of the run is still running, so a dropped stream loses nothing.
      }
    })()
    return () => {
      clearTimeout(wait)
      stop.abort()
    }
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
    queryFn: () =>
      gateway.pending<{ role: string; content: string; at: string }[]>(`${base}/runs/${runId}/chat`),
  })
  const open = useSavedHistory().data?.searches?.find((s) => s.id === runId)
  if (runId === undefined || !saved.data) return undefined
  if (saved.data.length) {
    return {
      key: `run-${runId}`,
      lines: saved.data.map((l) => ({
        role: l.role === 'user' ? 'user' : 'agent',
        text: l.content,
        at: l.at,
      })),
    }
  }
  const q = open?.query ?? query
  if (!q || !open) return undefined
  const place = [q.area, q.city].filter(Boolean).join(', ')
  return {
    key: `run-${runId}`,
    lines: [
      {
        role: 'user',
        text: `find ${q.limit ?? ''} ${q.what}${place ? ` in ${place}` : ''}`.replace(/\s+/g, ' '),
        at: open.started_at,
      },
    ],
  }
}

/** A button under a reply. A click sends `send`. */
export interface Suggestion {
  label: string
  send: string
}

/** A request that has no run yet: a question is open, or it could not start. */
export interface ChatRequest {
  title: string
  what?: string | null
  place?: string | null
  area?: string | null
  country?: string | null
  country_name?: string | null
  world?: boolean
  count?: number | null
  ranking?: string | null
  status: 'needs_place' | 'needs_kind' | 'not_started'
  reason?: string | null
}

/** A research answer: each point with the exact words it rests on and the page they were read on. */
export interface ChatAnswer {
  question?: string
  status?: string
  points: {
    text: string
    quote?: string | null
    /** The number of its source in `sources`. */
    source: number
    source_url?: string | null
    source_type?: string | null
    fetched_at?: string | null
  }[]
  sources: {
    n: number
    url: string
    title?: string | null
    fetched_at?: string | null
    source_type?: string | null
  }[]
}

/** What an assistant message carries besides its words (`result.payload`). */
export interface ChatPayload {
  /** The run the reply is about. null when it is about no run. */
  run_id?: number | null
  stage?: string | null
  suggestions?: (Suggestion | string)[]
  request?: ChatRequest | null
  answer?: ChatAnswer | null
  /** Set when the request was refused by policy. */
  refused?: string | null
  ask?: { kind: string } | null
  /** The contacts of the Verified rows as stored, with the page each was read from (written by code, with or without a model). */
  contacts?: ContactsTable | null
}

/**
 * Downloads the CSV of a run's Verified contacts with the page, the words and the time each was read. The signed-in
 * admin only: the server refuses a call that did not come through the gateway, and writes each download to its audit log.
 */
export async function downloadContactsCsv(csvPath: string): Promise<void> {
  const session = getSession()
  if (session?.mode !== 'gateway') throw new Error('Sign in with a gateway account to download contacts.')
  const response = await fetch(`${GATEWAY_URL}${base}${csvPath}`, {
    headers: { Authorization: `Bearer ${session.token}` },
  })
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as { detail?: unknown } | null
    throw new Error(
      typeof body?.detail === 'string' ? body.detail : `The download failed (${response.status}).`,
    )
  }
  const url = URL.createObjectURL(await response.blob())
  const link = document.createElement('a')
  link.href = url
  link.download = csvPath.split('/').filter(Boolean).slice(-2).join('-')
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

export interface ContactRow {
  number: number
  name: string
  status: string
  email: string | null
  email_source: string | null
  phone: string | null
  phone_source: string | null
  website: string | null
}

export interface ContactsTable {
  run_id: number
  rows: ContactRow[]
  ready: number
  /** The path of the CSV with the evidence, for the signed-in admin. */
  csv: string
  csv_label: string
}

/** What the left panel shows: one run, or a request that has no run yet. */
export type PanelTarget = { kind: 'run'; runId: number } | { kind: 'request'; request: ChatRequest }

/**
 * What a reply says about the left panel. A run number means that run. No run but a request means the request
 * card, and never an older run. Anything else (an answer, help text) is null: the panel stays as it is.
 */
export function panelTarget(payload: ChatPayload | null | undefined): PanelTarget | null {
  if (!payload || typeof payload !== 'object') return null
  if (typeof payload.run_id === 'number') return { kind: 'run', runId: payload.run_id }
  if (payload.request && typeof payload.request === 'object')
    return { kind: 'request', request: payload.request }
  return null
}
