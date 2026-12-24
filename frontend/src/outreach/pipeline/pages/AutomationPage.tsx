import { Empty } from '../../../components/States'
import { useAction, useData, useOutreach } from '../DataContext'
import { liveApi } from '../live'
import { dash, findLead, type QueueRow, type Tone } from '../model'
import { ActionNote, Chip, Facts, LiveButton, PageIntro } from '../ui'

const QUEUE_TONE: Record<QueueRow['status'], Tone> = {
  queued: 'amber',
  sent: 'green',
  failed: 'red',
}
const STEPS = ['Approved', 'Queue', 'SMTP send', 'Logged']

export function AutomationPage() {
  const data = useData()
  const { actor } = useOutreach()
  const action = useAction()
  const a = data.automation
  const paused = a.paused
  const count = (s: QueueRow['status']) => data.queue.filter((q) => q.status === s).length

  function togglePause(next: boolean) {
    void action.run(
      () => (next ? liveApi.pause(actor) : liveApi.resume(actor)),
      () => (next ? 'Sending paused. Approved emails wait in the queue.' : 'Sending resumed.'),
    )
  }

  return (
    <div className="stack">
      <PageIntro
        title="Automation"
        description="Approved emails go out one by one from the send queue, within the daily limit."
      >
        <LiveButton
          ghost
          label="Send test to myself"
          title="Send a test email?"
          detail={`One test email goes to ${dash(a.testRecipient)} only, never to a lead${a.mode === 'off' ? '. Sending is off (no email provider is connected), so nothing is sent' : ''}.`}
          busy={action.busy}
          onConfirm={() =>
            void action.run(
              () => liveApi.sendTest(actor),
              (r) => (r.ok ? r.message : `Test failed: ${r.message}`),
            )
          }
        />
      </PageIntro>
      {a.mode === 'off' && (
        <div className="ob-note">
          Not connected: sending is off. No email provider is connected, so nothing is sent and nothing is marked
          as sent. {a.modeReason}
        </div>
      )}
      {a.mode === 'smtp' && (
        <div className="ob-note ob-note-bad">
          Real sending is ON. Approved emails go to real addresses by SMTP.
        </div>
      )}
      <ActionNote error={action.error} message={action.message} />

      <div className="grid2">
        <section className="card stack">
          <h3>
            Sending
            {paused ? <Chip tone="amber">Paused</Chip> : <Chip tone="green">Running</Chip>}
          </h3>
          <Facts
            rows={[
              { label: 'Daily limit', value: `${a.dailyLimit} emails` },
              {
                label: 'Sent today',
                value: `${a.sentToday} of ${a.dailyLimit}`,
              },
              { label: 'Gap between sends', value: a.gapLabel },
              {
                label: 'Sender mailboxes',
                value: a.mailboxes.join(', ') || '-',
              },
              { label: 'Queue state', value: a.state },
              { label: 'Next send no earlier than', value: dash(a.nextSendAt) },
            ]}
          />
          <div className="os-meter" aria-label={`${a.sentToday} of ${a.dailyLimit} sent today`}>
            <i
              style={{
                width: `${a.dailyLimit ? Math.min(100, (a.sentToday / a.dailyLimit) * 100) : 0}%`,
              }}
            />
          </div>
          <label className="ob-check">
            <input
              type="checkbox"
              checked={paused}
              disabled={action.busy}
              onChange={(e) => togglePause(e.target.checked)}
            />
            Pause sending
          </label>
          <p className="small mut">
            Before every send the server checks the suppression list and the message id, so nothing goes
            twice.
          </p>
        </section>

        <section className="card">
          <h3>How an email is sent</h3>
          <ol className="os-steps" aria-label="Send steps">
            {STEPS.map((s, i) => (
              <li key={s}>
                <b>{i + 1}</b>
                {s}
              </li>
            ))}
          </ol>
          <p className="small mut ob-top">
            Approved drafts join the queue, go out by SMTP with a random gap, and every result is logged with
            its message id.
          </p>
        </section>
      </div>

      <section className="card">
        <h3>Send queue</h3>
        <div className="pills ob-gap">
          <Chip tone="amber">{count('queued')} queued</Chip>
          <Chip tone="green">{count('sent')} sent</Chip>
          <Chip tone="red">{count('failed')} failed</Chip>
        </div>
        {data.queue.length === 0 ? (
          <Empty>The queue is empty. Approved drafts appear here.</Empty>
        ) : (
          <div className="tablewrap">
            <table className="tb fit ob-table">
              <thead>
                <tr>
                  <th scope="col">Lead</th>
                  <th scope="col">Sender mailbox</th>
                  <th scope="col">Scheduled time</th>
                  <th scope="col">Status</th>
                  <th scope="col">Message id</th>
                </tr>
              </thead>
              <tbody>
                {data.queue.map((q) => {
                  const l = findLead(data, q.leadId)
                  return (
                    <tr key={`${q.leadId}-${q.emailId ?? q.messageId}`}>
                      <td data-label="Lead">
                        <b>{dash(l?.name ?? l?.organisation)}</b>
                        <span className="stamp">{l?.organisation}</span>
                      </td>
                      <td data-label="Sender mailbox" className="small">
                        {q.mailbox}
                      </td>
                      <td data-label="Scheduled time" className="small">
                        {q.scheduled}
                        {q.status === 'queued' && <span className="stamp">estimated</span>}
                      </td>
                      <td data-label="Status">
                        <Chip tone={QUEUE_TONE[q.status]}>{q.status}</Chip>
                        {q.error && <span className="stamp">{q.error}</span>}
                        {l?.outcome === 'bounced' && (
                          <span className="stamp">Bounced later, see Bounced</span>
                        )}
                      </td>
                      <td data-label="Message id" className="small ob-wrap">
                        <code>{dash(q.messageId)}</code>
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
