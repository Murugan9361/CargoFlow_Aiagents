import { useState } from 'react'
import { Empty } from '../../../components/States'
import { useAction, useData, useOutreach } from '../DataContext'
import { liveApi } from '../live'
import {
  CUSTOMER_TONE,
  INTAKE_TONE,
  STAGES,
  STAGE_LABEL,
  dash,
  heldBack,
  leadName,
  leadStatus,
  notApprovedWhy,
  sectorsIn,
  type Intake,
  type Sector,
  type Stage,
} from '../model'
import {
  ActionNote,
  CheckAll,
  CheckCell,
  Chip,
  LiveButton,
  PageIntro,
  Search,
  Select,
  SelectionBar,
  SidePanel,
  matches,
  rowProps,
  useRowSelection,
} from '../ui'
import { LeadPanel } from './LeadPanel'

const INTAKES: Intake[] = ['Valid', 'Duplicate', 'Opted-out', 'Invalid']

export function LeadsPage() {
  const data = useData()
  const { actor, go } = useOutreach()
  const action = useAction()
  const picked = useRowSelection('leadIds')
  const [sector, setSector] = useState<Sector | 'all'>('all')
  const [stage, setStage] = useState<Stage | 'all'>('all')
  const [q, setQ] = useState('')
  const [phoneOnly, setPhoneOnly] = useState(false)
  const [openId, setOpenId] = useState<number | null>(null)

  const rows = data.leads.filter(
    (l) =>
      (sector === 'all' || l.sector === sector) &&
      (stage === 'all' || l.stage === stage) &&
      (!phoneOnly || (!l.email && !!l.phone)) &&
      matches(q, l.name, l.designation, l.organisation, l.city, l.email),
  )
  const phoneOnlyCount = data.leads.filter((l) => !l.email && !!l.phone).length
  const intake = (k: Intake) => data.leads.filter((l) => l.intake === k).length
  const open = data.leads.find((l) => l.id === openId) ?? null
  // A lead nobody has approved can be neither ticked nor acted on, even if it was ticked before it was held back.
  const chosen = data.leads.filter((l) => picked.has(l.id) && !heldBack(l))
  const awaiting = data.leads.filter((l) => l.approval === 'pending_approval').length
  const draftable = chosen.filter((l) => l.intake === 'Valid' && l.stage === 'leads' && !l.suppressed)
  const withEmail = chosen.filter((l) => l.email && !l.suppressed)
  const names = (n: number) => `${n} lead${n === 1 ? '' : 's'}`

  return (
    <div className="stack">
      <PageIntro
        title="Leads"
        description="Leads arrive only from the Research Agent and wait for your approval on the Sector Batches tab before anything is drafted. They are checked at intake. Nothing can be added or imported here."
      />
      <p className="small mut">
        {data.inbox.leads === 0
          ? 'Nothing has arrived from the Research Agent yet.'
          : `${data.inbox.leads} lead${data.inbox.leads === 1 ? '' : 's'} arrived from the Research Agent` +
            (data.inbox.byRun.length ? ` (latest: run ${data.inbox.byRun[0].runId}).` : '.')}
      </p>
      <ActionNote error={action.error} message={action.message} />
      {awaiting > 0 && (
        <div className="ob-note os-awaiting">
          <span>
            {`${awaiting} lead${awaiting === 1 ? ' is' : 's are'} awaiting your approval. Nothing is drafted or sent for ${awaiting === 1 ? 'it' : 'them'} until you approve on the Sector Batches tab.`}
          </span>
          <button type="button" className="ghost" onClick={() => go('batches')}>
            Open Sector Batches
          </button>
        </div>
      )}
      <div className="pills">
        {INTAKES.filter((k) => k !== 'Invalid' || intake(k) > 0).map((k) => (
          <Chip key={k} tone={INTAKE_TONE[k]}>
            {intake(k)} {k}
          </Chip>
        ))}
      </div>

      <SelectionBar count={chosen.length}>
        <div className="ob-actions">
          <LiveButton
            ghost
            label="Draft emails"
            title={`Draft emails for ${names(draftable.length)}?`}
            detail="One plain-text email per lead, which then waits in its sector batch for approval. Nothing is sent."
            busy={action.busy}
            disabled={!draftable.length}
            onConfirm={() =>
              void action.run(
                () =>
                  liveApi.generateFor(
                    draftable.map((l) => l.id),
                    actor,
                  ),
                (j) => `Drafting ${j.total ?? draftable.length}; the Drafts tab fills in as each is done.`,
              )
            }
          />
          <LiveButton
            ghost
            label="Route to WhatsApp"
            title={`Route ${names(chosen.length)} to the WhatsApp Agent?`}
            detail="The WhatsApp Agent says it is CargoFlow's AI assistant, shares the brochure and asks 3 questions. Leads without a number or consent stay Email only."
            busy={action.busy}
            disabled={!chosen.length}
            onConfirm={() =>
              void action.run(
                () =>
                  liveApi.route(
                    chosen.map((l) => l.id),
                    'whatsapp',
                    actor,
                  ),
                (r) => `${r.routed.length} routed, ${r.blocked.length} Email only.`,
              )
            }
          />
          <LiveButton
            ghost
            label="Hand off"
            title={`Hand ${names(chosen.length)} to the Handoff Agent?`}
            detail="The Handoff Agent writes a one-page brief, assigns a salesperson, and the salesperson calls within 15 minutes in business hours."
            busy={action.busy}
            disabled={!chosen.length}
            onConfirm={() =>
              void action.run(
                () =>
                  liveApi.route(
                    chosen.map((l) => l.id),
                    'handoff',
                    actor,
                  ),
                (r) => `${r.routed.length} handed off.`,
              )
            }
          />
          <LiveButton
            ghost
            label="Suppress"
            title={`Suppress ${names(withEmail.length)}?`}
            detail="Their addresses go on the suppression list and every unsent email is cancelled. No agent contacts them again."
            busy={action.busy}
            disabled={!withEmail.length}
            onConfirm={() =>
              void action.run(
                () =>
                  liveApi.suppress(
                    withEmail.map((l) => l.email as string),
                    'suppressed from the Leads tab',
                    actor,
                  ),
                (r) => `${r.added} suppressed, ${r.already_listed} already on the list.`,
              )
            }
          />
        </div>
      </SelectionBar>

      <section className="card">
        <div className="filters">
          <Select label="Sector" value={sector} options={sectorsIn(data)} onChange={setSector} />
          <Select label="Stage" value={stage} options={STAGES} labels={STAGE_LABEL} onChange={setStage} />
          <Search value={q} onChange={setQ} placeholder="Name, organisation, city or email" />
        </div>
        <label className="small ob-gap">
          <input type="checkbox" checked={phoneOnly} onChange={(e) => setPhoneOnly(e.target.checked)} /> No email: phone
          only ({phoneOnlyCount}). These get no email; their number goes to the WhatsApp Agent as data.
        </label>
        <p className="small mut ob-gap">
          {rows.length} of {data.leads.length} leads. Tick rows for an action; click a row for details.
        </p>
        {data.leads.length === 0 ? (
          <Empty>No leads yet. Approve leads in the Research Agent and they arrive here.</Empty>
        ) : rows.length === 0 ? (
          <Empty>No lead matches these filters.</Empty>
        ) : (
          <div className="tablewrap">
            <table className="tb fit ob-table">
              <thead>
                <tr>
                  <CheckAll
                    label="Select every lead shown"
                    ids={rows.filter((l) => !heldBack(l)).map((l) => l.id)}
                    selected={picked.ids}
                    setAll={picked.setAll}
                  />
                  <th scope="col">Name</th>
                  <th scope="col">Designation</th>
                  <th scope="col">Organisation</th>
                  <th scope="col">Sector</th>
                  <th scope="col">City</th>
                  <th scope="col">Email</th>
                  <th scope="col">Phone</th>
                  <th scope="col">Intake check</th>
                  <th scope="col">Stage</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((l) => {
                  const s = leadStatus(l)
                  return (
                    <tr
                      key={l.id}
                      {...rowProps(
                        () => setOpenId(l.id),
                        `Open ${leadName(l)}`,
                        picked.has(l.id) ? 'os-row-on' : '',
                      )}
                    >
                      <CheckCell
                        label={`Select ${leadName(l)}`}
                        checked={picked.has(l.id) && !heldBack(l)}
                        onChange={() => picked.toggle(l.id)}
                        disabled={heldBack(l)}
                        title={heldBack(l) ? notApprovedWhy(l) : undefined}
                      />
                      <td data-label="Name">
                        <b>{dash(l.name)}</b>
                      </td>
                      <td data-label="Designation">{dash(l.designation)}</td>
                      <td data-label="Organisation">
                        {l.organisation}
                        {data.research.find((r) => r.leadId === l.id)?.from && (
                          <span className="stamp">{data.research.find((r) => r.leadId === l.id)?.from}</span>
                        )}
                      </td>
                      <td data-label="Sector">{l.sector}</td>
                      <td data-label="City">{dash(l.city)}</td>
                      <td data-label="Email" className="ob-wrap small">
                        {dash(l.email)}
                      </td>
                      <td data-label="Phone" className="small">
                        {dash(l.phone)}
                      </td>
                      <td data-label="Intake check">
                        <Chip tone={INTAKE_TONE[l.intake]} title={l.intakeNote}>
                          {l.intake}
                        </Chip>
                        {l.intake === 'Invalid' && <span className="stamp">{l.intakeNote}</span>}
                      </td>
                      <td data-label="Stage">
                        <Chip tone={s.tone}>{s.label}</Chip>
                        {l.customer && <Chip tone={CUSTOMER_TONE[l.customer]}>{l.customer}</Chip>}
                        {l.upset && <Chip tone="red">Upset</Chip>}
                        {l.suppressed && <span className="stamp">Suppressed</span>}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <SidePanel title={leadName(open ?? undefined)} open={!!open} onClose={() => setOpenId(null)}>
        {open && <LeadPanel key={open.id} id={open.id} />}
      </SidePanel>
    </div>
  )
}
