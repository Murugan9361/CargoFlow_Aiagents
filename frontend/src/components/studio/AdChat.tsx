/** The Ad Agent's chat: the same panel as every other agent's, asking what it needs before the ad is built. */
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { useMockMode } from '../../api/ads'
import { useStudioAction, type ChatAnswer, type Language } from '../../api/studio'
import { loadSettings, type AgentSettingsView } from '../../chat/api'
import { uid } from '../../lib/id'
import { formatIST } from '../../lib/time'
import { useInstagramPopup } from './useInstagramPopup'

interface Line {
  key: string
  role: 'user' | 'agent'
  text: string
  at: string
  choices?: { label: string; pick: () => void }[]
}

const LANGUAGE_CHOICES: { label: string; languages: Language[] }[] = [
  { label: 'English', languages: ['english'] },
  { label: 'Tamil', languages: ['tamil'] },
  { label: 'Hindi', languages: ['hindi'] },
  { label: 'All three', languages: ['english', 'tamil', 'hindi'] },
]

const NAMED: [Language, RegExp][] = [
  ['english', /english|ஆங்கில|अंग्रेज/i],
  ['tamil', /tamil|தமிழ்|तमिल/i],
  ['hindi', /hindi|இந்தி|हिंदी|हिन्दी/i],
]

export function AdChat({
  adId,
  mockLabel,
  note,
  approval,
  onSend,
  onAnswer,
  onFail,
  onReset,
}: {
  adId: number | null
  mockLabel: string
  /** Status from the page, for example that the ad is ready. */
  note: string | null
  /** The ad waiting for a decision. */
  approval: ReactNode
  onSend: (languages: Language[] | undefined) => void
  onAnswer: (answer: ChatAnswer) => void
  onFail: () => void
  onReset: () => void
}) {
  const [lines, setLines] = useState<Line[]>([])
  const [text, setText] = useState('')
  const [settings, setSettings] = useState<AgentSettingsView | null>(null)
  const [target] = useState(() => document.querySelector('.app'))
  const slots = useRef<Record<string, unknown>>({})
  /** The ad this chat made last; details remembered for it do not carry over to another one. */
  const made = useRef<number | null>(null)
  const endRef = useRef<HTMLDivElement>(null)
  const chat = useStudioAction<ChatAnswer>()
  const busy = chat.isPending
  const demo = useMockMode() // the demo login connects nothing
  const instagram = useInstagramPopup({
    enabled: !demo,
    onConnected: (account) => push('agent', `Connected: ${account.name}`),
    onFailed: (message) => push('agent', message),
  })
  const igStatus = instagram.status.data
  const igAccount = igStatus?.connected ? igStatus.account : null

  useEffect(() => {
    void loadSettings('ad').then(setSettings)
  }, [])
  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: 'end' })
  }, [lines, note])

  const mock = !settings || settings.llm_mode === 'mock'
  const push = (role: Line['role'], body: string, choices?: Line['choices']) =>
    setLines((all) => [...all, { key: uid(), role, text: body, at: new Date().toISOString(), choices }])

  const build = (message: string) => {
    onSend(slots.current.languages as Language[] | undefined)
    chat.mutate(
      { path: '/chat', body: { message, ad_id: adId, slots: slots.current } },
      {
        onSuccess: (answer) => {
          slots.current = answer.slots
          if (answer.ad) made.current = answer.ad.ad_id
          push(
            'agent',
            answer.reply,
            answer.question?.choices.map((c) => ({
              label: c.label,
              pick: () => {
                push('user', c.label)
                slots.current = { ...slots.current, [answer.question!.key]: c.value }
                build(c.label)
              },
            })),
          )
          onAnswer(answer)
        },
        onError: (error) => {
          push('agent', error.message)
          onFail()
        },
      },
    )
  }

  function submit(e?: FormEvent) {
    e?.preventDefault()
    const message = text.trim()
    if (!message || busy) return
    setText('')
    push('user', message)
    if (adId !== null && adId !== made.current) slots.current = {}
    const named = NAMED.filter(([, words]) => words.test(message)).map(([language]) => language)
    if (named.length) slots.current = { ...slots.current, languages: named }
    // A new ad needs its language first; a change to an ad keeps the one it has.
    if (adId === null && !slots.current.languages) {
      push(
        'agent',
        `Which language do you want the ad in?${mock ? ` [${mockLabel}]` : ''}`,
        LANGUAGE_CHOICES.map((choice) => ({
          label: choice.label,
          pick: () => {
            push('user', choice.label)
            slots.current = { ...slots.current, languages: choice.languages }
            build(message)
          },
        })),
      )
      return
    }
    build(message)
  }

  function onKey(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      submit()
    }
  }

  function reset() {
    slots.current = {}
    made.current = null
    setLines([])
    onReset()
  }

  const panel = (
    <aside className="chat" aria-label="Chat with Ad Agent">
      <div className="chathead">
        <div>
          <b>Chat with Ad Agent</b>
          <small className={mock ? 'tone-text-warn' : 'tone-text-ok'}>
            {settings ? settings.llm_mode_note : 'demo mode (mock login)'}
          </small>
        </div>
        <button type="button" className="chip" onClick={reset} disabled={busy}>
          New chat
        </button>
      </div>
      {!demo && (
        <div className="chatconnect" role="group" aria-label="Instagram">
          {igAccount && !instagram.waiting && <span className="small">Instagram: {igAccount.name}</span>}
          <button
            type="button"
            className="chip"
            onClick={instagram.logIn}
            disabled={!igStatus?.configured || instagram.starting || instagram.waiting}
          >
            {instagram.waiting ? 'Waiting for the login…' : igAccount ? 'Connect again' : 'Connect Instagram'}
          </button>
          {instagram.waiting && (
            <button type="button" className="chip" onClick={instagram.cancel}>
              Cancel
            </button>
          )}
          {igStatus && !igStatus.configured && (
            <small className="mut">Add {igStatus.missing.join(' and ')} to infra/.env first.</small>
          )}
        </div>
      )}
      <div className="chatlog" role="log" aria-live="polite">
        {lines.length === 0 && (
          <p className="mut chatempty">
            Tell Ad Agent what to advertise. It asks for anything it needs, then builds the ad on the left.
          </p>
        )}
        {lines.map((line, i) => (
          <div key={line.key} className={`chatline chatline-${line.role}`}>
            <p>{line.text}</p>
            {line.choices && i === lines.length - 1 && (
              <div className="pills">
                {line.choices.map((c) => (
                  <button key={c.label} type="button" className="chip" onClick={c.pick}>
                    {c.label}
                  </button>
                ))}
              </div>
            )}
            <time>{formatIST(line.at)}</time>
          </div>
        ))}
        {busy && <div className="chatline chatline-agent mut">Working…</div>}
        {note && <div className="chatline chatline-agent">{note}</div>}
        {approval}
        <div ref={endRef} />
      </div>
      <form className="chatform" onSubmit={submit}>
        <textarea
          className="input"
          rows={2}
          value={text}
          placeholder="Message Ad Agent…  (Enter to send)"
          aria-label="Message Ad Agent"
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
  return target ? createPortal(panel, target) : panel
}
