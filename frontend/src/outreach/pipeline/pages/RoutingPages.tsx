import { useEffect, useState } from 'react'
import { Empty } from '../../../components/States'
import { useData } from '../DataContext'
import { CUSTOMER_TONE, dash, findLead } from '../model'
import { Chip, Facts, PageIntro } from '../ui'

export function HandoffPage() {
  const data = useData()
  const viewed = (id: number) => data.viewed.find((v) => v.leadId === id)
  return (
    <div className="stack">
      <PageIntro
        title="Handoff"
        description="Interested customers (and upset ones, at once) go to the Handoff Agent, which writes a one-page brief and assigns a salesperson."
      />
      <div className="ob-note">Salesperson calls within 15 minutes in business hours</div>
      {data.handoff.length === 0 ? (
        <Empty>
          No interested customer yet. A reply that asks about price, a demo, a contract or a person lands
          here; you can also hand off a lead from the Leads tab or the chat.
        </Empty>
      ) : (
        <div className="ob-cards">
          {data.handoff.map((b) => {
            const l = findLead(data, b.leadId)
            const said = viewed(b.leadId)?.snippet ?? b.said
            return (
              <section key={b.leadId} className="card stack">
                <h3>
                  {dash(l?.name ?? l?.organisation)}
                  <Countdown dueAt={b.dueAt} />
                </h3>
                {b.upset && (
                  <div className="ob-note ob-note-bad" role="status">
                    Upset customer: every automatic message has stopped. Call now.
                  </div>
                )}
                <p className="small mut">
                  {[l?.designation, l?.organisation].filter(Boolean).join(', ') || '-'}
                </p>
                <Facts
                  rows={[
                    { label: 'Who they are', value: b.who },
                    {
                      label: 'What they said',
                      value: <span className="ob-quote">“{said}”</span>,
                    },
                    { label: 'Suggested next step', value: b.nextStep },
                    { label: 'Phone', value: dash(l?.phone) },
                    {
                      label: 'Assigned salesperson',
                      value: <b>{b.salesperson ?? 'Not assigned yet'}</b>,
                    },
                  ]}
                />
                <div className="pills">
                  <Chip tone="green">{`Handoff: ${dash(b.status)}`}</Chip>
                  {l?.customer && <Chip tone={CUSTOMER_TONE[l.customer]}>{l.customer}</Chip>}
                </div>
              </section>
            )
          })}
        </div>
      )}
    </div>
  )
}

const callBy = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Asia/Kolkata',
  weekday: 'short',
  hour: 'numeric',
  minute: '2-digit',
})

/** Counts down to the end of the 15-minute business-hours call window. */
function Countdown({ dueAt }: { dueAt: number | null }) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [])
  if (dueAt === null) return <span className="os-chip os-grey">No call window</span>
  const left = Math.max(0, Math.round((dueAt - now) / 1000))
  if (left <= 0) return <span className="os-chip os-red">Call overdue</span>
  const mm = Math.floor(left / 60)
  const ss = String(left % 60).padStart(2, '0')
  // Outside business hours the window starts at the next opening: show when, not a long countdown.
  const label = mm >= 60 ? `Call by ${callBy.format(dueAt)} IST` : `Call in ${mm}:${ss}`
  return (
    <span className="os-chip os-amber" aria-label={`Call due in ${mm} minutes ${ss} seconds`}>
      {label}
    </span>
  )
}

export function WhatsAppPage() {
  const data = useData()
  const viewed = (id: number) => data.viewed.find((v) => v.leadId === id)
  return (
    <div className="stack">
      <PageIntro
        title="WhatsApp"
        description="Little ok customers (questions, unsure, or a click only) go to the WhatsApp Agent. It says it is CargoFlow's AI assistant, shares the brochure and asks 3 questions. If they show real interest, it hands over to the Handoff Agent."
      />
      <div className="ob-note">
        WhatsApp starts only where the lead shared a number and agreed to be contacted on WhatsApp.
      </div>
      {data.whatsapp.length === 0 ? (
        <Empty>No Little ok customer right now. Questions, unsure replies and clicks land here.</Empty>
      ) : (
        <div className="ob-cards">
          {data.whatsapp.map((w) => {
            const l = findLead(data, w.leadId)
            const reply = viewed(w.leadId)?.snippet
            return (
              <section key={w.leadId} className="card stack">
                <h3>
                  {dash(l?.name ?? l?.organisation)}
                  {w.eligible ? <Chip tone="blue">WhatsApp Agent</Chip> : <Chip tone="grey">Email only</Chip>}
                </h3>
                <p className="small mut">
                  {[l?.designation, l?.organisation].filter(Boolean).join(', ') || '-'} ·{' '}
                  {w.phone ?? 'No number'} · WhatsApp agreed: {l?.whatsappOk ? 'yes' : 'no'}
                </p>
                {reply && (
                  <p className="small">
                    Email reply: <span className="ob-quote">“{reply}”</span>
                  </p>
                )}
                {w.eligible ? (
                  <div
                    className="os-chat"
                    aria-label={`WhatsApp preview with ${dash(l?.name ?? l?.organisation)}`}
                  >
                    {w.messages.map((m) => (
                      <div key={m.time + m.from} className={`os-bubble os-bubble-${m.from}`}>
                        <span className="small os-bubble-from">
                          {m.from === 'assistant' ? 'CargoFlow AI assistant' : dash(l?.name)}
                        </span>
                        {m.attachment && <span className="os-attach">📄 {m.attachment}</span>}
                        <p>{m.text}</p>
                        <span className="small mut os-bubble-time">{m.time}</span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <div className="ob-note">
                    Email only: {w.reason ?? 'no number or no WhatsApp consent'}. Answer their questions by
                    email instead.
                  </div>
                )}
                <Chip tone="amber">{dash(w.status)}</Chip>
              </section>
            )
          })}
        </div>
      )}
    </div>
  )
}
