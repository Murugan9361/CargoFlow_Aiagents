import raw from '@shared-flow/agent_flow.json'

export type Mode = 'auto' | 'needs_approval'

export interface FlowNode {
  id: string
  n: number | null
  name: string
  tools: string
  kind: 'agent' | 'human' | 'reader'
  x: number
  y: number
  w: number
  h: number
}

export interface FlowEdge {
  from: string
  to: string
  label: string
  mode: Mode
  points: [number, number][]
  at?: [number, number]
  note?: string
  kind?: 'normal' | 'escalation'
  triggers?: string[]
  when?: { score_gte?: number; score_lte?: number }
  sla_minutes?: number
}

export interface FlowConfig {
  version: number
  title: string
  canvas: { width: number; height: number }
  nodes: FlowNode[]
  edges: FlowEdge[]
}

/** The one flow definition, shared with the backend (shared/flow/agent_flow.json). */
export const FLOW = raw as unknown as FlowConfig

export const nodeById = (id: string) => FLOW.nodes.find((n) => n.id === id)

/** Where a lead may go next from this agent. Nothing outside this list is allowed. */
export const outgoing = (id: string) => FLOW.edges.filter((e) => e.from === id)

export const incoming = (id: string) => FLOW.edges.filter((e) => e.to === id)

/** An escalation connection is allowed only with one of its hand-over triggers. */
export const isAllowedRoute = (from: string, to: string, trigger?: string) =>
  FLOW.edges.some(
    (e) =>
      e.from === from &&
      e.to === to &&
      (e.kind === 'escalation' ? !!trigger && !!e.triggers?.includes(trigger) : !trigger),
  )

/** The connection a Qualifier score takes: 70+ to Handoff, below 70 to Nurture (below 40 is the long track). */
export function qualifierRoute(score: number): FlowEdge | undefined {
  return outgoing('qualifier').find(
    (e) => score >= (e.when?.score_gte ?? -Infinity) && score <= (e.when?.score_lte ?? Infinity),
  )
}
