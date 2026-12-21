/**
 * The page's only data source: the outreach-agent service through the gateway (/api/outreach/...), mapped
 * into the OutreachData shape. If any part fails, the whole load fails: the page never shows partial data.
 */
import { gateway } from '../../api/client'
import { formatIST } from '../../lib/time'
import type {
  Automation,
  BounceRow,
  CustomerStatus,
  Draft,
  EventType,
  HandoffBrief,
  Intake,
  Lead,
  NoReplyRow,
  OutreachData,
  OutreachEvent,
  Personalization,
  QueueRow,
  ResearchRow,
  Sector,
  Stage,
  ViewedRow,
  WhatsAppRow,
} from './model'

/** The service sends UTC times without an offset; this marks them as UTC. */
export function utc(iso: string): string {
  return /(Z|[+-]\d\d:\d\d)$/.test(iso) ? iso : `${iso}Z`
}

const base = '/api/outreach'
const get = <T>(path: string) => gateway.pending<T>(base + path)
const post = <T>(path: string, body: Record<string, unknown> = {}, timeoutMs = 60_000) =>
  gateway.send<T>('POST', base + path, { confirm: true, ...body }, timeoutMs)
const put = <T>(path: string, body: Record<string, unknown>) =>
  gateway.send<T>('PUT', base + path, { confirm: true, ...body })

export const when = (iso: string | null | undefined) => (iso ? formatIST(utc(iso)) : '-')

/* ---------- what the service returns ---------- */

interface LeadOut {
  id: number
  name: string | null
  designation: string | null
  organisation: string
  sector: Sector
  city: string | null
  email: string | null
  phone: string | null
  whatsapp_ok: boolean
  intake: Intake
  intake_note: string
  outcome: Lead['outcome']
  route: Lead['route']
  stage: Stage
  customer: CustomerStatus | null
  upset: boolean
  suppressed: boolean
  research: {
    source: string
    verified_email: boolean
    date_found: string | null
  }
}
interface DraftOut {
  id: number
  lead_id: number
  subject: string
  body: string
  words: number
  personalization: Personalization
  status: Draft['status']
  review_note: string | null
  problems: string[]
  facts_used: string[]
  email_status: string
  approved_by: string | null
  approved_at: string | null
}
interface QueueOut {
  settings: {
    daily_limit: number
    sent_today: number
    gap_min_seconds: number
    gap_max_seconds: number
    paused: boolean
    state: string
    next_send_at: string | null
    mode: 'simulation' | 'smtp'
    mode_reason: string
    mailbox: string
    test_recipient: string
    imap_configured: boolean
    imap_last_poll_at: string | null
    imap_last_result: string | null
    tracking_enabled: boolean
  }
  items: {
    email_id: number
    lead_id: number
    mailbox: string
    scheduled_at: string | null
    status: QueueRow['status']
    simulated: boolean
    message_id: string | null
    error: string | null
  }[]
}
interface EventOut {
  lead_id: number
  type: EventType
  at: string | null
  detail: string
}
interface NoReplyOut {
  lead_id: number
  sent_at: string | null
  days_since: number
  next_step: string
  note: string
}
interface BounceOut {
  lead_id: number
  type: 'hard' | 'soft'
  code: string
  date: string | null
  action: string
}
interface ViewedOut {
  lead_id: number
  type: ViewedRow['type']
  snippet: string
  time: string | null
  customer: CustomerStatus
  sequence: ViewedRow['sequence']
}
interface HandoffOut {
  lead_id: number
  who: string
  said: string
  next_step: string
  salesperson: string | null
  due_at: string | null
  status: string
  upset: boolean
}
interface WhatsAppOut {
  lead_id: number
  eligible: boolean
  blockers: string[]
  phone: string | null
  status: string
  message: string | null
  brochure: string
  queued_at: string | null
}

/* ---------- load ---------- */

export async function loadLive(): Promise<OutreachData> {
  const [leads, drafts, queue, events, noReply, bounced, viewed, handoff, whatsapp] = await Promise.all([
    get<LeadOut[]>('/leads'),
    get<DraftOut[]>('/drafts'),
    get<QueueOut>('/send-queue'),
    get<EventOut[]>('/events'),
    get<NoReplyOut[]>('/no-reply'),
    get<BounceOut[]>('/bounced'),
    get<ViewedOut[]>('/viewed'),
    get<HandoffOut[]>('/handoff'),
    get<WhatsAppOut[]>('/whatsapp'),
  ])
  const s = queue.settings
  const automation: Automation = {
    dailyLimit: s.daily_limit,
    sentToday: s.sent_today,
    gapLabel: `${s.gap_min_seconds}–${s.gap_max_seconds} sec`,
    mailboxes: [s.mailbox],
    paused: s.paused,
    state: s.state,
    mode: s.mode,
    modeReason: s.mode_reason,
    nextSendAt: s.next_send_at ? when(s.next_send_at) : null,
    testRecipient: s.test_recipient,
    imapConfigured: s.imap_configured,
    imapLastPoll: s.imap_last_poll_at ? when(s.imap_last_poll_at) : null,
    imapLastResult: s.imap_last_result,
    trackingEnabled: s.tracking_enabled,
  }
  return {
    leads: leads.map((l): Lead => ({
      id: l.id,
      name: l.name,
      designation: l.designation,
      organisation: l.organisation,
      sector: l.sector,
      city: l.city,
      email: l.email,
      phone: l.phone,
      whatsappOk: l.whatsapp_ok,
      intake: l.intake,
      intakeNote: l.intake_note,
      outcome: l.outcome,
      route: l.route,
      stage: l.stage,
      customer: l.customer,
      upset: l.upset,
      suppressed: l.suppressed,
    })),
    research: leads.map((l): ResearchRow => ({
      leadId: l.id,
      source: l.research.source,
      verifiedEmail: l.research.verified_email,
      dateFound: when(l.research.date_found),
    })),
    drafts: drafts.map((d): Draft => ({
      id: d.id,
      leadId: d.lead_id,
      subject: d.subject,
      body: d.body,
      words: d.words,
      personalization: d.personalization,
      status: d.status,
      reviewNote: d.review_note,
      problems: d.problems,
      factsUsed: d.facts_used,
      emailStatus: d.email_status,
      approvedBy: d.approved_by,
      approvedAt: d.approved_at ? when(d.approved_at) : null,
    })),
    automation,
    queue: queue.items.map((q): QueueRow => ({
      emailId: q.email_id,
      leadId: q.lead_id,
      mailbox: q.mailbox,
      scheduled: when(q.scheduled_at),
      status: q.status,
      messageId: q.message_id,
      simulated: q.simulated,
      error: q.error,
    })),
    events: events.map((e): OutreachEvent => ({
      leadId: e.lead_id,
      type: e.type,
      time: when(e.at),
      sortKey: e.at ?? '',
      detail: e.detail,
    })),
    noReply: noReply.map((r): NoReplyRow => ({
      leadId: r.lead_id,
      sentAt: when(r.sent_at),
      daysSince: r.days_since,
      nextStep: r.next_step,
      note: r.note,
    })),
    bounced: bounced.map((b): BounceRow => ({
      leadId: b.lead_id,
      type: b.type,
      code: b.code,
      date: when(b.date),
      action: b.action,
    })),
    viewed: viewed.map((v): ViewedRow => ({
      leadId: v.lead_id,
      type: v.type,
      snippet: v.snippet,
      time: when(v.time),
      customer: v.customer,
      sequence: v.sequence,
    })),
    handoff: handoff.map((h): HandoffBrief => ({
      leadId: h.lead_id,
      who: h.who,
      said: h.said,
      nextStep: h.next_step,
      salesperson: h.salesperson,
      dueAt: h.due_at ? Date.parse(utc(h.due_at)) : null,
      status: h.status,
      upset: h.upset,
    })),
    whatsapp: whatsapp.map((w): WhatsAppRow => ({
      leadId: w.lead_id,
      eligible: w.eligible,
      reason: w.blockers.join('; ') || null,
      phone: w.phone,
      status: w.status,
      messages: w.message
        ? [
            {
              from: 'assistant',
              time: w.queued_at ? when(w.queued_at) : 'Not sent yet',
              text: w.message,
              attachment: w.brochure,
            },
          ]
        : [],
    })),
  }
}

/* ---------- actions (every one is confirmed on the page and audited by the service) ---------- */

export interface ImportResult {
  imported: number
  already_known: number
  valid: number
  duplicates: number
  opted_out: number
  /** Research import only: it is still running in the background. */
  more?: boolean
  invalid: {
    row: number | string
    organisation: string | null
    reason: string
  }[]
}
export interface DraftJob {
  state: 'idle' | 'running' | 'done'
  total?: number
  done?: number
  written?: number
  needs_review?: number
  skipped?: { lead_id: number; reason: string }[]
  writer?: 'claude' | 'template' | null
}
export interface BatchResult {
  approved?: number[]
  refused?: { email_id: number; reason: string }[]
  rejected?: number[]
}
export interface RouteResult {
  target: 'handoff' | 'whatsapp'
  routed: number[]
  blocked: { lead_id: number; reason: string }[]
}
export interface TestResult {
  ok: boolean
  to: string
  mode: string
  message: string
}

export const liveApi = {
  importResearch: (actor?: string) => post<ImportResult>('/leads/import', { actor }),
  uploadCsv: (csv: string, filename: string, actor?: string) =>
    post<ImportResult>('/leads/upload-csv', { csv, filename, actor }),
  generateDrafts: (actor?: string) => post<DraftJob>('/drafts/generate', { actor }),
  draftJob: () => get<DraftJob>('/drafts/generate'),
  generateFor: (leadIds: number[], actor?: string) =>
    post<DraftJob>('/drafts/generate', { lead_ids: leadIds, actor }),
  saveDraft: (id: number, subject: string, body: string, actor?: string) =>
    put<DraftOut>(`/drafts/${id}`, { subject, body, actor }),
  approveDrafts: (ids: number[], actor?: string) =>
    post<BatchResult>('/drafts/approve', { email_ids: ids, actor }),
  rejectDrafts: (ids: number[], actor?: string, reason?: string) =>
    post<BatchResult>('/drafts/reject', { email_ids: ids, actor, reason }),
  approveBatch: (sector: Sector, actor?: string) =>
    post<BatchResult>(`/batches/${sector}/approve`, { actor }),
  rejectBatch: (sector: Sector, actor?: string) => post<BatchResult>(`/batches/${sector}/reject`, { actor }),
  pause: (actor?: string) => post('/send/pause', { actor }),
  resume: (actor?: string) => post('/send/resume', { actor }),
  sendTest: (actor?: string) => post<TestResult>('/send/test', { actor }),
  pollMailbox: (actor?: string) => post<{ processed: number; result: string }>('/events/poll', { actor }),
  suppress: (emails: string[], reason: string, actor?: string) =>
    post<{ added: number; already_listed: number }>('/suppression', {
      emails,
      reason,
      actor,
    }),
  route: (leadIds: number[], target: 'handoff' | 'whatsapp', actor?: string) =>
    post<RouteResult>(`/${target}`, { lead_ids: leadIds, actor }),
}

/* ---------- one lead, for the Leads side panel ---------- */

export interface EmailView {
  id: number
  kind: string
  attempt: number
  subject: string
  body: string
  status: string
  approved_by: string | null
  approved_at: string | null
  sent_at: string | null
  mode: string | null
  error: string | null
  created_at: string
  events: { id: number; type: string; source: string; detail: string | null; occurred_at: string }[]
}
export interface ReplyView {
  id: number
  text: string
  source: string
  classification: string
  reason: string
  classified_by: string
  received_at: string
}
export interface HandoffView {
  id: number
  target: 'handoff' | 'whatsapp'
  status: string
  trigger: string | null
  detail: string | null
  updated_at: string
}
export interface ActivityView {
  id: number
  actor: string
  action: string
  detail: Record<string, unknown>
  created_at: string
}
export interface LeadDetail {
  id: number
  research_company_id: number | null
  external_ref: string | null
  company_name: string
  contact_name: string | null
  contact_role: string | null
  email: string | null
  phone: string | null
  website: string | null
  sector: string
  sector_source: string
  location: string | null
  description: string | null
  research_summary: string | null
  lead_source: string
  email_permission: boolean | null
  whatsapp_permission: boolean
  consent_note: string | null
  raw_research: Record<string, unknown>
  intake_status: string
  validation_errors: string[]
  duplicate_of_id: number | null
  response_status: string
  qualification_status: string
  follow_up_at: string | null
  reengage_attempts: number
  next_reengage_at: string | null
  created_at: string
  emails: EmailView[]
  responses: ReplyView[]
  handoffs: HandoffView[]
  activities: ActivityView[]
  blockers: string[]
  stage: Stage
  customer: CustomerStatus | null
  upset: boolean
  suppressed: boolean
}
export type Classification =
  'interested' | 'follow_up_later' | 'not_interested' | 'unsubscribed' | 'replied' | 'upset'

export const leadApi = {
  get: (id: number) => get<LeadDetail>(`/leads/${id}`),
  note: (id: number, text: string, actor?: string) => post<LeadDetail>(`/leads/${id}/notes`, { text, actor }),
  draft: (id: number, actor?: string) => post<LeadDetail>(`/leads/${id}/draft`, { actor }),
  fix: (id: number, fields: Record<string, string>, actor?: string) =>
    post<LeadDetail>(`/leads/${id}/fix`, { ...fields, actor }),
  eligibility: (
    id: number,
    v: { email_permission: boolean | null; whatsapp_permission: boolean; consent_note: string },
    actor?: string,
  ) => put<LeadDetail>(`/leads/${id}/eligibility`, { ...v, actor }),
  reply: (id: number, text: string, classification: Classification | null, actor?: string) =>
    post<LeadDetail>(`/leads/${id}/replies`, { text, classification, actor }),
  reclassify: (responseId: number, classification: Classification, actor?: string) =>
    post<LeadDetail>(`/replies/${responseId}/reclassify`, { classification, actor }),
  suppress: (id: number, note: string, actor?: string) =>
    post<LeadDetail>(`/leads/${id}/suppress`, { note: note || null, actor }),
  reactivate: (id: number, evidence: string, actor?: string) =>
    post<LeadDetail>(`/leads/${id}/reactivate`, { permission_evidence: evidence, actor }),
  retryHandoff: (handoffId: number, actor?: string) =>
    post<LeadDetail>(`/handoffs/${handoffId}/retry`, { actor }),
  resolve: (emailId: number, action: 'retry' | 'mark_sent' | 'cancel', actor?: string) =>
    post<LeadDetail>(`/emails/${emailId}/resolve`, { action, actor }),
  event: (
    emailId: number,
    type: 'delivery_confirmed' | 'bounced',
    source: string,
    evidence: string,
    actor?: string,
  ) => post<LeadDetail>(`/emails/${emailId}/events`, { type, source, evidence, actor }),
}
