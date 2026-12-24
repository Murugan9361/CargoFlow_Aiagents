import { uid } from '../lib/id'
import { LEAD_FILTER_KEY } from '../api/whatsapp'
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router'
import { AGENTS } from '../api/agents'
import { formatIST } from '../lib/time'
import { nodeById } from '../flow/flow'
import {
  createSession,
  loadSession,
  loadSettings,
  sendMessage,
  testConnection,
  type AgentReply,
  type AgentSettingsView,
  type Handoff,
} from './api'

interface Line {
  key: string
  role: 'user' | 'agent' | 'note'
  text: string
  at: string
  reply?: AgentReply
  tone?: 'ok' | 'warn' | 'bad'
}

/** Ready questions, for agents whose chat can answer them. */
const SUGGESTIONS: Record<string, string[]> = {
  whatsapp: [
    'Who should I contact first?',
    'Are there any duplicate names?',
    'Summarise my leads',
    'Why did leads decline?',
  ],
}

const storeKey = (agent: string) => `cargoflow.chat.${agent}`
const newLead = () => `WORK-${uid().slice(0, 8).toUpperCase()}`
const nameOf = (id: string) => nodeById(id)?.name ?? id

function Card({ card }: { card: NonNullable<AgentReply['cards']>[number] }) {
  return (
    <div className={`chatcard chatcard-${card.kind}`}>
      <b>{card.title}</b>
      {card.body && <p>{card.body}</p>}
      {card.items && card.items.length > 0 && (
        <ul>
          {card.items.map((item, i) => (
            <li key={i}>
              {Object.entries(item)
                .map(([k, v]) => `${k}: ${v}`)
                .join(' · ')}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

function Reply({ reply, plain }: { reply: AgentReply; plain?: boolean }) {
  if (plain) return <p>{reply.summary}</p>
  return (
    <>
      <p>{reply.summary}</p>
      {reply.score !== null && <span className="chatscore">Score {reply.score}/100</span>}
      {reply.cards.map((card, i) => (
        <Card key={i} card={card} />
      ))}
      <details className="chatjson">
        <summary>Raw JSON</summary>
        <pre>{JSON.stringify(reply, null, 2)}</pre>
      </details>
    </>
  )
}

export function ChatPanel({
  agent,
  hint,
  examples = [],
  keylessNote,
  greeting,
  suggestions = [],
  restored,
  onReset,
  onSession,
  footer,
  footerKey,
  plain,
  noDemo,
  followUpButtons,
}: {
  agent: string
  hint?: string
  /** Messages offered as one-click starting points. They fill the box; nothing is sent. */
  examples?: string[]
  /** Replaces the server's note while no AI key is set. */
  keylessNote?: string
  /** The agent's opening message, in place of the hint. */
  greeting?: string
  /** One-click answers to the last question. They are sent. */
  suggestions?: string[]
  /** An earlier conversation to show in place of the live one, such as the chat behind an old search. */
  restored?: { key: string; lines: { role: 'user' | 'agent'; text: string; at: string }[] }
  onReset?: () => void
  /** The chat session this panel is in, or null before the first message and after New chat. */
  onSession?: (id: string | null) => void
  /** Shown at the end of the conversation, such as a question that needs a decision. */
  footer?: ReactNode
  /** Changing it scrolls the conversation to the footer. */
  footerKey?: string
  /** Only what is said and what went wrong: no scores, cards, raw replies or progress notes. */
  plain?: boolean
  /** No demo mode: without a gateway sign-in the chat says so and calls nothing. */
  noDemo?: boolean
  /** Show the 2 to 4 buttons the agent sets with each answer, and these before the first one. */
  followUpButtons?: string[]
}) {
  const name = AGENTS.find((a) => a.id === agent)?.name ?? agent
  const queryClient = useQueryClient()
  const [lines, setLines] = useState<Line[]>([])
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [settings, setSettings] = useState<AgentSettingsView | null>(null)
  /** The last message the model could not answer, so it can be tried again or the connection tested. */
  const [failed, setFailed] = useState<{ text: string; message: string } | null>(null)
  const sessionRef = useRef<string | null>(sessionStorage.getItem(storeKey(agent)))
  const leadRef = useRef<string>(newLead())
  const endRef = useRef<HTMLDivElement>(null)
  const logRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    void loadSettings(agent).then(setSettings)
    const id = sessionRef.current
    if (!id) return
    loadSession(agent, id)
      .then((messages) =>
        setLines(
          messages.map((m) => ({
            key: `m${m.id}`,
            role: m.role === 'user' ? 'user' : 'agent',
            text: m.content,
            at: m.created_at,
            reply: m.result ?? undefined,
          })),
        ),
      )
      .catch(() => {
        sessionRef.current = null
        sessionStorage.removeItem(storeKey(agent))
        onSession?.(null)
      })
  }, [agent]) // eslint-disable-line react-hooks/exhaustive-deps -- runs when the agent changes, not when the page passes a new callback

  useEffect(() => {
    if (!restored) return
    setLines(restored.lines.map((l, i) => ({ key: `${restored.key}-${i}`, role: l.role, text: l.text, at: l.at })))
  }, [restored?.key]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    // A block body on purpose: an effect must not hand React a return value.
    endRef.current?.scrollIntoView?.({ block: 'end' })
  }, [lines])

  useEffect(() => {
    // Only the conversation scrolls, never the page under the reader.
    if (footerKey && logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight
  }, [footerKey])

  const push = (line: Omit<Line, 'key' | 'at'>) =>
    setLines((all) => [...all, { ...line, key: uid(), at: new Date().toISOString() }])

  async function submit(e?: FormEvent, chosen?: string) {
    e?.preventDefault()
    const message = (chosen ?? text).trim()
    if (!message || busy) return
    setText('')
    setBusy(true)
    setFailed(null)
    push({ role: 'user', text: message })
    try {
      if (!sessionRef.current) {
        sessionRef.current = await createSession(agent, leadRef.current)
        sessionStorage.setItem(storeKey(agent), sessionRef.current)
        onSession?.(sessionRef.current)
      }
      for await (const item of sendMessage(agent, sessionRef.current, message, leadRef.current, noDemo)) {
        if (item.event === 'result') push({ role: 'agent', text: item.data.summary, reply: item.data })
        else if (item.event === 'action') {
          const refresh = () =>
            item.data.refreshes.forEach((k) => void queryClient.invalidateQueries({ queryKey: [k] }))
          refresh()
          // A run keeps going after the reply, so look again shortly.
          if (item.data.ok) setTimeout(refresh, 4000)
          // "Show the declined leads": hand the filter to the table on the page.
          const filter = item.data.result?.filter
          if (item.data.ok && filter)
            queryClient.setQueryData(LEAD_FILTER_KEY, { ...filter, asked: Date.now() })
          push({
            role: 'note',
            tone: item.data.ok ? 'ok' : 'bad',
            text: item.data.ok ? `${item.data.message} The page was refreshed.` : item.data.message,
          })
        } else if (item.event === 'handoff') {
          const h = item.data as Handoff
          push({
            role: 'note',
            tone: 'ok',
            text: `Passed to ${nameOf(h.to)}${h.kind === 'escalation' ? ' (hand-over)' : ''}.`,
          })
        } else if (item.event === 'approval_required')
          push({
            role: 'note',
            tone: 'warn',
            text: `Waiting for approval before it goes to ${nameOf(item.data.to)}.`,
          })
        else if (item.event === 'route_rejected') push({ role: 'note', tone: 'bad', text: item.data.message })
        else if (item.event === 'paused') push({ role: 'note', tone: 'bad', text: item.data.message })
        else if (item.event === 'error') {
          push({ role: 'note', tone: 'bad', text: item.data.message })
          if (item.data.kind || /API key/i.test(item.data.message)) setFailed({ text: message, message: item.data.message })
        }
      }
    } catch {
      push({ role: 'note', tone: 'bad', text: 'Something went wrong. Please try again.' })
    } finally {
      setBusy(false)
      void loadSettings(agent).then(setSettings)
    }
  }

  async function checkConnection() {
    setBusy(true)
    try {
      const result = await testConnection(agent)
      push({ role: 'note', tone: result.ok ? 'ok' : 'bad', text: result.message })
      if (result.ok) setFailed(null)
    } finally {
      setBusy(false)
    }
  }

  function onKey(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      void submit()
    }
  }

  function reset() {
    sessionStorage.removeItem(storeKey(agent))
    sessionRef.current = null
    leadRef.current = newLead()
    setLines([])
    onSession?.(null)
    onReset?.()
  }

  const noKey = settings?.llm_mode === 'no_key'
  const mock = !settings || settings.llm_mode === 'mock' || noKey
  // The AI proposes what to ask next with each answer; before the first one, the ready questions.
  const followUps = [...lines].reverse().find((line) => line.reply)?.reply?.follow_ups
  const quickAsks = followUpButtons
    ? followUps?.length
      ? followUps.slice(0, 4)
      : followUpButtons
    : SUGGESTIONS[agent] && (followUps?.length ? followUps.slice(0, 4) : SUGGESTIONS[agent])
  return (
    <aside className="chat" aria-label={`Chat with ${name}`}>
      <div className="chathead">
        <div>
          <b>Chat with {name}</b>
          <small className={mock ? 'tone-text-warn' : 'tone-text-ok'}>
            {!settings ? (noDemo ? 'Sign in with a gateway account to chat' : 'demo mode (mock login)') : (mock && keylessNote) || settings.llm_mode_note}
          </small>
          {noKey && (
            <Link className="chip" to="/settings">
              Set the API key
            </Link>
          )}
        </div>
        <button type="button" className="chip" onClick={reset} disabled={busy}>
          New chat
        </button>
      </div>
      <div className="chatlog" role="log" aria-live="polite" ref={logRef}>
        {greeting && lines.length === 0 && (
          <div className="chatline chatline-agent">
            <p>{greeting}</p>
          </div>
        )}
        {!greeting && lines.length === 0 && (
          <p className="mut chatempty">
            {hint ??
              `Tell ${name} what to do. It follows its own rules and passes the work to the next agent in the flow.`}
          </p>
        )}
        {lines.length === 0 &&
          examples.map((example) => (
            <button key={example} type="button" className="chip chatexample" onClick={() => setText(example)}>
              {example}
            </button>
          ))}
        {lines
          .filter((line) => !plain || line.role !== 'note' || line.tone === 'bad')
          .map((line) => (
            <div
              key={line.key}
              className={`chatline chatline-${line.role}${line.tone ? ` ${line.tone}` : ''}`}
            >
              {line.role === 'agent' && line.reply ? (
                <Reply reply={line.reply} plain={plain} />
              ) : (
                <p>{line.text}</p>
              )}
              {line.role !== 'note' && <time>{formatIST(line.at)}</time>}
            </div>
          ))}
        {busy && <div className="chatline chatline-agent mut">Working…</div>}
        {footer}
        {failed && !busy && (
          <div className="chatsuggest" role="group" aria-label="The model did not answer">
            <button type="button" className="chip" onClick={() => void submit(undefined, failed.text)}>
              Try again
            </button>
            <button type="button" className="chip" onClick={() => void checkConnection()}>
              Test connection
            </button>
            <Link className="chip" to="/settings">
              Key settings
            </Link>
          </div>
        )}
        <div ref={endRef} />
      </div>
      {quickAsks && (
        <div className="chatsuggest" aria-label="Suggested questions">
          {quickAsks.map((question) => (
            <button
              key={question}
              type="button"
              className="chip"
              disabled={busy}
              onClick={() => void submit(undefined, question)}
            >
              {question}
            </button>
          ))}
        </div>
      )}
      {suggestions.length > 0 && (
        <div className="chatsuggest" role="group" aria-label="Quick answers">
          {suggestions.map((s) => (
            <button
              key={s}
              type="button"
              className="chip"
              disabled={busy}
              onClick={() => void submit(undefined, s)}
            >
              {s}
            </button>
          ))}
        </div>
      )}
      <form className="chatform" onSubmit={submit}>
        <textarea
          className="input"
          rows={2}
          value={text}
          placeholder={`Message ${name}…  (Enter to send)`}
          aria-label={`Message ${name}`}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={onKey}
          disabled={busy}
        />
        <button className="btn" type="submit" disabled={busy || !text.trim()}>
          Send
        </button>
      </form>
    </aside>
  )
}
