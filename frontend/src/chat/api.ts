/** Chat with one agent: the agent's chat API through the gateway (/api/<agent>/chat/...), or a local demo. */
import { uid } from '../lib/id'
import { gateway } from '../api/client'
import { GATEWAY_URL } from '../api/config'
import { getSession } from '../auth/session'

export interface ResultCard {
  kind: string
  title: string
  body?: string | null
  items?: Record<string, string>[]
}

export interface AgentReply {
  summary: string
  cards: ResultCard[]
  answerable: boolean
  handover_required: boolean
  handover_reason: string | null
  suggested_next: string | null
  trigger: string | null
  lead_id: string | null
  score: number | null
  payload: Record<string, unknown>
  /** Questions the agent suggests asking next, where it offers them. */
  follow_ups?: string[]
}

export interface Handoff {
  id: string
  to: string
  kind: string
  mode: string
  status: string
}

export type ChatEvent =
  | { event: 'started'; data: { mock: boolean; provider: string; model: string; context_version: number } }
  | { event: 'result'; data: AgentReply }
  | { event: 'handoff' | 'approval_required'; data: Handoff }
  | {
      event: 'action'
      data: {
        name: string
        ok: boolean
        message: string
        refreshes: string[]
        result?: { filter?: { status: string; language: string; search?: string } }
      }
    }
  | { event: 'route_rejected'; data: { message: string } }
  | { event: 'paused'; data: { message: string } }
  /** `kind` is set when the model provider failed: invalid_key, payment_required, rate_limited, unavailable, ... */
  | { event: 'error'; data: { message: string; kind?: string } }
  | { event: 'done'; data: Record<string, never> }

export interface StoredMessage {
  id: number
  role: 'user' | 'assistant'
  content: string
  result: AgentReply | null
  created_at: string
}

export interface AgentSettingsView {
  llm_mode: 'mock' | 'live' | 'no_key'
  llm_mode_note: string
  provider: string
  model: string
  paused: boolean
  paused_reason: string | null
  enabled: boolean
}

/** Splits a server-sent-event buffer into complete events and the unfinished rest. */
export function parseSse(buffer: string): { events: ChatEvent[]; rest: string } {
  const blocks = buffer.split('\n\n')
  const rest = blocks.pop() ?? ''
  const events: ChatEvent[] = []
  for (const block of blocks) {
    const name = /^event: (.+)$/m.exec(block)?.[1]
    const data = /^data: (.*)$/m.exec(block)?.[1]
    if (!name || data === undefined) continue
    try {
      events.push({ event: name, data: JSON.parse(data) } as ChatEvent)
    } catch {
      /* a broken block is skipped; the stream carries on */
    }
  }
  return { events, rest }
}

const base = (agent: string) => `/api/${agent}`
const live = () => getSession()?.mode === 'gateway'

export async function createSession(agent: string, leadId: string): Promise<string> {
  if (!live()) return `demo-${uid()}`
  const made = await gateway.send<{ id: string }>('POST', `${base(agent)}/chat/sessions`, {
    title: 'Chat',
    lead_id: leadId,
  })
  return made.id
}

export async function loadSession(agent: string, id: string): Promise<StoredMessage[]> {
  if (!live() || id.startsWith('demo-')) return []
  const session = await gateway.pending<{ messages: StoredMessage[] }>(`${base(agent)}/chat/sessions/${id}`)
  return session.messages
}

export async function loadSettings(agent: string): Promise<AgentSettingsView | null> {
  if (!live()) return null
  try {
    return await gateway.pending<AgentSettingsView>(`${base(agent)}/agent/settings`)
  } catch {
    return null
  }
}

export interface ConnectionTest {
  ok: boolean
  mode: string
  message: string
  kind?: string
}

/** "Test connection": asks the agent's model provider whether the saved key works. Sends no message to a lead. */
export async function testConnection(agent: string): Promise<ConnectionTest> {
  if (!live()) return { ok: false, mode: 'none', message: 'Sign in with a gateway account to test the connection.' }
  try {
    return await gateway.send<ConnectionTest>('POST', `${base(agent)}/agent/secret/test`, {})
  } catch (error) {
    return { ok: false, mode: 'live', message: error instanceof Error ? error.message : 'The test could not run.' }
  }
}

const TRIGGER = /\b(price|pricing|quote|cost|how much|demo|contract|human|person|salesperson)\b/i

/** What the chat shows when you are signed in with the mock login: no server is called. */
async function* demoStream(agent: string, text: string, leadId: string): AsyncGenerator<ChatEvent> {
  yield { event: 'started', data: { mock: true, provider: 'demo', model: 'demo', context_version: 0 } }
  const handover = TRIGGER.test(text)
  yield {
    event: 'result',
    data: {
      summary: handover ? 'Handoff to salesperson' : `[demo] ${agent} agent received: ${text.slice(0, 200)}`,
      cards: [
        {
          kind: handover ? 'handoff' : 'text',
          title: handover ? 'Handoff to salesperson' : 'Demo mode',
          body: handover
            ? 'A salesperson will take this over.'
            : 'You are signed in with the mock login, so this reply is not from the server. Sign in with the admin account to talk to the real agent.',
        },
      ],
      answerable: true,
      handover_required: handover,
      handover_reason: handover ? 'asks_price' : null,
      suggested_next: null,
      trigger: null,
      lead_id: leadId,
      score: null,
      payload: {},
    },
  }
  yield { event: 'done', data: {} }
}

/** Sends one message and yields the agent's events as they arrive. */
export async function* sendMessage(
  agent: string,
  sessionId: string,
  text: string,
  leadId: string,
  noDemo = false,
): AsyncGenerator<ChatEvent> {
  if (noDemo && !live()) {
    yield { event: 'error', data: { message: 'Sign in with a gateway account to use this chat. It has no demo mode.' } }
    return
  }
  if (!live() || sessionId.startsWith('demo-')) {
    yield* demoStream(agent, text, leadId)
    return
  }
  const session = getSession()
  let response: Response
  try {
    response = await fetch(`${GATEWAY_URL}${base(agent)}/chat/sessions/${sessionId}/messages`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${session?.mode === 'gateway' ? session.token : ''}`,
      },
      body: JSON.stringify({ content: text }),
      signal: AbortSignal.timeout(120_000),
    })
  } catch {
    yield { event: 'error', data: { message: 'The gateway could not be reached.' } }
    return
  }
  if (!response.ok || !response.body) {
    const body = (await response.json().catch(() => null)) as { detail?: unknown } | null
    const detail = typeof body?.detail === 'string' ? body.detail : `Request failed (${response.status})`
    yield { event: 'error', data: { message: detail } }
    return
  }
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const parsed = parseSse(buffer)
    buffer = parsed.rest
    yield* parsed.events
  }
}

export interface WorkItem {
  id: number
  kind: string
  title: string
  lead_id: string | null
  content: Record<string, unknown>
  status: 'draft' | 'approved' | 'rejected' | 'done'
  decided_by: string | null
  created_at: string | null
}

/** What this agent made from chat. Empty with the mock login: nothing is saved there. */
export async function loadWorkItems(agent: string): Promise<WorkItem[]> {
  if (!live()) return []
  return gateway.pending<WorkItem[]>(`${base(agent)}/agent/work-items`)
}

export async function decideWorkItem(agent: string, id: number, approve: boolean): Promise<WorkItem> {
  return gateway.send<WorkItem>(
    'POST',
    `${base(agent)}/agent/work-items/${id}/${approve ? 'approve' : 'reject'}`,
    {},
  )
}
