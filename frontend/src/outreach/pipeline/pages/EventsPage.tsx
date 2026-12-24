import { useState } from 'react'
import { Empty } from '../../../components/States'
import { useAction, useData, useOutreach, type PipelineTab } from '../DataContext'
import { liveApi } from '../live'
import { CLASS_TONE, EVENT_TONE, classify, counts, dash, findLead, type EventClass } from '../model'
import { ActionNote, Chip, LiveButton, PageIntro, Select } from '../ui'

const CLASSES: readonly EventClass[] = ['No reply yet', 'Bounce', 'Reply/Click/Demo', 'Logged', 'Refused']

export function EventsPage() {
  const data = useData()
  const { actor, go } = useOutreach()
  const action = useAction()
  const c = counts(data)
  const [cls, setCls] = useState<EventClass | 'all'>('all')
  const rows = data.events.filter((e) => cls === 'all' || classify(data, e) === cls)
  const a = data.automation

  const summary: {
    label: EventClass
    count: number
    tab: PipelineTab
    tabLabel: string
  }[] = [
    {
      label: 'No reply yet',
      count: c.noReply,
      tab: 'no-reply',
      tabLabel: 'No Reply',
    },
    { label: 'Bounce', count: c.bounced, tab: 'bounced', tabLabel: 'Bounced' },
    { label: 'Reply/Click/Demo', count: c.handoff, tab: 'handoff', tabLabel: 'Handoff (Interested)' },
    { label: 'Reply/Click/Demo', count: c.whatsapp, tab: 'whatsapp', tabLabel: 'WhatsApp (Little ok)' },
    { label: 'Reply/Click/Demo', count: c.viewed, tab: 'viewed', tabLabel: 'Viewed (Not interested)' },
  ]

  return (
    <div className="stack">
      <PageIntro
        title="Events"
        description="Every event after sending is classified first, then the lead moves to the matching tab."
      >
        <LiveButton
          ghost
          label="Check mailbox now"
          title="Read the mailbox now?"
          detail="Unread replies, bounces and auto-replies to outreach emails are read over IMAP and recorded. Other mail is left unread."
          busy={action.busy}
          disabled={!a.imapConfigured}
          onConfirm={() =>
            void action.run(
              () => liveApi.pollMailbox(actor),
              (r) => `Mailbox read: ${r.result}.`,
            )
          }
        />
      </PageIntro>
      <p className="small mut">
        {a.imapConfigured
          ? `Mailbox (IMAP) last read ${dash(a.imapLastPoll)}: ${dash(a.imapLastResult)}.`
          : 'The mailbox reader is off: set IMAP_HOST, IMAP_USERNAME and IMAP_PASSWORD to record replies and bounces automatically.'}{' '}
        {a.trackingEnabled
          ? 'Click tracking is on.'
          : 'Click tracking is off (set OUTREACH_TRACKING_BASE_URL).'}
      </p>
      <ActionNote error={action.error} message={action.message} />

      <div className="os-summary">
        {summary.map((s) => (
          <button key={s.tab} type="button" className="card os-summary-card" onClick={() => go(s.tab)}>
            <Chip tone={CLASS_TONE[s.label]}>{s.label}</Chip>
            <b>{s.count}</b>
            <span className="small mut">leads · open {s.tabLabel} →</span>
          </button>
        ))}
      </div>

      <section className="card">
        <div className="filters">
          <Select label="Classification" value={cls} options={CLASSES} onChange={setCls} />
        </div>
        <p className="small mut ob-gap">
          {rows.length} of {data.events.length} events. Auto-replies count as no reply.
        </p>
        {data.events.length === 0 ? (
          <Empty>No events yet. They start when the first lead arrives from the Research Agent.</Empty>
        ) : rows.length === 0 ? (
          <Empty>No event has this classification.</Empty>
        ) : (
          <ol className="os-timeline os-events">
            {rows.map((e, i) => {
              const l = e.leadId === null ? undefined : findLead(data, e.leadId)
              const k = classify(data, e)
              return (
                <li key={`${e.leadId}-${e.type}-${e.sortKey}-${i}`}>
                  <span className="small mut">{e.time}</span>
                  <span>
                    <b>{e.leadId === null ? 'Research hand-off' : dash(l?.name ?? l?.organisation)}</b>{' '}
                    <span className="small mut">{l?.organisation}</span>
                    <span className="stamp">{e.detail}</span>
                  </span>
                  <span className="pills">
                    <Chip tone={EVENT_TONE[e.type]}>{e.type}</Chip>
                    <Chip tone={CLASS_TONE[k]}>{k}</Chip>
                  </span>
                </li>
              )
            })}
          </ol>
        )}
      </section>
    </div>
  )
}
