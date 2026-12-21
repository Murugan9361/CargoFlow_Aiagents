import { Empty } from '../../../components/States'
import { useAction, useData, useOutreach } from '../DataContext'
import { liveApi } from '../live'
import { CUSTOMER_TONE, dash, findLead } from '../model'
import { ActionNote, Chip, LiveButton, PageIntro } from '../ui'

export function NoReplyPage() {
  const data = useData()
  return (
    <div className="stack">
      <PageIntro
        title="No Reply"
        description="Sent and delivered, with no reply yet. Auto-replies are counted here."
      />
      <label className="ob-check os-disabled" title="Not part of the MVP">
        <input type="checkbox" disabled checked={false} readOnly />
        Follow-up loop: off in the MVP
      </label>
      <section className="card">
        {data.noReply.length === 0 ? (
          <Empty>No lead is waiting for a reply. Sent emails with no answer appear here.</Empty>
        ) : (
          <div className="tablewrap">
            <table className="tb fit ob-table">
              <thead>
                <tr>
                  <th scope="col">Lead</th>
                  <th scope="col">Sent</th>
                  <th scope="col" className="r">
                    Days since sent
                  </th>
                  <th scope="col">Next step</th>
                  <th scope="col">Status</th>
                </tr>
              </thead>
              <tbody>
                {data.noReply.map((r) => {
                  const l = findLead(data, r.leadId)
                  return (
                    <tr key={r.leadId}>
                      <td data-label="Lead">
                        <b>{dash(l?.name ?? l?.organisation)}</b>
                        <span className="stamp">
                          {[l?.designation, l?.organisation].filter(Boolean).join(', ') || '-'}
                        </span>
                      </td>
                      <td data-label="Sent" className="small">
                        {r.sentAt}
                      </td>
                      <td data-label="Days since sent" className="r">
                        {r.daysSince}
                      </td>
                      <td data-label="Next step">
                        {r.nextStep}
                        <span className="stamp">Not scheduled while the loop is off</span>
                      </td>
                      <td data-label="Status">
                        <Chip tone="amber">No reply yet</Chip>
                        <span className="stamp">{r.note}</span>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  )
}

export function BouncedPage() {
  const data = useData()
  const { actor } = useOutreach()
  const action = useAction()
  const emails = data.bounced.map((b) => findLead(data, b.leadId)?.email).filter((e): e is string => !!e)
  return (
    <div className="stack">
      <PageIntro
        title="Bounced"
        description="Emails the receiving server sent back. Hard bounces are suppressed and never emailed again."
      >
        <LiveButton
          label="Add to suppression list"
          title="Add these addresses to the suppression list?"
          detail={`${emails.length} bounced addresses (soft bounces too) will never be emailed again, and any unsent email to them is cancelled.`}
          busy={action.busy}
          disabled={!emails.length}
          onConfirm={() =>
            void action.run(
              () => liveApi.suppress(emails, 'bounced', actor),
              (r) => `${r.added} added, ${r.already_listed} already on the list.`,
            )
          }
        />
      </PageIntro>
      <ActionNote error={action.error} message={action.message} />
      <section className="card">
        {data.bounced.length === 0 ? (
          <Empty>No email has bounced. Bounced addresses are suppressed for every agent.</Empty>
        ) : (
          <div className="tablewrap">
            <table className="tb fit ob-table">
              <thead>
                <tr>
                  <th scope="col">Lead</th>
                  <th scope="col">Email</th>
                  <th scope="col">Bounce type</th>
                  <th scope="col">Reason code</th>
                  <th scope="col">Date</th>
                  <th scope="col">Action</th>
                </tr>
              </thead>
              <tbody>
                {data.bounced.map((b) => {
                  const l = findLead(data, b.leadId)
                  return (
                    <tr key={b.leadId}>
                      <td data-label="Lead">
                        <b>{dash(l?.name ?? l?.organisation)}</b>
                        <span className="stamp">{l?.organisation}</span>
                      </td>
                      <td data-label="Email" className="small ob-wrap">
                        {dash(l?.email)}
                      </td>
                      <td data-label="Bounce type">
                        <Chip tone="red">{b.type}</Chip>
                      </td>
                      <td data-label="Reason code">{b.code}</td>
                      <td data-label="Date" className="small">
                        {b.date}
                      </td>
                      <td data-label="Action">
                        <Chip tone="grey">{b.action}</Chip>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  )
}

export function ViewedPage() {
  const data = useData()
  return (
    <div className="stack">
      <PageIntro
        title="Viewed"
        description="Every reply, click or demo request is checked. Interested leads move to Handoff, Little ok to WhatsApp; the Not interested ones stay here, suppressed."
      />
      <div className="pills">
        <Chip tone="green">Interested: price, demo, contract or asks for a person → Handoff</Chip>
        <Chip tone="amber">Little ok: questions, unsure, or click only → WhatsApp</Chip>
        <Chip tone="red">Not interested or stop: suppressed, all contact stops</Chip>
        <Chip tone="red">Upset: all automatic messages stop, handed over at once</Chip>
      </div>
      <section className="card">
        {data.viewed.length === 0 ? (
          <Empty>
            No lead has said no. Replies and clicks that need follow-up are in Handoff and WhatsApp.
          </Empty>
        ) : (
          <div className="tablewrap">
            <table className="tb fit ob-table">
              <thead>
                <tr>
                  <th scope="col">Lead</th>
                  <th scope="col">Type</th>
                  <th scope="col">Message</th>
                  <th scope="col">Time</th>
                  <th scope="col">Customer status</th>
                  <th scope="col">Sequence</th>
                </tr>
              </thead>
              <tbody>
                {data.viewed.map((v) => {
                  const l = findLead(data, v.leadId)
                  return (
                    <tr key={v.leadId}>
                      <td data-label="Lead">
                        <b>{dash(l?.name ?? l?.organisation)}</b>
                        <span className="stamp">{l?.organisation}</span>
                      </td>
                      <td data-label="Type">
                        <Chip tone="blue">{v.type}</Chip>
                      </td>
                      <td data-label="Message" className="ob-quote">
                        “{v.snippet}”
                      </td>
                      <td data-label="Time" className="small">
                        {v.time}
                      </td>
                      <td data-label="Customer status">
                        <Chip tone={CUSTOMER_TONE[v.customer]}>{v.customer}</Chip>
                        <span className="stamp">
                          {l?.suppressed ? 'Suppressed, all contact stopped' : 'Not suppressed'}
                        </span>
                      </td>
                      <td data-label="Sequence">
                        {v.sequence === 'stopped' ? (
                          <Chip tone="red">Sequence stopped</Chip>
                        ) : (
                          <Chip tone="amber">Sequence paused</Chip>
                        )}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  )
}
