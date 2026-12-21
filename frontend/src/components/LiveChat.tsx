/** The chat box in the middle: pick a lead and watch the agent answer their messages. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { motion } from 'motion/react'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { gateway } from '../api/client'
import { byDay, newestFirst } from '../api/day'
import type { Progress } from './LeadProgress'

interface Message {
  id: number
  direction: 'in' | 'out'
  sender: string
  text: string
}

/** 'lead' plays the lead's side (test mode); 'me' is the owner answering by hand. */
type Who = 'lead' | 'me'

const base = '/api/whatsapp'
const SENDER: Record<string, string> = { lead: 'Lead', agent: '🤖 Auto reply', human: 'You' }

function AutoReplySwitch() {
  const client = useQueryClient()
  const settings = useQuery({
    queryKey: ['whatsapp-settings'],
    queryFn: () => gateway.pending<{ enabled: boolean }>(`${base}/settings`),
  })
  const save = useMutation({
    mutationFn: (enabled: boolean) => gateway.send('PUT', `${base}/settings`, { enabled }),
    onSuccess: () => client.invalidateQueries({ queryKey: ['whatsapp-settings'] }),
  })
  const enabled = settings.data?.enabled
  if (typeof enabled !== 'boolean') return null
  return (
    <label className="wa-auto small">
      <input
        type="checkbox"
        role="switch"
        checked={enabled}
        disabled={save.isPending}
        onChange={(e) => save.mutate(e.target.checked)}
      />
      Auto reply {enabled ? 'on' : 'off'} (all leads)
    </label>
  )
}

function Thread({ lead }: { lead: Progress }) {
  const client = useQueryClient()
  const [who, setWho] = useState<Who>('lead')
  const [text, setText] = useState('')
  const box = useRef<HTMLDivElement>(null)
  const chat = useQuery({
    queryKey: ['whatsapp-conversation', lead.id],
    refetchInterval: 3_000,
    queryFn: () => gateway.pending<{ messages?: Message[] }>(`${base}/conversations/${lead.id}`),
  })
  const messages = chat.data?.messages ?? []
  const last = messages[messages.length - 1]?.id

  // Keep the newest message in view.
  useEffect(() => {
    if (box.current) box.current.scrollTop = box.current.scrollHeight
  }, [last])

  const send = useMutation({
    mutationFn: ({ as, words }: { as: Who; words: string }) =>
      as === 'lead'
        ? gateway.send('POST', `${base}/webhook/mock`, { phone: lead.phone, text: words }, 60_000)
        : gateway.send('POST', `${base}/conversations/${lead.id}/reply`, { text: words }),
    onSuccess: () => {
      setText('')
      for (const key of [['whatsapp-conversation', lead.id], ['whatsapp-progress']])
        void client.invalidateQueries({ queryKey: key })
    },
  })

  const submit = (event: FormEvent) => {
    event.preventDefault()
    const words = text.trim()
    if (!words || send.isPending) return
    const takingOver = who === 'me' && lead.state !== 'handed_off'
    if (takingOver && !window.confirm('Reply yourself? Auto reply will stop for this lead.')) return
    send.mutate({ as: who, words })
  }

  const stopped =
    lead.state === 'opted_out'
      ? 'This lead opted out: do not contact them.'
      : lead.state === 'handed_off'
        ? 'A person has this chat, so auto reply is off for this lead.'
        : null

  return (
    <section className="card wa-thread" aria-label="Conversation">
      <header>
        <b>{lead.name ?? lead.phone}</b>
        <div className="small mut">
          {lead.phone} · {lead.label}
        </div>
      </header>
      <div className="wa-chat" ref={box}>
        {!messages.length && <p className="small mut">No messages yet.</p>}
        {messages.map((m) => (
          <motion.p
            key={m.id}
            className={`wa-msg ${m.direction}`}
            initial={{ opacity: 0, y: 12, scale: 0.96 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
          >
            <small>{SENDER[m.sender] ?? m.sender}</small>
            {m.text}
          </motion.p>
        ))}
        {send.isPending && who === 'lead' && <p className="small mut">The agent is replying…</p>}
      </div>
      {stopped && <p className="small mut">{stopped}</p>}
      <div className="wa-who" role="group" aria-label="Send as">
        {(
          [
            ['lead', 'Test as the lead'],
            ['me', 'Reply myself'],
          ] as const
        ).map(([key, label]) => (
          <button
            key={key}
            type="button"
            className="chip"
            aria-pressed={who === key}
            onClick={() => setWho(key)}
          >
            {label}
          </button>
        ))}
      </div>
      <form onSubmit={submit}>
        <input
          className="input"
          aria-label="Message"
          maxLength={4096}
          placeholder={who === 'lead' ? 'Type what the lead says…' : 'Type your reply…'}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <button type="submit" className="btn" disabled={send.isPending || !text.trim()}>
          Send
        </button>
      </form>
      {send.error && (
        <p className="small" role="alert">
          {send.error.message}
        </p>
      )}
    </section>
  )
}

export function LiveChat({ leads }: { leads: Progress[] }) {
  const [search, setSearch] = useState('')
  const [picked, setPicked] = useState<number | null>(null)
  // Hold the first chat shown, so the screen does not jump when another lead writes.
  if (picked === null && leads.length) setPicked(newestFirst(leads)[0].id)
  const words = search.trim().toLowerCase()
  const shown = leads.filter((l) => `${l.name ?? ''} ${l.phone}`.toLowerCase().includes(words))
  const current = leads.find((l) => l.id === picked)

  return (
    <div className="wa-split">
      <div className="wa-list">
        <AutoReplySwitch />
        <input
          className="input"
          type="search"
          aria-label="Find a chat"
          placeholder="Name or phone"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <div className="wa-days">
          {byDay(shown).map((group) => (
            <section key={group.title} aria-label={group.title}>
              <h4>
                {group.title} ({group.rows.length})
              </h4>
              <ul>
                {group.rows.map((lead) => (
                  <li key={lead.id}>
                    <button
                      type="button"
                      className={lead.id === picked ? 'on' : ''}
                      onClick={() => setPicked(lead.id)}
                    >
                      <b>{lead.name ?? lead.phone}</b>
                      <div className="small mut">
                        {lead.label} · {group.stamp(lead.updated_at)}
                      </div>
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          ))}
          {!shown.length && <p className="small mut">No chats here.</p>}
        </div>
      </div>
      {current && <Thread key={current.id} lead={current} />}
    </div>
  )
}
