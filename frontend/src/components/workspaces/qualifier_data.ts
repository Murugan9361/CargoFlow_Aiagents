import { useAgentGet, useAgentPost } from './ui'

export interface ScoreRow {
  id: number; lead_id: string | null; total: number; route: string | null; track: string | null
  factors: Record<string, number>; unknown: string[]; notes: string; previous: number[]; source: string; trigger: string; created_at: string | null
}
export interface ScoreStats {
  total: number; average: number | null; waiting: number
  by_route: { name: string; value: number }[]; per_day: { name: string; value: number }[]
}
export interface Rules {
  profile: { id: string; name: string }
  scorecard: { key: string; label: string; weight: number; hint: string }[]
  thresholds: { hand_over: number; nurture: number }
  routes: { band: string; to: string; track: string | null; text: string }[]
}
export const useScoreRows = () => useAgentGet<ScoreRow[]>('qualifier', '/scores', [])
export const useScoreStats = () => useAgentGet<ScoreStats | null>('qualifier', '/scores/stats', null)
export const useRules = () => useAgentGet<Rules | null>('qualifier', '/qualifier/rules', null)
export const useScoreLead = () =>
  useAgentPost<{ lead_id: string; factors: Record<string, number>; notes: string }>('qualifier', () => '/scores')
export interface InboxRow { id: number; lead_id: string; from: string; reason: string; received_at: string; payload: { summary?: string }; status: string }
export const useQInbox = () => useAgentGet<{ items: InboxRow[] }>('qualifier', '/inbox', { items: [] })
export const useSendTo = () => useAgentPost<{ lead_id: string; to: 'handoff' | 'nurture' }>('qualifier', () => '/scores/route')
export const useOverride = () =>
  useAgentPost<{ lead_id: string; new_total: number; reason: string }>('qualifier', () => '/scores/override')
