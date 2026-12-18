import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useWhatsAppChat } from '../api/whatsappChat'
import { Segmented } from './Segmented'

type Role = 'lead' | 'person'
const ROLES = [
  { value: 'lead', label: 'Type as lead' },
  { value: 'person', label: 'Reply as salesperson' },
] as const

const SENDERS: Record<string, string> = {
  lead: 'Lead',
  agent: 'Agent',
  followup: 'Agent (follow-up)',
  human: 'Salesperson',
}

/** A made-up number, outside the range the sample data uses. */
const newTestPhone = () => `91900001${String(Math.floor(Math.random() * 10_000)).padStart(4, '0')}`

export function WhatsAppChat() {
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [phone, setPhone] = useState(newTestPhone)
  const [role, setRole] = useState<Role>('lead')
  const [text, setText] = useState('')
  const { list, chat, send } = useWhatsAppChat(selectedId)
  const box = useRef<HTMLDivElement>(null)
  const current = selectedId === null ? undefined : chat.data
  const messages = current?.messages ?? []
  const asPerson = role === 'person' && selectedId !== null
  // A saved chat must have loaded before we know whose number to write from.
  const ready = !!text.trim() && !send.isPending && (selectedId === null || !!current)

  useEffect(() => {
    if (box.current) box.current.scrollTop = box.current.scrollHeight
  }, [messages.length])

  const open = (id: number | null) => {
    send.reset()
    setSelectedId(id)
    if (id === null) {
      setPhone(newTestPhone())
      setRole('lead')
    }
  }

  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (!ready) return
    const value = text.trim()
    send.mutate(
      asPerson
        ? { conversationId: selectedId, text: value }
        : { phone: current?.phone ?? phone, text: value },
      {
        onSuccess: (conversation) => {
          setSelectedId(conversation.id)
          setText('')
        },
      },
    )
  }

  const error = send.error ?? chat.error ?? list.error

  return (
    <section className="card">
      <h3>Chat</h3>
      <div className="stack">
        <label className="field">
          Conversation
          <select
            className="input"
            value={selectedId ?? ''}
            onChange={(e) => open(e.target.value ? Number(e.target.value) : null)}
          >
            <option value="">New test lead</option>
            {list.data?.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name ?? c.phone} · {c.state.replaceAll('_', ' ')}
              </option>
            ))}
          </select>
        </label>
        <div className="wachat" ref={box} role="log" aria-label="Messages">
          {messages.length === 0 && <p className="small mut">Type “Hi” to start a conversation.</p>}
          {messages.map((m) => (
            <div key={m.id} className={`wamsg ${m.direction === 'in' ? 'in' : 'out'}`}>
              <small>{SENDERS[m.sender] ?? m.sender}</small>
              {m.text}
            </div>
          ))}
        </div>
        {selectedId !== null && (
          <Segmented label="Who is typing" options={ROLES} value={role} onChange={setRole} />
        )}
        <form className="waform" onSubmit={submit}>
          <input
            className="input"
            aria-label="Message"
            placeholder={asPerson ? 'Reply to the lead' : 'Message from the lead'}
            maxLength={4096}
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
          <button className="btn" disabled={!ready}>
            {send.isPending ? 'Sending…' : 'Send'}
          </button>
        </form>
        {error && (
          <div className="banner" role="alert">
            {error.message}
          </div>
        )}
        <p className="small mut">
          {asPerson
            ? 'A salesperson reply takes over the chat: the agent stops answering this lead.'
            : 'Typing as a lead works only in mock mode. No real WhatsApp message is sent.'}
        </p>
      </div>
    </section>
  )
}
