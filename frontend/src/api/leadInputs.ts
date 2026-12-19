/** What the Ad and Outreach agents sent the WhatsApp Agent. */
import { useQuery } from '@tanstack/react-query'
import { gateway } from './client'

export interface LeadInput {
  id: number
  lead_id: string | null
  name: string | null
  phone: string
  email: string | null
  campaign_name: string | null
  campaign_id: string | null
  original_source: string
  sources: string[]
  context: string | null
  product_interest: string | null
  requirements: string | null
  budget: string | null
  timeline: string | null
  location: string | null
  language: string | null
  consent: boolean | null
  created_at: string
  updated_at: string
}

export interface LeadInputDetail extends LeadInput {
  details: Record<string, Record<string, unknown>>
  extra: Record<string, unknown>
  conversation_id: number | null
  history: {
    source: string
    campaign_name: string | null
    duplicate: boolean
    intro_queued: boolean
    received_at: string
    payload: Record<string, unknown>
  }[]
}

const SOURCES: Record<string, string> = { ad_agent: 'Ad Agent', outreach_agent: 'Outreach Agent' }
export const sourceName = (source: string) => SOURCES[source] ?? source
export const consentName = (consent: boolean | null) =>
  consent === null ? 'Unknown' : consent ? 'Yes' : 'No'

/** The service stores UTC and may leave the zone off. */
export function receivedAt(value: string): string {
  const utc = /(Z|[+-]\d\d:\d\d)$/.test(value) ? value : `${value}Z`
  return new Date(utc).toLocaleString('en-IN', {
    timeZone: 'Asia/Kolkata',
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export const useLeadInputs = () =>
  useQuery({
    queryKey: ['lead-inputs'],
    refetchInterval: 15_000,
    queryFn: () => gateway.pending<LeadInput[]>('/api/whatsapp/lead-inputs'),
  })

export const useLeadInput = (id: string) =>
  useQuery({
    queryKey: ['lead-inputs', id],
    queryFn: () => gateway.pending<LeadInputDetail>(`/api/whatsapp/lead-inputs/${encodeURIComponent(id)}`),
  })
