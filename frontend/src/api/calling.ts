import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { gateway } from './client'
import { getSession } from '../auth/session'

export type CallStatus =
  | 'queued' | 'calling' | 'blocked' | 'no_answer' | 'callback' | 'connected' | 'escalated' | 'wrong_number' | 'routed'
export interface Turn {
  who: 'ai' | 'lead'
  text: string
}
export interface Call {
  id: number
  lead_id: string
  company: string
  contact: string
  phone: string
  language: string
  consent: boolean | null
  asked_for_call: boolean | null
  dnd: boolean | null
  permission_reason: string
  status: CallStatus
  source: string
  chat_summary: string
  outcome: string | null
  outcome_label: string
  call_summary: string
  duration_s: number
  attempts: number
  callback_at: string | null
  calendar: { mock: boolean; slot: string } | null
  routed_to: string | null
  created_at: string
  due_by: string | null
  called_at: string | null
  first_called_at: string | null
  retry_at: string | null
  role: string
  city: string
  industry: string
  staff: string
  pain: string
  consent_note: string
  transcript: Turn[]
  demo_at: string | null
  demo_owner: string
  demo_calendar: 'held' | 'pending' | null
  demo_reminder: 'sent' | 'due_soon' | 'not_yet' | null
}
export interface CallStats {
  queued: number
  blocked: number
  placed: number
  connected: number
  connect_rate: number | null
  avg_duration_s: number | null
  callbacks: number
  escalated: number
  per_day: { day: string; value: number }[]
  outcomes: { name: string; value: number }[]
  total: number
  requests_today: number
  requests_today_whatsapp: number
  called_in_5min: number
  on_time_pct: number | null
  demos: number
  demo_rate: number | null
  week_calls: number
  by_language: { name: string; value: number }[]
  recent: { company: string; language: string; outcome: string }[]
}
export type OutcomeName = 'connected' | 'no_answer' | 'busy' | 'wrong_number' | 'callback'
export interface OutcomeBody {
  outcome: OutcomeName
  summary?: string
  duration_s?: number
  callback_at?: string
  demo_at?: string
  owner?: string
  escalate?: 'price' | 'demo' | 'contract' | 'person' | 'upset' | 'unanswered'
  transcript?: Turn[]
}
export interface NewLead {
  lead_id: string
  company: string
  contact: string
  phone: string
  language?: string
  consent: boolean | null
  asked_for_call: boolean | null
  dnd: boolean | null
  summary: string
}
export interface Script {
  key: string
  name: string
  body: string
  version: number
  status: 'draft' | 'published'
  published_version: number | null
  can_roll_back: boolean
}
export interface InboxRow {
  id: number
  lead_id: string
  from: string
  reason: string
  received_at: string
  payload: { summary?: string }
  correlation_id: string
  status: string
}
export interface PassedRow {
  id: string
  lead_id: string
  to: string
  reason: string
  status: string
  trigger: string | null
  created_at: string
  correlation_id: string
}
export interface ScoreItem {
  lead_id: string | null
  content: { total: number; factors: Record<string, number> }
}

const live = () => getSession()?.mode === 'gateway'
const get = <T,>(path: string, empty: T) => (live() ? gateway.pending<T>(`/api/calling${path}`) : Promise.resolve(empty))
const EVERY = 10_000

export const useCalls = () => useQuery({ queryKey: ['calls'], queryFn: () => get<Call[]>('/calls', []), refetchInterval: EVERY })
export const useCallStats = () =>
  useQuery({ queryKey: ['call-stats'], queryFn: () => get<CallStats | null>('/calls/stats', null), refetchInterval: EVERY })
export const useInbox = () =>
  useQuery({ queryKey: ['calling-inbox'], queryFn: () => get<{ items: InboxRow[] }>('/inbox', { items: [] }), refetchInterval: EVERY })
export const useOutbox = () =>
  useQuery({ queryKey: ['calling-outbox'], queryFn: () => get<PassedRow[]>('/outbox', []), refetchInterval: EVERY })
export const useScripts = () =>
  useQuery({ queryKey: ['call-scripts'], queryFn: () => get<{ languages: string[]; scripts: Script[] }>('/scripts', { languages: [], scripts: [] }) })
export const useCallingSettings = () =>
  useQuery({ queryKey: ['calling-settings'], queryFn: () => get<{ auto_call: boolean; voice: string }>('/calling/settings', { auto_call: true, voice: 'mock' }) })
/** The Qualifier's scores, matched to a lead by id. Empty until the Qualifier has scored it. */
export const useScores = () =>
  useQuery({
    queryKey: ['qualifier-scores'],
    queryFn: () => (live() ? gateway.pending<ScoreItem[]>('/api/qualifier/agent/work-items?kind=score') : Promise.resolve([])),
    refetchInterval: 30_000,
  })

function useRefresh() {
  const qc = useQueryClient()
  return () => {
    for (const k of ['calls', 'call-stats', 'workspace', 'calling-inbox', 'calling-outbox', 'call-scripts', 'calling-settings'])
      void qc.invalidateQueries({ queryKey: [k] })
  }
}

const send = <T,>(method: 'POST' | 'PUT' | 'DELETE', path: string, body?: unknown) =>
  gateway.send<T>(method, `/api/calling${path}`, body ?? {})

export function useCallAction() {
  const done = useRefresh()
  return {
    queue: useMutation({ mutationFn: (b: NewLead) => send<Call>('POST', '/calls', b), onSuccess: done }),
    dial: useMutation({ mutationFn: (id: number) => send<Call>('POST', `/calls/${id}/dial`), onSuccess: done }),
    outcome: useMutation({
      mutationFn: (v: { id: number; body: OutcomeBody }) => send<Call>('POST', `/calls/${v.id}/outcome`, v.body),
      onSuccess: done,
    }),
    deleteRecording: useMutation({ mutationFn: (id: number) => send<Call>('DELETE', `/calls/${id}/recording`), onSuccess: done }),
    autoCall: useMutation({ mutationFn: (on: boolean) => send('PUT', '/calling/settings', { auto_call: on }), onSuccess: done }),
  }
}

export function useScriptAction() {
  const done = useRefresh()
  return {
    save: useMutation({ mutationFn: (v: { key: string; body: string }) => send<Script>('PUT', `/scripts/${v.key}`, { body: v.body }), onSuccess: done }),
    publish: useMutation({ mutationFn: (key: string) => send<Script>('POST', `/scripts/${key}/publish`), onSuccess: done }),
    rollback: useMutation({ mutationFn: (key: string) => send<Script>('POST', `/scripts/${key}/rollback`), onSuccess: done }),
    test: useMutation({ mutationFn: (key: string) => send<{ text: string; note: string }>('POST', `/scripts/${key}/test`) }),
  }
}
