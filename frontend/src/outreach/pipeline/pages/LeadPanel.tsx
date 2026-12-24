/**
 * The Leads side panel: everything about one lead, read from the service (GET /leads/{id}) through the same
 * data service as the tabs. Details, research, stage and customer status, every email, reply and handoff, the
 * notes and the timeline, and every action on one lead (draft, hand off, WhatsApp, suppress, reactivate,
 * record a reply, change its case, correct the record, contact eligibility). Each action asks first.
 */
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { ErrorState, Loading } from '../../../components/States'
import { useAction, useOutreach } from '../DataContext'
import { leadApi, liveApi, when, type Classification, type LeadDetail } from '../live'
import { CUSTOMER_TONE, STAGE_LABEL, STAGE_TONE, dash, heldBack, leadStatus, notApprovedWhy } from '../model'
import { ActionNote, Chip, ConfirmButton, Facts, LiveButton } from '../ui'

const CLASSES: { value: Classification; label: string }[] = [
  { value: 'interested', label: 'Interested (to Handoff)' },
  { value: 'replied', label: 'Little ok: questions or unsure (to WhatsApp)' },
  { value: 'follow_up_later', label: 'Little ok: contact later (to WhatsApp)' },
  { value: 'not_interested', label: 'Not interested (suppressed)' },
  { value: 'unsubscribed', label: 'Stop (suppressed)' },
  { value: 'upset', label: 'Upset (stop everything, hand over now)' },
]
const CLASS_LABEL = Object.fromEntries(CLASSES.map((c) => [c.value, c.label])) as Record<string, string>
const TARGET = { handoff: 'Handoff Agent', whatsapp: 'WhatsApp Agent' } as const
const words = (s: string) => s.replace(/[._]/g, ' ')

export function LeadPanel({ id }: { id: number }) {
  const lead = useQuery({ queryKey: ['outreach-ui', 'lead', id], queryFn: () => leadApi.get(id) })
  if (lead.isPending) return <Loading />
  if (lead.isError) return <ErrorState error={lead.error} onRetry={() => void lead.refetch()} />
  const d = lead.data
  return (
    <div className="stack">
      <Header d={d} />
      <Details d={d} />
      {['incomplete', 'failed'].includes(d.intake_status) && <FixRecord d={d} />}
      <Emails d={d} />
      <Replies d={d} />
      <Handoffs d={d} />
      <Eligibility d={d} />
      <Notes d={d} />
      <Timeline d={d} />
    </div>
  )
}

function Header({ d }: { d: LeadDetail }) {
  const { actor, data } = useOutreach()
  const action = useAction()
  const [note, setNote] = useState('')
  const [evidence, setEvidence] = useState('')
  const initial = d.emails.find((e) => e.kind === 'initial')
  // A lead nobody has approved is not drafted, handed off or sent to WhatsApp; the buttons say why they are off.
  const row = data?.leads.find((l) => l.id === d.id)
  const held = heldBack(row)
  const why = held ? notApprovedWhy(row) : undefined
  const status = row && held ? leadStatus(row) : { label: STAGE_LABEL[d.stage], tone: STAGE_TONE[d.stage] }
  return (
    <section className="stack">
      <div className="pills">
        <Chip tone={status.tone}>{status.label}</Chip>
        {d.customer && <Chip tone={CUSTOMER_TONE[d.customer]}>{d.customer}</Chip>}
        {d.upset && <Chip tone="red">Upset: handed over</Chip>}
        {d.suppressed && <Chip tone="red">Suppressed</Chip>}
        <Chip tone="grey">Intake: {d.intake_status}</Chip>
      </div>
      <ActionNote error={action.error} message={action.message} />
      <div className="ob-actions">
        <LiveButton
          ghost
          label="Draft email"
          title="Draft this lead's email?"
          detail="One plain-text email, which then waits in its sector batch for approval. Nothing is sent."
          busy={action.busy}
          hint={why}
          disabled={held || !!initial || d.blockers.length > 0}
          onConfirm={() =>
            void action.run(
              () => leadApi.draft(d.id, actor),
              () => 'Drafted. See the Drafts tab.',
            )
          }
        />
        <LiveButton
          ghost
          label="Hand off"
          title="Hand this lead to the Handoff Agent?"
          detail="A one-page brief, a salesperson assigned, and a call within 15 minutes in business hours."
          busy={action.busy}
          hint={why}
          disabled={held || d.stage === 'handoff'}
          onConfirm={() =>
            void action.run(
              () => liveApi.route([d.id], 'handoff', actor),
              () => 'Handed off.',
            )
          }
        />
        <LiveButton
          ghost
          label="Route to WhatsApp"
          title="Route this lead to the WhatsApp Agent?"
          detail="Only with a number and WhatsApp consent; otherwise the lead stays Email only."
          busy={action.busy}
          hint={why}
          disabled={held || d.stage === 'whatsapp' || d.suppressed}
          onConfirm={() =>
            void action.run(
              () => liveApi.route([d.id], 'whatsapp', actor),
              (r) =>
                r.routed.length ? 'Routed to WhatsApp.' : `Email only: ${r.blocked[0]?.reason ?? 'blocked'}.`,
            )
          }
        />
        {!d.suppressed ? (
          <ConfirmButton
            className="ghost"
            label="Suppress"
            title="Suppress this lead?"
            busy={action.busy}
            disabled={!d.email}
            onConfirm={() =>
              void action.run(
                () => leadApi.suppress(d.id, note, actor),
                () => 'Suppressed.',
              )
            }
          >
            <p>
              The address goes on the suppression list and every unsent email is cancelled, for every agent.
            </p>
            <label className="field ob-top">
              Note (optional)
              <input
                className="input"
                value={note}
                maxLength={255}
                onChange={(e) => setNote(e.target.value)}
              />
            </label>
          </ConfirmButton>
        ) : (
          <ConfirmButton
            className="ghost"
            label="Reactivate"
            title="Reactivate with renewed permission?"
            busy={action.busy}
            canConfirm={evidence.trim().length >= 10}
            onConfirm={() =>
              void action.run(
                () => leadApi.reactivate(d.id, evidence.trim(), actor),
                () => 'Reactivated.',
              )
            }
          >
            <p>
              Only when the lead independently gave permission again. The evidence is kept in the timeline.
            </p>
            <label className="field ob-top">
              How they gave permission (at least 10 characters)
              <input
                className="input"
                value={evidence}
                maxLength={255}
                onChange={(e) => setEvidence(e.target.value)}
              />
            </label>
          </ConfirmButton>
        )}
      </div>
      {why && <p className="small mut">{why}</p>}
      {d.blockers.length > 0 && <p className="small mut">Not eligible for email: {d.blockers.join('; ')}.</p>}
    </section>
  )
}

function Details({ d }: { d: LeadDetail }) {
  return (
    <section>
      <h4>Details</h4>
      <Facts
        rows={[
          { label: 'Contact', value: [d.contact_name, d.contact_role].filter(Boolean).join(', ') || '-' },
          { label: 'Organisation', value: d.company_name },
          { label: 'Email', value: dash(d.email) },
          { label: 'Phone', value: dash(d.phone) },
          { label: 'Website', value: dash(d.website) },
          { label: 'City', value: dash(d.location) },
          { label: 'Sector', value: `${d.sector} (${d.sector_source})` },
          { label: 'Lead source', value: d.lead_source },
          { label: 'Received', value: when(d.created_at) },
          { label: 'Case', value: words(d.response_status) },
          { label: 'Qualification', value: words(d.qualification_status) },
          { label: 'Follow up on', value: when(d.follow_up_at) },
          { label: 'Re-engagement', value: `${d.reengage_attempts} sent; next ${when(d.next_reengage_at)}` },
        ]}
      />
      <h4>Research Agent details</h4>
      <Facts
        rows={[
          { label: 'Came from', value: dash(d.origin_line) },
          { label: 'Research summary', value: dash(d.research_summary) },
          { label: 'Description', value: dash(d.description) },
          { label: 'Research company id', value: dash(d.research_company_id) },
          { label: 'Source reference', value: dash(d.external_ref) },
          { label: 'Duplicate of', value: d.duplicate_of_id ? `lead #${d.duplicate_of_id}` : '-' },
          { label: 'Intake problems', value: d.validation_errors.join('; ') || '-' },
        ]}
      />
      <details className="ob-top">
        <summary className="small">Original record as received (unchanged)</summary>
        <pre className="ob-raw">{JSON.stringify(d.raw_research, null, 2)}</pre>
      </details>
    </section>
  )
}

function FixRecord({ d }: { d: LeadDetail }) {
  const { actor } = useOutreach()
  const action = useAction()
  const [email, setEmail] = useState(d.email ?? '')
  const [contact, setContact] = useState(d.contact_name ?? '')
  return (
    <section className="stack">
      <h4>Correct this record</h4>
      <p className="small mut">
        Only fill in what you have verified. The original research record stays as it was.
      </p>
      <label className="field">
        Contact name
        <input className="input" value={contact} onChange={(e) => setContact(e.target.value)} />
      </label>
      <label className="field">
        Email
        <input className="input" type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
      </label>
      <LiveButton
        ghost
        label="Save and check again"
        title="Save the corrected details?"
        detail="The intake check runs again. Nothing is written or sent."
        busy={action.busy}
        onConfirm={() =>
          void action.run(
            () => leadApi.fix(d.id, { email: email.trim(), contact_name: contact.trim() }, actor),
            (r) => `Saved. Intake: ${r.intake_status}.`,
          )
        }
      />
      <ActionNote error={action.error} message={action.message} />
    </section>
  )
}

function Emails({ d }: { d: LeadDetail }) {
  const { actor } = useOutreach()
  const action = useAction()
  const [evidence, setEvidence] = useState('')
  const [source, setSource] = useState('dsn')
  return (
    <section>
      <h4>Emails</h4>
      {d.emails.length === 0 ? (
        <p className="small mut">No email yet.</p>
      ) : (
        <ul className="ob-list">
          {d.emails.map((e) => (
            <li key={e.id}>
              <span>
                <b>{e.subject}</b>
                <span className="stamp">
                  {words(e.kind)} {e.attempt} · {words(e.status)}
                  {e.mode ? ` (${e.mode})` : ''} · {when(e.sent_at ?? e.created_at)}
                  {e.approved_by ? ` · approved by ${e.approved_by}` : ''}
                  {e.error ? ` · ${e.error}` : ''}
                </span>
                <details>
                  <summary className="small">Text</summary>
                  <pre className="os-body">{e.body}</pre>
                </details>
              </span>
              <span className="ob-actions">
                {['failed', 'uncertain'].includes(e.status) && (
                  <>
                    <LiveButton
                      ghost
                      label="Retry"
                      title="Retry this email?"
                      detail="It goes back into the paced send queue."
                      busy={action.busy}
                      onConfirm={() => void action.run(() => leadApi.resolve(e.id, 'retry', actor))}
                    />
                    {e.status === 'uncertain' && (
                      <LiveButton
                        ghost
                        label="It was sent"
                        title="Record that it was sent?"
                        detail="Only if you checked the mailbox and the email did go out."
                        busy={action.busy}
                        onConfirm={() => void action.run(() => leadApi.resolve(e.id, 'mark_sent', actor))}
                      />
                    )}
                  </>
                )}
                {e.status === 'smtp_accepted' && (
                  <ConfirmButton
                    className="ghost"
                    label="Record bounce or delivery"
                    title="Record a verified event?"
                    busy={action.busy}
                    canConfirm={evidence.trim().length >= 5}
                    confirmLabel="Record bounce"
                    onConfirm={() =>
                      void action.run(() => leadApi.event(e.id, 'bounced', source, evidence.trim(), actor))
                    }
                  >
                    <p>
                      Only from a verifiable source, such as a bounce message (DSN). A bounce suppresses the
                      address.
                    </p>
                    <label className="field ob-top">
                      Source
                      <select className="input" value={source} onChange={(x) => setSource(x.target.value)}>
                        <option value="dsn">Bounce message (DSN)</option>
                        <option value="provider_report">Provider report</option>
                        <option value="mailbox_check">Mailbox check</option>
                      </select>
                    </label>
                    <label className="field">
                      Evidence
                      <textarea
                        className="input ob-textarea"
                        rows={3}
                        value={evidence}
                        onChange={(x) => setEvidence(x.target.value)}
                      />
                    </label>
                  </ConfirmButton>
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
      <ActionNote error={action.error} message={action.message} />
    </section>
  )
}

function Replies({ d }: { d: LeadDetail }) {
  const { actor } = useOutreach()
  const action = useAction()
  const [text, setText] = useState('')
  const [cls, setCls] = useState<Classification | ''>('')
  const latest = d.responses[d.responses.length - 1]
  const [change, setChange] = useState<Classification>(
    (latest?.classification as Classification) ?? 'replied',
  )
  const sent = d.emails.some((e) => e.sent_at)
  return (
    <section className="stack">
      <h4>Replies</h4>
      {d.responses.length === 0 ? (
        <p className="small mut">No reply yet.</p>
      ) : (
        <ul className="ob-list">
          {d.responses.map((r) => (
            <li key={r.id}>
              <span>
                <b>{CLASS_LABEL[r.classification] ?? words(r.classification)}</b>
                <span className="ob-quote"> “{r.text.slice(0, 400)}”</span>
                <span className="stamp">
                  {when(r.received_at)} · {r.source} · {r.reason} · by {r.classified_by}
                </span>
              </span>
            </li>
          ))}
        </ul>
      )}
      {latest && !d.suppressed && (
        <div className="ob-actions">
          <label className="field">
            Change the latest reply's case
            <select
              className="input"
              value={change}
              onChange={(e) => setChange(e.target.value as Classification)}
            >
              {CLASSES.map((c) => (
                <option key={c.value} value={c.value}>
                  {c.label}
                </option>
              ))}
            </select>
          </label>
          <LiveButton
            ghost
            label="Change"
            title={`Change the case to “${CLASS_LABEL[change]}”?`}
            detail="The lead moves to the matching tab. A suppressing case stops all contact."
            busy={action.busy}
            disabled={change === latest.classification}
            onConfirm={() => void action.run(() => leadApi.reclassify(latest.id, change, actor))}
          />
        </div>
      )}
      {sent && (
        <details>
          <summary className="small">Record a reply pasted from the mailbox</summary>
          <div className="stack ob-top">
            <label className="field">
              Reply text
              <textarea
                className="input ob-textarea"
                rows={4}
                value={text}
                onChange={(e) => setText(e.target.value)}
              />
            </label>
            <label className="field">
              Case
              <select
                className="input"
                value={cls}
                onChange={(e) => setCls(e.target.value as Classification | '')}
              >
                <option value="">Let the rules decide</option>
                {CLASSES.map((c) => (
                  <option key={c.value} value={c.value}>
                    {c.label}
                  </option>
                ))}
              </select>
            </label>
            <LiveButton
              ghost
              label="Record reply"
              title="Record this reply?"
              detail="Lead and email text is data: the reply is classified, and the lead moves to the matching tab."
              busy={action.busy}
              disabled={!text.trim()}
              onConfirm={() =>
                void action
                  .run(
                    () => leadApi.reply(d.id, text.trim(), cls || null, actor),
                    () => 'Reply recorded.',
                  )
                  .then((r) => r && setText(''))
              }
            />
          </div>
        </details>
      )}
      <ActionNote error={action.error} message={action.message} />
    </section>
  )
}

function Handoffs({ d }: { d: LeadDetail }) {
  const { actor } = useOutreach()
  const action = useAction()
  if (!d.handoffs.length) return null
  return (
    <section>
      <h4>Agent handoffs</h4>
      <ul className="ob-list">
        {d.handoffs.map((h) => (
          <li key={h.id}>
            <span>
              <b>{TARGET[h.target]}</b>
              <span className="stamp">
                {h.trigger ? `${words(h.trigger)} · ` : ''}
                {when(h.updated_at)}
                {h.detail ? ` · ${h.detail}` : ''}
              </span>
            </span>
            <span className="ob-actions">
              <Chip tone={['failed', 'blocked', 'cancelled'].includes(h.status) ? 'amber' : 'green'}>
                {h.status}
              </Chip>
              {['failed', 'blocked'].includes(h.status) && (
                <LiveButton
                  ghost
                  label="Retry"
                  title={`Retry the handoff to the ${TARGET[h.target]}?`}
                  detail={
                    h.target === 'whatsapp'
                      ? 'Checked again: WhatsApp needs a number and explicit consent.'
                      : 'The brief is passed to the Handoff Agent again.'
                  }
                  busy={action.busy}
                  onConfirm={() => void action.run(() => leadApi.retryHandoff(h.id, actor))}
                />
              )}
            </span>
          </li>
        ))}
      </ul>
      <ActionNote error={action.error} message={action.message} />
    </section>
  )
}

function Eligibility({ d }: { d: LeadDetail }) {
  const { actor } = useOutreach()
  const action = useAction()
  const [email, setEmail] = useState(d.email_permission === null ? '' : String(d.email_permission))
  const [whatsapp, setWhatsapp] = useState(d.whatsapp_permission)
  const [note, setNote] = useState(d.consent_note ?? '')
  return (
    <details>
      <summary className="small">Contact eligibility</summary>
      <div className="stack ob-top">
        <label className="field">
          Email contact
          <select className="input" value={email} onChange={(e) => setEmail(e.target.value)}>
            <option value="">Not stated by the source</option>
            <option value="true">Allowed</option>
            <option value="false">Not allowed</option>
          </select>
        </label>
        <label className="ob-check">
          <input type="checkbox" checked={whatsapp} onChange={(e) => setWhatsapp(e.target.checked)} /> Agreed
          to WhatsApp
        </label>
        <label className="field">
          Basis / note
          <input className="input" value={note} maxLength={255} onChange={(e) => setNote(e.target.value)} />
        </label>
        <LiveButton
          ghost
          label="Save eligibility"
          title="Change contact eligibility?"
          detail="Record only permissions the lead actually gave. WhatsApp needs explicit consent and a number."
          busy={action.busy}
          onConfirm={() =>
            void action.run(() =>
              leadApi.eligibility(
                d.id,
                {
                  email_permission: email === '' ? null : email === 'true',
                  whatsapp_permission: whatsapp,
                  consent_note: note,
                },
                actor,
              ),
            )
          }
        />
        <ActionNote error={action.error} message={action.message} />
      </div>
    </details>
  )
}

function Notes({ d }: { d: LeadDetail }) {
  const { actor } = useOutreach()
  const action = useAction()
  const [text, setText] = useState('')
  return (
    <section className="stack">
      <h4>Notes</h4>
      <label className="field">
        <span className="ob-sr">New note</span>
        <textarea
          className="input ob-textarea"
          rows={2}
          maxLength={2000}
          placeholder="Add a note to this lead's timeline"
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
      </label>
      <div className="ob-actions">
        <button
          type="button"
          className="ghost"
          disabled={!text.trim() || action.busy}
          onClick={() =>
            void action
              .run(
                () => leadApi.note(d.id, text.trim(), actor),
                () => 'Note added.',
              )
              .then((r) => r && setText(''))
          }
        >
          Add note
        </button>
      </div>
      <ActionNote error={action.error} message={action.message} />
    </section>
  )
}

function Timeline({ d }: { d: LeadDetail }) {
  const items = [
    ...d.activities.map((a) => ({
      at: a.created_at,
      text: a.action === 'note.added' ? `Note: ${String(a.detail.text ?? '')}` : words(a.action),
      who: a.actor,
      note: a.action === 'note.added',
    })),
    ...d.emails.flatMap((e) =>
      e.events.map((ev) => ({
        at: ev.occurred_at,
        text: `Email ${words(ev.type)} (${ev.source})`,
        who: '',
        note: false,
      })),
    ),
  ].sort((a, b) => b.at.localeCompare(a.at))
  return (
    <section>
      <h4>Timeline</h4>
      <ol className="os-timeline">
        {items.map((t, i) => (
          <li key={`${t.at}-${i}`} className={t.note ? 'os-note' : ''}>
            <span className="small mut">{when(t.at)}</span>
            <span>
              {t.text}
              {t.who && <span className="stamp">{t.who}</span>}
            </span>
          </li>
        ))}
        {items.length === 0 && (
          <li>
            <span className="small mut">-</span>
            <span>Nothing has happened with this lead yet.</span>
          </li>
        )}
      </ol>
    </section>
  )
}
