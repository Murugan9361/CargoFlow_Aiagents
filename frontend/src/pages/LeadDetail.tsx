import { useState, type ReactNode } from 'react'
import { Link, useParams } from 'react-router'
import { useLead } from '../api/queries'
import { STAGES, type Channel, type Lead } from '../api/types'
import { PageHead } from '../components/PageHead'
import { ScoreBreakdown } from '../components/ScoreBreakdown'
import { Segmented } from '../components/Segmented'
import { Empty, ErrorState, Loading } from '../components/States'
import { formatIST } from '../lib/time'

const CHANNELS = [
  { value: 'whatsapp', label: 'WhatsApp' },
  { value: 'email', label: 'Email' },
  { value: 'call', label: 'Call' },
] as const

function Conversation({ lead }: { lead: Lead }) {
  const first = CHANNELS.find((c) => lead.conversations[c.value].length > 0)?.value ?? 'whatsapp'
  const [channel, setChannel] = useState<Channel>(first)
  const messages = lead.conversations[channel]
  return (
    <section className="card">
      <h3>AI conversation</h3>
      <Segmented label="Conversation channel" options={CHANNELS} value={channel} onChange={setChannel} />
      <div className="chat">
        {messages.map((m, i) => (
          <div key={i} className={m.from === 'agent' ? 'msg agent' : 'msg'}>
            <small>
              {m.from === 'agent' ? 'CargoFlow AI assistant' : lead.contact.name} · {formatIST(m.at)}
            </small>
            {m.text}
          </div>
        ))}
        {!messages.length && <span className="mut small">No messages on this channel yet.</span>}
      </div>
      {channel === 'call' && (
        <div className="recording">
          <button className="ghost" disabled aria-label="Play call recording">
            ▶
          </button>
          <div className="bar" aria-hidden="true" />
          <span className="small mut">Call recording will play here</span>
        </div>
      )}
    </section>
  )
}

const Fact = ({ term, children }: { term: string; children: ReactNode }) => (
  <div>
    <dt>{term}</dt>
    <dd>{children}</dd>
  </div>
)

export function LeadDetail() {
  const { id = '' } = useParams()
  const query = useLead(id)
  const lead = query.data
  return (
    <>
      <Link className="back" to="/leads">
        ← All leads
      </Link>
      {query.isPending ? (
        <Loading />
      ) : query.isError ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : !lead ? (
        <Empty>This lead doesn’t exist or has been deleted.</Empty>
      ) : (
        <>
          <PageHead title={lead.company} subtitle={`${lead.type} · ${lead.city}`} />
          <div className="detail">
            <div className="stack">
              <section className="card">
                <h3>Lead score</h3>
                <ScoreBreakdown score={lead.score} />
              </section>
              <Conversation key={lead.id} lead={lead} />
              <section className="card">
                <h3>Timeline of touches</h3>
                {lead.timeline.length ? (
                  <ul className="log">
                    {lead.timeline.map((t, i) => (
                      <li key={i}>
                        {t.text}
                        <small>
                          {t.agent} · {formatIST(t.at)}
                        </small>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <Empty>No touches yet.</Empty>
                )}
              </section>
            </div>
            <aside className="stack">
              <section className="card">
                <h3>Company and contact</h3>
                <dl className="facts">
                  <Fact term="Company">{lead.company}</Fact>
                  <Fact term="Contact">
                    {lead.contact.name}, {lead.contact.role}
                  </Fact>
                  <Fact term="Phone">{lead.contact.phone}</Fact>
                  <Fact term="Email">{lead.contact.email}</Fact>
                  <Fact term="Language">{lead.language}</Fact>
                  <Fact term="Stage">
                    {STAGES.find((s) => s.id === lead.stage)?.label}
                    {lead.movedManually && (
                      <>
                        {' '}
                        <span className="pill warn">Moved manually</span>
                      </>
                    )}
                  </Fact>
                  <Fact term="Pricing">Handoff to salesperson</Fact>
                </dl>
              </section>
              <section className="card">
                <h3>Pains</h3>
                <div className="stack">
                  {lead.pains.map((p) => (
                    <span className="small" key={p}>
                      {p}
                    </span>
                  ))}
                </div>
              </section>
              <section className="card">
                <h3>Consent</h3>
                {lead.consent.status === 'opted_in' ? (
                  <dl className="facts">
                    <Fact term="Status">
                      <span className="st tone-ok">Opted in</span>
                    </Fact>
                    <Fact term="Channel">{lead.consent.channel}</Fact>
                    <Fact term="How">{lead.consent.how}</Fact>
                    {lead.consent.at && <Fact term="When">{formatIST(lead.consent.at)}</Fact>}
                  </dl>
                ) : (
                  <span className="st tone-warn">No consent recorded</span>
                )}
              </section>
              <section className="card">
                <h3>Assigned salesperson</h3>
                {lead.owner ? <b>{lead.owner}</b> : <span className="mut">Not assigned yet</span>}
              </section>
            </aside>
          </div>
        </>
      )}
    </>
  )
}
