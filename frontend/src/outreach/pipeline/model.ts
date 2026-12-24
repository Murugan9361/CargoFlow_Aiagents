/**
 * The one data shape every Outreach page reads, loaded from the Outreach Agent service (see live.ts). Every
 * count, badge and list is computed here from the loaded data, never hard-coded.
 */

export type Sector = 'College' | 'School' | 'IT' | 'Other'
export type Tone = 'green' | 'amber' | 'red' | 'blue' | 'grey'
export type Outcome = 'not_sent' | 'no_reply' | 'bounced' | 'viewed'
export type Route = 'handoff' | 'whatsapp' | 'stopped'
/** The one stage tab a lead is in. Every lead is in exactly one, so the stage badges never overlap. */
export type Stage =
  'leads' | 'drafts' | 'automation' | 'no-reply' | 'bounced' | 'viewed' | 'handoff' | 'whatsapp'
/** pending_approval: submitted by the Research Agent, waiting for a person. Nothing is drafted or sent until then. */
export type Approval = 'pending_approval' | 'approved' | 'rejected'
export type Intake = 'Valid' | 'Duplicate' | 'Opted-out' | 'Invalid'
export type Personalization = 'High' | 'Medium' | 'Low'
export type DraftStatus = 'ok' | 'needs_review'
/** Interested goes to Handoff, Little ok to WhatsApp; Not interested is suppressed. */
export type CustomerStatus = 'Interested' | 'Little ok' | 'Not interested'
export type EventType = 'sent' | 'reply' | 'click' | 'bounce' | 'demo request' | 'auto-reply' | 'refused'
export type EventClass = 'No reply yet' | 'Bounce' | 'Reply/Click/Demo' | 'Logged' | 'Refused'

export interface Lead {
  id: number
  name: string | null
  designation: string | null
  organisation: string
  sector: Sector
  city: string | null
  email: string | null
  phone: string | null
  whatsappOk: boolean
  intake: Intake
  intakeNote: string
  outcome: Outcome
  route: Route | null
  stage: Stage
  customer: CustomerStatus | null
  /** An upset reply: every automatic message stopped and a person took over. */
  upset: boolean
  suppressed: boolean
  approval: Approval
  approvedBy: string | null
  approvedAt: string | null
  submittedBy: string | null
  submittedAt: string | null
  researchRunId: number | null
}

export interface ResearchRow {
  leadId: number
  source: string
  verifiedEmail: boolean
  dateFound: string
  /** "From Research run 73, approved by admin on 23 Dec": where the lead came from, or null if it has no origin. */
  from: string | null
  runId: number | null
  /** The Research Agent's record of the hand-off is complete (event id, run, approver, evidence). */
  genuine: boolean
}

/** What has arrived from the Research Agent, from real records only. */
export interface ResearchInbox {
  /** The service is listening for the Research Agent's events. */
  receiving: boolean
  lastEventAt: string | null
  leads: number
  byRun: { runId: number; leads: number }[]
  undrafted: number
  refused: { reason: string; at: string }[]
}

export interface Draft {
  /** The email id. */
  id: number
  leadId: number
  subject: string
  body: string
  words: number
  personalization: Personalization
  status: DraftStatus
  reviewNote: string | null
  problems: string[]
  factsUsed: string[]
  /** pending_approval, approved, rejected, smtp_accepted, ... */
  emailStatus: string
  approvedBy: string | null
  approvedAt: string | null
}

export interface Automation {
  dailyLimit: number
  sentToday: number
  gapLabel: string
  mailboxes: string[]
  paused: boolean
  /** ready | paused | daily limit reached | waiting for the gap between sends */
  state: string
  /** off: no email provider is connected, nothing is sent. smtp: a provider is connected. */
  mode: 'off' | 'smtp'
  modeReason: string | null
  nextSendAt: string | null
  testRecipient: string | null
  imapConfigured: boolean
  imapLastPoll: string | null
  imapLastResult: string | null
  trackingEnabled: boolean
}

export interface QueueRow {
  emailId: number | null
  leadId: number
  mailbox: string
  scheduled: string
  status: 'queued' | 'sent' | 'failed'
  messageId: string | null
  error: string | null
}

export interface OutreachEvent {
  /** Null for a lead the Research Agent sent that was refused: it was never stored. */
  leadId: number | null
  type: EventType
  /** Shown as is. */
  time: string
  /** Sorts the timeline. */
  sortKey: string
  detail: string
}

export interface NoReplyRow {
  leadId: number
  sentAt: string
  daysSince: number
  nextStep: string
  note: string
}

export interface BounceRow {
  leadId: number
  type: 'hard' | 'soft'
  code: string
  date: string
  action: string
}

export interface ViewedRow {
  leadId: number
  type: 'reply' | 'click' | 'demo'
  snippet: string
  time: string
  customer: CustomerStatus
  sequence: 'paused' | 'stopped'
}

export interface HandoffBrief {
  leadId: number
  who: string
  said: string
  nextStep: string
  salesperson: string | null
  /** Epoch ms when the 15-minute business-hours call window ends. */
  dueAt: number | null
  status: string | null
  upset: boolean
}

export interface ChatMessage {
  from: 'assistant' | 'lead'
  time: string
  text: string
  attachment?: string
}

export interface WhatsAppRow {
  leadId: number
  /** Shared a number AND agreed to WhatsApp. Otherwise the page shows the Email only fallback. */
  eligible: boolean
  reason: string | null
  phone: string | null
  status: string | null
  messages: ChatMessage[]
}

export interface OutreachData {
  leads: Lead[]
  research: ResearchRow[]
  drafts: Draft[]
  automation: Automation
  queue: QueueRow[]
  events: OutreachEvent[]
  noReply: NoReplyRow[]
  bounced: BounceRow[]
  viewed: ViewedRow[]
  handoff: HandoffBrief[]
  whatsapp: WhatsAppRow[]
  inbox: ResearchInbox
}

/* ---------- derived values ---------- */

export const SECTORS: Sector[] = ['College', 'School', 'IT', 'Other']
export const STAGE_LABEL: Record<Stage, string> = {
  leads: 'New',
  drafts: 'Drafts',
  automation: 'Automation',
  'no-reply': 'No Reply',
  bounced: 'Bounced',
  viewed: 'Viewed',
  handoff: 'Handoff',
  whatsapp: 'WhatsApp',
}
export const STAGES = Object.keys(STAGE_LABEL) as Stage[]
export const STAGE_TONE: Record<Stage, Tone> = {
  leads: 'grey',
  drafts: 'amber',
  automation: 'blue',
  'no-reply': 'amber',
  bounced: 'red',
  viewed: 'red',
  handoff: 'green',
  whatsapp: 'blue',
}

/** Missing values show as "-". */
export const dash = (v: string | number | null | undefined) =>
  v === null || v === undefined || v === '' ? '-' : String(v)

export const findLead = (data: OutreachData, id: number): Lead | undefined =>
  data.leads.find((l) => l.id === id)

/** Display name of a lead: the person, else the organisation. */
export const leadName = (l: Lead | undefined) => l?.name || l?.organisation || '-'

/**
 * The status chip of a lead: "Awaiting approval" while a person has not approved it, "Rejected" if one refused it,
 * otherwise the tab it is in.
 */
export const leadStatus = (lead: Lead): { label: string; tone: Tone } =>
  lead.approval === 'pending_approval'
    ? { label: 'Awaiting approval', tone: 'amber' }
    : lead.approval === 'rejected'
      ? { label: 'Rejected', tone: 'grey' }
      : { label: STAGE_LABEL[lead.stage], tone: STAGE_TONE[lead.stage] }

/** A lead a person has not approved: no draft, hand-off or WhatsApp action is offered for it. */
export const heldBack = (lead: Lead | undefined) => !!lead && lead.approval !== 'approved'

/** Why a lead that is not approved has its actions off. */
export const notApprovedWhy = (lead: Lead | undefined) =>
  lead?.approval === 'rejected'
    ? 'Rejected: this lead was not approved, so nothing is drafted or sent for it.'
    : 'Awaiting approval: approve it on the Sector Batches tab first. Nothing is drafted or sent until then.'

export const INTAKE_TONE: Record<Intake, Tone> = {
  Valid: 'green',
  Duplicate: 'grey',
  'Opted-out': 'amber',
  Invalid: 'red',
}
export const DRAFT_TONE: Record<DraftStatus, Tone> = {
  ok: 'green',
  needs_review: 'amber',
}
export const LEVEL_TONE: Record<Personalization, Tone> = {
  High: 'green',
  Medium: 'blue',
  Low: 'grey',
}
export const CUSTOMER_TONE: Record<CustomerStatus, Tone> = {
  Interested: 'green',
  'Little ok': 'amber',
  'Not interested': 'red',
}
export const CLASS_TONE: Record<EventClass, Tone> = {
  'No reply yet': 'amber',
  Bounce: 'red',
  'Reply/Click/Demo': 'green',
  Logged: 'grey',
  Refused: 'red',
}
export const EVENT_TONE: Record<EventType, Tone> = {
  sent: 'grey',
  reply: 'green',
  click: 'blue',
  bounce: 'red',
  'demo request': 'green',
  'auto-reply': 'amber',
  refused: 'red',
}

/** Auto-replies are not replies. A send is classified only when nothing else came back. */
export function classify(data: OutreachData, e: OutreachEvent): EventClass {
  if (e.type === 'refused') return 'Refused'
  if (e.type === 'bounce') return 'Bounce'
  if (e.type === 'auto-reply') return 'No reply yet'
  if (e.type === 'sent') return (e.leadId === null ? undefined : findLead(data, e.leadId))?.outcome === 'no_reply' ? 'No reply yet' : 'Logged'
  return 'Reply/Click/Demo'
}

export const eventsFor = (data: OutreachData, leadId: number) =>
  data.events.filter((e) => e.leadId === leadId)
export const draftFor = (data: OutreachData, leadId: number) => data.drafts.find((d) => d.leadId === leadId)
export const sentAt = (data: OutreachData, leadId: number) =>
  data.queue.find((q) => q.leadId === leadId && q.status === 'sent')?.scheduled ?? '-'
export const isApproved = (d: Draft) => d.approvedAt !== null

/** The sectors that have leads, in a fixed order. */
export const sectorsIn = (data: OutreachData): Sector[] =>
  SECTORS.filter((s) => data.leads.some((l) => l.sector === s))

export interface BatchView {
  sector: Sector
  drafts: Draft[]
  firstSubject: string | null
  approvedBy: string | null
  approvedAt: string | null
  state: 'approved' | 'rejected' | 'waiting' | 'empty'
  needsReview: number
}

export function batches(data: OutreachData): BatchView[] {
  return SECTORS.map((sector) => {
    const drafts = data.drafts.filter((d) => findLead(data, d.leadId)?.sector === sector)
    const approved = drafts.filter(isApproved)
    const last = [...approved].sort((a, b) => (a.approvedAt ?? '').localeCompare(b.approvedAt ?? '')).pop()
    const waiting = drafts.some((d) => d.emailStatus === 'pending_approval' || d.emailStatus === 'draft')
    const state: BatchView['state'] = !drafts.length
      ? 'empty'
      : waiting
        ? 'waiting'
        : approved.length
          ? 'approved'
          : 'rejected'
    return {
      sector,
      drafts,
      firstSubject: drafts[0]?.subject ?? null,
      approvedBy: last?.approvedBy ?? null,
      approvedAt: last?.approvedAt ?? null,
      state,
      needsReview: drafts.filter((d) => d.status === 'needs_review').length,
    }
  }).filter((b) => b.state !== 'empty' || b.sector !== 'Other')
}

/** Every badge and KPI, counted from the loaded data. The stage counts add up to the number of leads. */
export function counts(data: OutreachData) {
  const at = (s: Stage) => data.leads.filter((l) => l.stage === s).length
  return {
    leads: data.leads.length,
    fresh: at('leads'),
    drafts: at('drafts'),
    automation: at('automation'),
    noReply: at('no-reply'),
    bounced: at('bounced'),
    viewed: at('viewed'),
    handoff: at('handoff'),
    whatsapp: at('whatsapp'),
    drafted: data.drafts.length,
    approved: data.drafts.filter(isApproved).length,
    sent: data.queue.filter((q) => q.status === 'sent').length,
    replied: data.leads.filter((l) => l.outcome === 'viewed').length,
    waitingBatches: batches(data).filter((b) => b.state === 'waiting').length,
    events: data.events.length,
    suppressed: data.leads.filter((l) => l.suppressed).length,
    awaitingApproval: data.leads.filter((l) => l.approval === 'pending_approval').length,
  }
}

/** What the chosen fields of a draft said, for "facts used". */
export function factValues(lead: Lead | undefined, facts: string[]) {
  const labels: Record<string, [string, string | null | undefined]> = {
    name: ['Name', lead?.name],
    designation: ['Designation', lead?.designation],
    organisation: ['Organisation', lead?.organisation],
    city: ['City', lead?.city],
    sector: ['Sector', lead?.sector],
  }
  return facts.filter((f) => labels[f]).map((f) => ({ label: labels[f][0], value: dash(labels[f][1]) }))
}
