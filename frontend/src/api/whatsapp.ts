/** The WhatsApp Agent page: live numbers from the whatsapp-agent service through the gateway. */
import { gateway } from './client'
import type { AgentDashboard } from './types'

export interface WhatsAppStats {
  messages_sent_7d: number
  active_chats: number
  response_rate: number | null
  opt_outs: number
  calls_requested: number
  handoffs: number
  by_language: Record<string, number>
  sent_per_day: { date: string; count: number }[]
}

export interface WhatsAppConversation {
  id: number
  phone: string
  name: string | null
  language: string
  state: string
  updated_at: string
}

export interface LeadFilter {
  status: string
  language: string
  /** Part of a name or phone number. */
  search?: string
  /** Set when the chat asked, so the page can scroll to the result. */
  asked?: number
}

export const ALL_LEADS: LeadFilter = { status: 'all', language: 'any', search: '' }

export function matchesSearch(name: string | null, phone: string, search = ''): boolean {
  const text = search.trim().toLowerCase()
  const digits = text.replace(/\D/g, '')
  return !text || (name ?? '').toLowerCase().includes(text) || (digits.length >= 4 && phone.includes(digits))
}
export const LEAD_FILTER_KEY = ['whatsapp-lead-filter']
const WAITING_STATES = ['trucks', 'tracking', 'timing', 'call']

export function filterLeads(leads: WhatsAppConversation[], filter: LeadFilter): WhatsAppConversation[] {
  return leads.filter(
    (lead) =>
      (filter.status === 'all' ||
        (filter.status === 'waiting' ? WAITING_STATES.includes(lead.state) : lead.state === filter.status)) &&
      (filter.language === 'any' || lead.language === filter.language) &&
      matchesSearch(lead.name, lead.phone, filter.search),
  )
}

const base = '/api/whatsapp'
const RECENT = 10

const LANGUAGES: Record<string, string> = { en: 'English', ta: 'Tamil', hi: 'Hindi' }
const STATUSES: Record<string, string> = {
  new: 'New',
  trucks: 'Waiting for lead',
  tracking: 'Waiting for lead',
  timing: 'Waiting for lead',
  call: 'Waiting for lead',
  call_requested: 'Call requested',
  handed_off: 'With a person',
  declined: 'Declined',
  opted_out: 'Opted out',
}

/** The service stores UTC and may leave the zone off. */
function when(value: string): string {
  const utc = /(Z|[+-]\d\d:\d\d)$/.test(value) ? value : `${value}Z`
  return new Date(utc).toLocaleString('en-IN', {
    timeZone: 'Asia/Kolkata',
    day: 'numeric',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function weekday(date: string): string {
  return new Date(`${date}T00:00:00Z`).toLocaleDateString('en-IN', {
    timeZone: 'UTC',
    weekday: 'short',
  })
}

export function toDashboard(stats: WhatsAppStats, conversations: WhatsAppConversation[]): AgentDashboard {
  return {
    live: true,
    subtitle: 'Handles WhatsApp conversations with opted-in leads.',
    kpis: [
      { label: 'Messages sent', value: stats.messages_sent_7d, note: 'Last 7 days' },
      { label: 'Active chats', value: stats.active_chats, note: 'Waiting for the lead' },
      {
        label: 'Response rate',
        value: stats.response_rate === null ? '—' : `${stats.response_rate}%`,
        note: 'Leads who replied',
      },
      { label: 'Opt-outs', value: stats.opt_outs, note: 'All time' },
    ],
    trend: {
      title: 'Messages sent per day',
      points: stats.sent_per_day.map((d) => ({ day: weekday(d.date), value: d.count })),
    },
    breakdown: {
      title: 'Conversations by language',
      items: Object.entries(stats.by_language)
        .map(([code, value]) => ({ name: LANGUAGES[code] ?? code, value }))
        .sort((a, b) => b.value - a.value),
    },
    table: {
      title: 'Recent conversations',
      columns: ['Contact', 'Phone', 'Language', 'Last activity', 'Status'],
      rows: conversations.map((c) => [
        c.name ?? 'Unknown',
        c.phone,
        LANGUAGES[c.language] ?? c.language,
        when(c.updated_at),
        STATUSES[c.state] ?? c.state,
      ]),
    },
  }
}

export const fetchWhatsAppStats = () => gateway.pending<WhatsAppStats>(`${base}/stats`)

export async function fetchWhatsAppDashboard(): Promise<AgentDashboard> {
  const [stats, conversations] = await Promise.all([
    gateway.pending<WhatsAppStats>(`${base}/stats`),
    gateway.pending<WhatsAppConversation[]>(`${base}/conversations?limit=${RECENT}`),
  ])
  return toDashboard(stats, conversations)
}
