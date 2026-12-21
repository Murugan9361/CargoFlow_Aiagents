import { useQuery } from '@tanstack/react-query'
import { gateway } from './client'
import { getSession } from '../auth/session'

/** One card in the flow diagram. `waiting`, `done`, `total` and `pending` are null when there is no data source. */
export interface FlowInput {
  name: string
  note: string
  agents?: string[]
  external?: boolean
  escalation?: boolean
  waiting: number | null
  done: number | null
}
export interface FlowOutput {
  name: string
  note: string
  agent?: string
  escalation?: boolean
  track?: string
  work_kind?: string
  total: number | null
  pending: number | null
}
export interface Workspace {
  agent: string
  name: string
  number: number | null
  title: string | null
  subtitle: string | null
  steps: string[] | null
  rule: { title: string; text: string; alert?: string } | null
  tools: string[] | null
  outcome: string | null
  inputs: FlowInput[]
  outputs: FlowOutput[]
  profile: {
    id: string
    name: string
    languages: string[]
    scorecard: { key: string; label: string; weight: number }[]
  }
  configured: boolean
  work: { draft: number; total: number }
}

/** The agent's flow page, with live counts from its own database. Null with the demo login: nothing is stored there. */
export async function loadWorkspace(agent: string): Promise<Workspace | null> {
  if (getSession()?.mode !== 'gateway') return null
  return gateway.pending<Workspace>(`/api/${agent}/agent/workspace`)
}

export const useWorkspace = (agent: string) =>
  useQuery({ queryKey: ['workspace', agent], queryFn: () => loadWorkspace(agent), refetchInterval: 15000 })
