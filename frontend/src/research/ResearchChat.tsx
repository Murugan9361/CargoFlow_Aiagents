import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from 'react'
import { Link } from 'react-router'
import {
  panelTarget,
  type ChatPayload,
  type PanelTarget,
  type RestoredChat,
  type Suggestion,
} from '../api/research'
import { createSession, loadSession, loadSettings, sendMessage, type AgentSettingsView } from '../chat/api'
import { uid } from '../lib/id'
import { formatIST } from '../lib/time'
import { Answer } from './Answer'
import { ContactsTable } from './ContactsTable'

const AGENT = 'research'
const NAME = 'Research Agent'
/** Where the chat session of this page is kept, so a reload finds the same conversation. */
export const CHAT_KEY = `cargoflow.chat.${AGENT}`

interface Line {
  key: string
  role: 'user' | 'agent' | 'note'
  text: string
  at: string
  /** What an agent's reply carries besides its words: its run, an open request, an answer, the next buttons. */
  payload?: ChatPayload
}

const newLead = () => `WORK-${uid().slice(0, 8).toUpperCase()}`

/** The buttons of a reply. A click sends exactly `send`. */
function buttonsOf(payload: ChatPayload | undefined): Suggestion[] {
  const given = Array.isArray(payload?.suggestions) ? payload.suggestions : []
  return given
    .map((s) => (typeof s === 'string' ? { label: s, send: s } : s))
    .filter(
      (s): s is Suggestion =>
        !!s && typeof s.label === 'string' && typeof s.send === 'string' && !!s.send.trim(),
    )
    .slice(0, 6)
}

/**
 * The chat of the Research page. Every message goes to the agent: the page answers nothing and starts nothing
 * itself. It differs from the shared chat panel in what it does with a reply: it tells the page which run or
 * request the reply is about (so the left panel follows the newest request), shows a research answer with its
 * sources, and offers the reply's own buttons.
 */
export function ResearchChat({
  greeting,
  keylessNote,
  restored,
  onSession,
  onReset,
  onPanel,
  footer,
  footerKey,
}: {
  /** The agent's opening message. */
  greeting: string
  /** Shown in place of the server's note while no AI key is set. */
  keylessNote?: string
  /** An earlier conversation to show in place of the live one: the chat behind a search opened from history. */
  restored?: RestoredChat
  /** The chat session this panel is in, or null before the first message and after New chat. */
  onSession?: (id: string | null) => void
  onReset?: () => void
  /**
   * What the left panel should show. Called once when the stored conversation has been read (`live` false, with
   * what its newest reply was about, or null), and then for every new reply that is about a run or a request.
   */
  onPanel?: (target: PanelTarget | null, live: boolean) => void
  /** Shown at the end of the conversation, such as a question that needs a decision. */
  footer?: ReactNode
  /** Changing it scrolls the conversation to the footer. */
  footerKey?: string
}) {
  const queryClient = useQueryClient()
  const [lines, setLines] = useState<Line[]>([])
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [settings, setSettings] = useState<AgentSettingsView | null>(null)
  const sessionRef = useRef<string | null>(sessionStorage.getItem(CHAT_KEY))
  const leadRef = useRef<string>(newLead())
  const endRef = useRef<HTMLDivElement>(null)
  const logRef = useRef<HTMLDivElement>(null)
  // The page's handlers as they are now, for work that outlives one render.
  const handlers = useRef({ onSession, onPanel })
  useEffect(() => {
    handlers.current = { onSession, onPanel }
  })

  useEffect(() => {
    let gone = false
    void loadSettings(AGENT).then((found) => !gone && setSettings(found))
    const id = sessionRef.current
    if (!id) {
      handlers.current.onPanel?.(null, false)
      return () => {
        gone = true
      }
    }
    loadSession(AGENT, id)
      .then((messages) => {
        if (gone) return
        const loaded: Line[] = messages.map((m) => ({
          key: `m${m.id}`,
          role: m.role === 'user' ? 'user' : 'agent',
          text: m.content,
          at: m.created_at,
          payload: (m.result?.payload as ChatPayload | undefined) ?? undefined,
        }))
        setLines((now) => (now.length ? now : loaded))
        // The newest reply that is about a run or a request decides what the left panel shows after a reload.
        const targets = loaded.filter((l) => l.role === 'agent').map((l) => panelTarget(l.payload))
        handlers.current.onPanel?.(targets.reverse().find((t) => t !== null) ?? null, false)
      })
      .catch(() => {
        if (gone) return
        sessionRef.current = null
        sessionStorage.removeItem(CHAT_KEY)
        handlers.current.onSession?.(null)
        handlers.current.onPanel?.(null, false)
      })
    return () => {
      gone = true
    }
  }, [])

  useEffect(() => {
    if (!restored) return
    setLines(
      restored.lines.map((l, i) => ({ key: `${restored.key}-${i}`, role: l.role, text: l.text, at: l.at })),
    )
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
    push({ role: 'user', text: message })
    try {
      if (!sessionRef.current) {
        sessionRef.current = await createSession(AGENT, leadRef.current)
        sessionStorage.setItem(CHAT_KEY, sessionRef.current)
        onSession?.(sessionRef.current)
      }
      for await (const item of sendMessage(AGENT, sessionRef.current, message, leadRef.current)) {
        if (item.event === 'result') {
          const payload = (item.data.payload ?? undefined) as ChatPayload | undefined
          push({ role: 'agent', text: item.data.summary, payload })
          const target = panelTarget(payload)
          if (target) onPanel?.(target, true)
        } else if (item.event === 'action') {
          const refresh = () =>
            item.data.refreshes.forEach((k) => void queryClient.invalidateQueries({ queryKey: [k] }))
          refresh()
          // A run keeps going after the reply, so look again shortly.
          if (item.data.ok) setTimeout(refresh, 4000)
          else push({ role: 'note', text: item.data.message })
        } else if (item.event === 'route_rejected' || item.event === 'paused' || item.event === 'error') {
          push({ role: 'note', text: item.data.message })
        }
      }
    } catch {
      push({ role: 'note', text: 'Something went wrong. Please try again.' })
    } finally {
      setBusy(false)
      void loadSettings(AGENT).then(setSettings)
    }
  }

  function onKey(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      void submit()
    }
  }

  function reset() {
    sessionStorage.removeItem(CHAT_KEY)
    sessionRef.current = null
    leadRef.current = newLead()
    setLines([])
    onSession?.(null)
    onReset?.()
  }

  const noKey = settings?.llm_mode === 'no_key'
  const mock = !settings || settings.llm_mode === 'mock' || noKey
  // The buttons belong to the newest reply: an older reply's buttons are no longer offered.
  const buttons = buttonsOf([...lines].reverse().find((line) => line.role === 'agent')?.payload)
  return (
    <aside className="chat" aria-label={`Chat with ${NAME}`}>
      <div className="chathead">
        <div>
          <b>Chat with {NAME}</b>
          <small className={mock ? 'tone-text-warn' : 'tone-text-ok'}>
            {!settings ? 'demo mode (mock login)' : (mock && keylessNote) || settings.llm_mode_note}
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
        {lines.length === 0 && (
          <div className="chatline chatline-agent">
            <p>{greeting}</p>
          </div>
        )}
        {lines.map((line) => (
          <div
            key={line.key}
            className={`chatline chatline-${line.role}${line.role === 'note' ? ' bad' : ''}`}
          >
            <p>{line.text}</p>
            {line.role === 'agent' && line.payload?.answer && <Answer answer={line.payload.answer} />}
            {line.role === 'agent' && line.payload?.contacts && (
              <ContactsTable table={line.payload.contacts} />
            )}
            {line.role !== 'note' && <time>{formatIST(line.at)}</time>}
          </div>
        ))}
        {busy && <div className="chatline chatline-agent mut">Working…</div>}
        {footer}
        <div ref={endRef} />
      </div>
      {buttons.length > 0 && (
        <div className="chatsuggest" role="group" aria-label="Quick answers">
          {buttons.map((s) => (
            <button
              key={s.label}
              type="button"
              className="chip"
              disabled={busy}
              onClick={() => void submit(undefined, s.send)}
            >
              {s.label}
            </button>
          ))}
        </div>
      )}
      <form className="chatform" onSubmit={submit}>
        <textarea
          className="input"
          rows={2}
          value={text}
          placeholder={`Message ${NAME}…  (Enter to send)`}
          aria-label={`Message ${NAME}`}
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
