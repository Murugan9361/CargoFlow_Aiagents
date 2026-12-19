import { uid } from '../lib/id'
import { LEAD_FILTER_KEY } from '../api/whatsapp'
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { AGENTS } from '../api/agents'
import { formatIST } from '../lib/time'
import { nodeById } from '../flow/flow'
import {
  createSession,
  loadSession,
  loadSettings,
  sendMessage,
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

function Reply({ reply }: { reply: AgentReply }) {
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

export function ChatPanel({ agent }: { agent: string }) {
  const name = AGENTS.find((a) => a.id === agent)?.name ?? agent
  const queryClient = useQueryClient()
  const [lines, setLines] = useState<Line[]>([])
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [settings, setSettings] = useState<AgentSettingsView | null>(null)
  const sessionRef = useRef<string | null>(sessionStorage.getItem(storeKey(agent)))
  const leadRef = useRef<string>(newLead())
  const endRef = useRef<HTMLDivElement>(null)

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
      })
  }, [agent])

  useEffect(() => {
    // A block body on purpose: an effect must not hand React a return value.
    endRef.current?.scrollIntoView?.({ block: 'end' })
  }, [lines])

  const push = (line: Omit<Line, 'key' | 'at'>) =>
    setLines((all) => [...all, { ...line, key: uid(), at: new Date().toISOString() }])

  async function submit(e?: FormEvent, suggested?: string) {
    e?.preventDefault()
    const message = (suggested ?? text).trim()
    if (!message || busy) return
    setText('')
    setBusy(true)
    push({ role: 'user', text: message })
    try {
      if (!sessionRef.current) {
        sessionRef.current = await createSession(agent, leadRef.current)
        sessionStorage.setItem(storeKey(agent), sessionRef.current)
      }
      for await (const item of sendMessage(agent, sessionRef.current, message, leadRef.current)) {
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
            text: item.data.ok
              ? `${item.data.message} The page on the left was refreshed.`
              : item.data.message,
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
        else if (item.event === 'paused' || item.event === 'error')
          push({ role: 'note', tone: 'bad', text: item.data.message })
      }
    } catch {
      push({ role: 'note', tone: 'bad', text: 'Something went wrong. Please try again.' })
    } finally {
      setBusy(false)
      void loadSettings(agent).then(setSettings)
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
  }

  const mock = !settings || settings.llm_mode === 'mock'
  // The AI proposes what to ask next with each answer; before the first one, the ready questions.
  const followUps = [...lines].reverse().find((line) => line.reply)?.reply?.follow_ups
  const suggestions = SUGGESTIONS[agent] && (followUps?.length ? followUps.slice(0, 4) : SUGGESTIONS[agent])
  return (
    <aside className="chat" aria-label={`Chat with ${name}`}>
      <div className="chathead">
        <div>
          <b>Chat with {name}</b>
          <small className={mock ? 'tone-text-warn' : 'tone-text-ok'}>
            {settings ? settings.llm_mode_note : 'demo mode (mock login)'}
          </small>
        </div>
        <button type="button" className="chip" onClick={reset} disabled={busy}>
          New chat
        </button>
      </div>
      <div className="chatlog" role="log" aria-live="polite">
        {lines.length === 0 && (
          <p className="mut chatempty">
            Tell {name} what to do. It follows its own rules and passes the work to the next agent in the
            flow.
          </p>
        )}
        {lines.map((line) => (
          <div key={line.key} className={`chatline chatline-${line.role}${line.tone ? ` ${line.tone}` : ''}`}>
            {line.role === 'agent' && line.reply ? <Reply reply={line.reply} /> : <p>{line.text}</p>}
            {line.role !== 'note' && <time>{formatIST(line.at)}</time>}
          </div>
        ))}
        {busy && <div className="chatline chatline-agent mut">Working…</div>}
        <div ref={endRef} />
      </div>
      {suggestions && (
        <div className="chatsuggest" aria-label="Suggested questions">
          {suggestions.map((question) => (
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
