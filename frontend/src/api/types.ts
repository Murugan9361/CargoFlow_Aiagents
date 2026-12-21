/** Lead types are hand-written until the gateway exposes lead endpoints. */

export const STAGES = [
  { id: 'research', label: 'Research' },
  { id: 'outreach', label: 'Outreach' },
  { id: 'whatsapp', label: 'WhatsApp' },
  { id: 'call', label: 'Call' },
  { id: 'qualified', label: 'Qualified (70+)' },
  { id: 'nurture', label: 'Nurture (40-69)' },
  { id: 'long_nurture', label: 'Long nurture (below 40)' },
  { id: 'demo_booked', label: 'Demo booked' },
  { id: 'closing', label: 'Closing' },
] as const

export type StageId = (typeof STAGES)[number]['id']

export const FACTORS = [
  { id: 'business_type', label: 'Business type', max: 20 },
  { id: 'contact_role', label: 'Contact role', max: 20 },
  { id: 'size', label: 'Size', max: 15 },
  { id: 'pain', label: 'Pain', max: 15 },
  { id: 'timeline', label: 'Timeline', max: 15 },
  { id: 'budget_fit', label: 'Budget fit', max: 15 },
] as const

export type FactorId = (typeof FACTORS)[number]['id']
export type ScoreBreakdownData = Record<FactorId, number>

export type Channel = 'whatsapp' | 'email' | 'call'

export interface Message {
  from: 'agent' | 'lead'
  text: string
  at: string
}

export interface TimelineEntry {
  at: string
  agent: string
  text: string
}

export interface Consent {
  status: 'opted_in' | 'not_recorded'
  channel: string | null
  how: string | null
  at: string | null
}

export interface Lead {
  id: string
  company: string
  type: string
  city: string
  language: string
  contact: { name: string; role: string; phone: string; email: string }
  stage: StageId
  /** The stage the pipeline put the lead in, before any manual move. */
  pipelineStage: StageId
  movedManually: boolean
  score: ScoreBreakdownData | null
  owner: string | null
  pains: string[]
  lastTouchAt: string
  timeline: TimelineEntry[]
  conversations: Record<Channel, Message[]>
  consent: Consent
}

export interface AgentDashboard {
  /** True when the numbers come from the agent itself. Otherwise the page says they are samples. */
  live?: boolean
  subtitle: string
  kpis: { label: string; value: string | number; note: string }[]
  trend: { title: string; points: { day: string; value: number }[] }
  breakdown: { title: string; items: { name: string; value: number }[] }
  table: { title: string; columns: string[]; rows: string[][] }
}

export interface Dashboard {
  funnel: { stage: string; leads: number }[]
  costPerLead: { channel: string; leads: number; costInr: number }[]
  demosByWeek: { week: string; demos: number }[]
  byCity: { city: string; leads: number }[]
  totals: { leads: number; qualified: number; demos: number; costPerLeadInr: number }
}
