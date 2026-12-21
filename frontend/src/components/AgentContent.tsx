/** What the WhatsApp Agent is allowed to say: the approved first message and FAQs. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { gateway } from '../api/client'

interface Faq {
  id: number
  question: string
  answer: string
  approved: boolean
}
interface Faqs {
  faqs: Faq[]
  unanswered: string[]
}
interface FirstMessage {
  language: 'en' | 'ta'
  text: string
  custom: boolean
}

const base = '/api/whatsapp'
const NAMES = { en: 'English', ta: 'Tamil' }

function useSave() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({
      method,
      path,
      body,
    }: {
      method: 'POST' | 'PUT' | 'DELETE'
      path: string
      body?: object
    }) => gateway.send<unknown>(method, base + path, body),
    onSuccess: () => client.invalidateQueries({ queryKey: ['whatsapp-content'] }),
  })
}

function Greeting({ message }: { message: FirstMessage }) {
  const save = useSave()
  const [text, setText] = useState(message.text)
  const put = (value: string) =>
    save.mutate(
      { method: 'PUT', path: `/first-message/${message.language}`, body: { text: value } },
      { onSuccess: (saved) => setText((saved as FirstMessage).text) },
    )

  return (
    <div className="stack">
      <label className="field">
        {NAMES[message.language]} {message.custom ? '· your approved text' : '· built-in text'}
        <textarea className="input" rows={3} value={text} onChange={(e) => setText(e.target.value)} />
      </label>
      <div className="flowpick">
        <button type="button" className="btn" disabled={save.isPending} onClick={() => put(text)}>
          Approve {NAMES[message.language]} message
        </button>
        {message.custom && (
          <button type="button" className="ghost" onClick={() => put('')}>
            Use built-in {NAMES[message.language]}
          </button>
        )}
      </div>
      {save.error && (
        <div className="banner" role="alert">
          {save.error.message}
        </div>
      )}
    </div>
  )
}

export function AgentContent() {
  const faqs = useQuery({
    queryKey: ['whatsapp-content', 'faqs'],
    refetchInterval: 15_000,
    queryFn: () => gateway.pending<Faqs>(`${base}/faqs`),
  })
  const greetings = useQuery({
    queryKey: ['whatsapp-content', 'first-message'],
    queryFn: () => gateway.pending<FirstMessage[]>(`${base}/first-message`),
  })
  const save = useSave()
  const [question, setQuestion] = useState('')
  const [answer, setAnswer] = useState('')

  const add = (e: FormEvent) => {
    e.preventDefault()
    save.mutate(
      { method: 'POST', path: '/faqs', body: { question, answer } },
      {
        onSuccess: () => {
          setQuestion('')
          setAnswer('')
        },
      },
    )
  }

  return (
    <>
      <section className="card" aria-label="Approved FAQs">
        <h3>Approved FAQs</h3>
        <p className="small mut">The agent answers product questions from approved entries only.</p>
        {faqs.isError && <p className="small mut">The FAQs could not be loaded.</p>}
        {!!faqs.data?.unanswered?.length && (
          <div className="stack">
            <b className="small">Questions the AI could not answer (click to write an answer)</b>
            <div className="flowpick">
              {faqs.data.unanswered.map((q) => (
                <button key={q} type="button" className="chip" onClick={() => setQuestion(q)}>
                  {q}
                </button>
              ))}
            </div>
          </div>
        )}
        <ul className="lp-list">
          {faqs.data?.faqs?.map((faq) => (
            <li key={faq.id} className="lp-lead">
              <b>{faq.question}</b>
              <p>{faq.answer}</p>
              <div className="flowpick">
                <span className={`lp-pill ${faq.approved ? '' : 'amber'}`}>
                  {faq.approved ? 'Approved' : 'Draft'}
                </span>
                <button
                  type="button"
                  className="ghost"
                  onClick={() =>
                    save.mutate({
                      method: 'PUT',
                      path: `/faqs/${faq.id}`,
                      body: { ...faq, approved: !faq.approved },
                    })
                  }
                >
                  {faq.approved ? 'Withdraw approval' : 'Approve'}
                </button>
                <button
                  type="button"
                  className="ghost"
                  onClick={() => save.mutate({ method: 'DELETE', path: `/faqs/${faq.id}` })}
                >
                  Delete
                </button>
              </div>
            </li>
          ))}
        </ul>
        <form className="stack" onSubmit={add}>
          <label className="field">
            Question
            <input
              className="input"
              required
              minLength={3}
              maxLength={500}
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
            />
          </label>
          <label className="field">
            Answer (no prices)
            <textarea
              className="input"
              required
              minLength={2}
              maxLength={1500}
              rows={3}
              value={answer}
              onChange={(e) => setAnswer(e.target.value)}
            />
          </label>
          <button className="btn" disabled={save.isPending}>
            Save as draft
          </button>
          {save.error && (
            <div className="banner" role="alert">
              {save.error.message}
            </div>
          )}
        </form>
      </section>
      <section className="card" aria-label="First message">
        <h3>First message</h3>
        <p className="small mut">
          Sent to a new lead from the Ad or Outreach agent who gave consent. {'{name}'} becomes their first
          name. It must mention STOP.
        </p>
        <div className="stack">
          {Array.isArray(greetings.data) &&
            greetings.data.map((g) => <Greeting key={g.language} message={g} />)}
        </div>
      </section>
    </>
  )
}
