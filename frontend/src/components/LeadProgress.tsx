/** Each lead's way through the WhatsApp Agent. The ticks come from stored data, not from clicks. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { gateway } from '../api/client'
import { sourceName } from '../api/leadInputs'
import { useLeadFilter } from '../api/leadFilter'
import { WhatsAppLink } from './WhatsAppLink'
import { ALL_LEADS, filterLeads, type WhatsAppConversation } from '../api/whatsapp'

type Step = 'done' | 'now' | 'skipped' | 'todo'

export interface Progress extends WhatsAppConversation {
  sources: string[]
  steps: Step[]
  destination: 'calling' | 'handoff' | null
  note: string | null
  label: string
  need: string | null
  budget: string | null
  timeline: string | null
  consent: boolean | null
  followup_consent: boolean | null
  interest: 'high' | 'medium' | 'low' | null
  summary: string | null
  next_step: string | null
}

const HEAT = { high: 'Hot lead', medium: 'Warm lead', low: 'Cold lead' }
const yesNo = (value: boolean | null) => (value === null ? 'Not asked' : value ? 'Yes' : 'No')

const STAGES = [
  'Input received',
  'Input analysed',
  'Contact lead',
  'Greeting sent',
  'Follow-up',
  'Calling / Handoff',
]
const STEP_WORDS: Record<Step, string> = {
  done: 'done',
  now: 'in progress',
  skipped: 'not needed',
  todo: 'not yet',
}
const OUTPUTS = [
  ['calling', 'Calling Agent'],
  ['handoff', 'Handoff Agent'],
] as const
const PAGE = 5

function tone(lead: Progress): string {
  if (['declined', 'opted_out', 'new'].includes(lead.state) && !lead.destination) return 'grey'
  if (lead.steps[5] === 'done') return lead.destination === 'handoff' ? 'navy' : ''
  return 'amber'
}

function mark(step: Step, index: number): string | number {
  return step === 'done' ? '✓' : step === 'now' ? '…' : step === 'skipped' ? '–' : index + 1
}

/** Buttons to pass a lead on yourself. Calling needs the lead's agreement. */
function PassButtons({ lead }: { lead: Progress }) {
  const client = useQueryClient()
  const pass = useMutation({
    mutationFn: (to: 'calling' | 'handoff') =>
      gateway.send('POST', `/api/whatsapp/conversations/${lead.id}/pass`, {
        to,
        confirmed: to === 'calling',
      }),
    onSuccess: () => client.invalidateQueries({ queryKey: ['whatsapp-progress'] }),
  })
  const who = lead.name ?? lead.phone
  const go = (to: 'calling' | 'handoff') => {
    const question =
      to === 'calling'
        ? `Did ${who} agree to a phone call? Press OK only if they did.`
        : `Pass ${who} to a salesperson? The agent will stop replying to them.`
    if (window.confirm(question)) pass.mutate(to)
  }

  if (lead.state === 'opted_out') return <p className="small mut">Opted out: do not contact.</p>
  return (
    <div className="lp-pass">
      {OUTPUTS.map(([key, title]) => (
        <button
          key={key}
          type="button"
          className="ghost"
          disabled={pass.isPending || lead.destination === key}
          onClick={() => go(key)}
        >
          {lead.destination === key ? `Passed to ${title}` : `Pass to ${title}`}
        </button>
      ))}
      {pass.error && (
        <span className="small" role="alert">
          {pass.error.message}
        </span>
      )}
    </div>
  )
}

/** The AI writes a message; the owner edits it and sends it from their own WhatsApp. */
function MessageMyself({ lead }: { lead: Progress }) {
  const [text, setText] = useState('')
  const draft = useMutation({
    mutationFn: () =>
      gateway.send<{ text: string }>(
        'POST',
        `/api/whatsapp/conversations/${lead.id}/message-draft`,
        undefined,
        60_000,
      ),
    onSuccess: (result) => setText(result.text),
  })

  // No button for someone who must not be messaged.
  if (lead.state === 'opted_out' || lead.consent === false) return null
  return (
    <div className="lp-pass">
      {text && (
        <textarea
          className="input"
          rows={3}
          aria-label={`WhatsApp message to ${lead.name ?? lead.phone}`}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
      )}
      <button type="button" className="ghost" disabled={draft.isPending} onClick={() => draft.mutate()}>
        {draft.isPending ? 'Writing…' : text ? 'Write again' : 'Write WhatsApp message'}
      </button>
      {text && <WhatsAppLink phone={lead.phone} text={text} />}
      {draft.error && (
        <span className="small" role="alert">
          {draft.error.message}
        </span>
      )}
    </div>
  )
}

export function LeadProgress() {
  const [filter, set] = useLeadFilter()
  const [shown, setShown] = useState(PAGE)
  const query = useQuery({
    queryKey: ['whatsapp-progress'],
    refetchInterval: 5_000,
    queryFn: () => gateway.pending<Progress[]>('/api/whatsapp/progress'),
  })
  const matching = filterLeads(query.data ?? [], filter) as Progress[]
  const filtered = filter.status !== 'all' || filter.language !== 'any' || !!filter.search?.trim()

  return (
    <section className="card" aria-label="Lead progress">
      <h3>Lead progress{query.data ? ` (${matching.length})` : ''}</h3>
      <div className="flowpick">
        <input
          className="input"
          type="search"
          aria-label="Find a lead"
          placeholder="Find a lead by name or phone"
          value={filter.search ?? ''}
          onChange={(e) => {
            setShown(PAGE)
            set({ search: e.target.value })
          }}
        />
        {filtered && (
          <button type="button" className="chip" onClick={() => set(ALL_LEADS)}>
            Show all leads
          </button>
        )}
      </div>
      {query.isError && <p className="small mut">The lead progress could not be loaded.</p>}
      {query.data && matching.length === 0 && (
        <p className="small mut">{filtered ? 'No leads match this filter.' : 'No leads yet.'}</p>
      )}
      <ul className="lp-list">
        {matching.slice(0, shown).map((lead) => (
          <li key={lead.id} className="lp-lead">
            <div className="lp-head">
              <div>
                <b>{lead.name ?? lead.phone}</b>{' '}
                <span className="small mut">
                  · {lead.sources.map(sourceName).join(' + ') || 'Direct message'}
                </span>
              </div>
              <div className="lp-tags">
                {lead.interest && <span className={`lp-pill ${lead.interest}`}>{HEAT[lead.interest]}</span>}
                <span className={`lp-pill ${tone(lead)}`}>{lead.label}</span>
              </div>
            </div>
            <ol className="lp-steps">
              {lead.steps.map((step, i) => (
                <li
                  key={STAGES[i]}
                  className={`lp-step ${step}`}
                  aria-label={`${STAGES[i]}: ${STEP_WORDS[step]}`}
                >
                  <span className="lp-dot" aria-hidden="true">
                    {mark(step, i)}
                  </span>
                  {STAGES[i]}
                </li>
              ))}
            </ol>
            <dl className="lp-facts">
              {[
                ['Needs', lead.need ?? '—'],
                ['Budget', lead.budget ?? '—'],
                ['Timeline', lead.timeline ?? '—'],
                ['WhatsApp consent', yesNo(lead.consent)],
                ['Follow-up consent', yesNo(lead.followup_consent)],
              ].map(([term, value]) => (
                <div key={term}>
                  <dt className="small mut">{term}</dt>
                  <dd>{value}</dd>
                </div>
              ))}
            </dl>
            {(lead.summary || lead.next_step) && (
              <div className="lp-ai small">
                {lead.summary && (
                  <p>
                    <b>AI summary:</b> {lead.summary}
                  </p>
                )}
                {lead.next_step && (
                  <p>
                    <b>Suggested next step:</b> {lead.next_step}
                  </p>
                )}
              </div>
            )}
            <div className="lp-outputs">
              {OUTPUTS.map(([key, title]) => (
                <div key={key} className={`lp-out ${lead.destination === key ? 'on' : ''}`}>
                  <b>{title}</b>
                  <div className="small mut">{lead.destination === key ? lead.note : 'Not sent'}</div>
                </div>
              ))}
            </div>
            <MessageMyself lead={lead} />
            <PassButtons lead={lead} />
          </li>
        ))}
      </ul>
      {matching.length > shown && (
        <button type="button" className="ghost" onClick={() => setShown(shown + PAGE)}>
          Show more leads ({matching.length - shown} left)
        </button>
      )}
    </section>
  )
}
