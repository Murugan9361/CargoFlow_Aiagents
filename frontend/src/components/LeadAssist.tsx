/** Today's briefing, and quiet leads worth a follow-up. Nothing is sent until you press Send. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { gateway } from '../api/client'
import { WhatsAppLink } from './WhatsAppLink'

interface Briefing {
  ai: boolean
  leads: { id: number; name: string; phone: string; why: string; opening_line: string }[]
}
interface QuietLead {
  id: number
  name: string
  phone: string
  quiet_hours: number
  can_send: boolean
}

const base = '/api/whatsapp'
const AI_WAIT = 60_000
const PAGE = 5

function MorningBriefing() {
  const brief = useMutation({
    mutationFn: () => gateway.send<Briefing>('POST', `${base}/briefing`, undefined, AI_WAIT),
  })

  return (
    <section className="card" aria-label="Morning briefing">
      <h3>Morning briefing</h3>
      <p className="small mut">The five leads to contact first, why, and what to say.</p>
      <button type="button" className="btn" disabled={brief.isPending} onClick={() => brief.mutate()}>
        {brief.isPending ? 'Preparing…' : 'Get today’s briefing'}
      </button>
      {brief.error && (
        <div className="banner" role="alert">
          {brief.error.message}
        </div>
      )}
      {brief.data?.leads?.length === 0 && <p className="small mut">No lead needs contact now.</p>}
      <ol className="lp-list">
        {brief.data?.leads?.map((lead, i) => (
          <li key={lead.id} className="lp-lead">
            <b>
              {i + 1}. {lead.name}
            </b>{' '}
            <span className="small mut">· {lead.phone}</span>
            <p>{lead.why}</p>
            <p className="lp-ai small">Say: “{lead.opening_line}”</p>
            <WhatsAppLink phone={lead.phone} text={lead.opening_line} />
          </li>
        ))}
      </ol>
      {brief.data && !brief.data.ai && !!brief.data.leads?.length && (
        <p className="small mut">The AI was not available, so these are the standard lines.</p>
      )}
    </section>
  )
}

function Quiet({ lead }: { lead: QuietLead }) {
  const client = useQueryClient()
  const [text, setText] = useState('')
  const draft = useMutation({
    mutationFn: () =>
      gateway.send<{ text: string }>('POST', `${base}/winback/${lead.id}/draft`, undefined, AI_WAIT),
    onSuccess: (result) => setText(result.text),
  })
  const send = useMutation({
    mutationFn: () => gateway.send('POST', `${base}/winback/${lead.id}/send`, { text }),
    onSuccess: () => {
      setText('')
      return client.invalidateQueries()
    },
  })
  const error = draft.error ?? send.error

  return (
    <li className="lp-lead">
      <b>{lead.name}</b> <span className="small mut">· quiet for {lead.quiet_hours} h</span>
      <div className="stack">
        {!lead.can_send && (
          <p className="small mut">
            Over 24 hours: WhatsApp now allows only an approved template, so the agent cannot send it. You can
            still send it from your own WhatsApp.
          </p>
        )}
        {text && (
          <textarea
            className="input"
            rows={3}
            aria-label={`Message to ${lead.name}`}
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
        )}
        <div className="flowpick">
          <button type="button" className="ghost" disabled={draft.isPending} onClick={() => draft.mutate()}>
            {draft.isPending ? 'Writing…' : text ? 'Write again' : 'Write message'}
          </button>
          {text && lead.can_send && (
            <button type="button" className="btn" disabled={send.isPending} onClick={() => send.mutate()}>
              Approve and send
            </button>
          )}
          {text && <WhatsAppLink phone={lead.phone} text={text} />}
          {send.isSuccess && <span className="small">Sent.</span>}
        </div>
        {error && (
          <div className="banner" role="alert">
            {error.message}
          </div>
        )}
      </div>
    </li>
  )
}

function WinBack() {
  const [shown, setShown] = useState(PAGE)
  const quiet = useQuery({
    queryKey: ['whatsapp-winback'],
    refetchInterval: 30_000,
    queryFn: () => gateway.pending<QuietLead[]>(`${base}/winback`),
  })
  const leads = Array.isArray(quiet.data) ? quiet.data : []

  return (
    <section className="card" aria-label="Win back quiet leads">
      <h3>Win back quiet leads{quiet.data ? ` (${leads.length})` : ''}</h3>
      <p className="small mut">
        Leads partway through who have not replied for two hours. You approve every message.
      </p>
      {quiet.isError && <p className="small mut">The quiet leads could not be loaded.</p>}
      {quiet.data && leads.length === 0 && <p className="small mut">No lead has gone quiet.</p>}
      <ul className="lp-list">
        {leads.slice(0, shown).map((lead) => (
          <Quiet key={lead.id} lead={lead} />
        ))}
      </ul>
      {leads.length > shown && (
        <button type="button" className="ghost" onClick={() => setShown(shown + PAGE)}>
          Show more ({leads.length - shown} left)
        </button>
      )}
    </section>
  )
}

export function LeadAssist() {
  return (
    <>
      <MorningBriefing />
      <WinBack />
    </>
  )
}
