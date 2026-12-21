import { useRef, useState } from 'react'
import { Empty } from '../../../components/States'
import { useAction, useData, useOutreach } from '../DataContext'
import { liveApi, type ImportResult } from '../live'
import {
  CUSTOMER_TONE,
  INTAKE_TONE,
  STAGES,
  STAGE_LABEL,
  dash,
  leadName,
  leadStatus,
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
  const { actor } = useOutreach()
  const action = useAction()
  const picked = useRowSelection('leadIds')
  const [sector, setSector] = useState<Sector | 'all'>('all')
  const [stage, setStage] = useState<Stage | 'all'>('all')
  const [q, setQ] = useState('')
  const [openId, setOpenId] = useState<number | null>(null)
  const [result, setResult] = useState<ImportResult | null>(null)
  const file = useRef<HTMLInputElement>(null)

  const rows = data.leads.filter(
    (l) =>
      (sector === 'all' || l.sector === sector) &&
      (stage === 'all' || l.stage === stage) &&
      matches(q, l.name, l.designation, l.organisation, l.city, l.email),
  )
  const intake = (k: Intake) => data.leads.filter((l) => l.intake === k).length
  const open = data.leads.find((l) => l.id === openId) ?? null
  const chosen = data.leads.filter((l) => picked.has(l.id))
  const draftable = chosen.filter((l) => l.intake === 'Valid' && l.stage === 'leads' && !l.suppressed)
  const withEmail = chosen.filter((l) => l.email && !l.suppressed)
  const summary = (r: ImportResult) =>
    `${r.imported} imported (${r.valid} valid, ${r.duplicates} duplicate, ${r.opted_out} opted-out), ` +
    `${r.already_known} already known, ${r.invalid.length} invalid.` +
    (r.more ? ' Still importing in the background.' : '')
  const names = (n: number) => `${n} lead${n === 1 ? '' : 's'}`

  async function upload(f: File) {
    const text = await f.text()
    const r = await action.run(() => liveApi.uploadCsv(text, f.name, actor), summary)
    if (r) setResult(r)
    if (file.current) file.current.value = ''
  }

  return (
    <div className="stack">
      <PageIntro title="Leads" description="Research Agent records converted to leads, checked at intake.">
        <LiveButton
          label="Import from Research Agent"
          title="Import from the Research Agent?"
          detail="The newest companies the Research Agent found are checked (required fields, duplicates, opt-outs, suppression list) and stored as leads. No email is written or sent."
          busy={action.busy}
          onConfirm={() =>
            void action.run(() => liveApi.importResearch(actor), summary).then((r) => r && setResult(r))
          }
        />
        <>
          <input
            ref={file}
            type="file"
            accept=".csv,text/csv"
            className="ob-sr"
            aria-label="CSV file"
            onChange={(e) => e.target.files?.[0] && void upload(e.target.files[0])}
          />
          <button
            type="button"
            className="ghost"
            disabled={action.busy}
            onClick={() => file.current?.click()}
          >
            Upload CSV
          </button>
        </>
      </PageIntro>
      <p className="small mut">
        CSV columns: name, designation, organisation, sector, city, email, phone, whatsapp consent (yes/no).
        Organisation and email are required.
      </p>
      <ActionNote error={action.error} message={action.message} />
      {result && result.invalid.length > 0 && (
        <section className="card">
          <h3>Invalid rows ({result.invalid.length})</h3>
          <ul className="ob-list">
            {result.invalid.map((r, i) => (
              <li key={`${r.row}-${i}`}>
                <span>
                  <b>Row {r.row}</b> {r.organisation ?? ''}
                </span>
                <span className="small">{r.reason}</span>
              </li>
            ))}
          </ul>
        </section>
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
        <p className="small mut ob-gap">
          {rows.length} of {data.leads.length} leads. Tick rows for an action; click a row for details.
        </p>
        {data.leads.length === 0 ? (
          <Empty>No leads yet. Import from the Research Agent or upload a CSV.</Empty>
        ) : rows.length === 0 ? (
          <Empty>No lead matches these filters.</Empty>
        ) : (
          <div className="tablewrap">
            <table className="tb fit ob-table">
              <thead>
                <tr>
                  <CheckAll
                    label="Select every lead shown"
                    ids={rows.map((l) => l.id)}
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
                        checked={picked.has(l.id)}
                        onChange={() => picked.toggle(l.id)}
                      />
                      <td data-label="Name">
                        <b>{dash(l.name)}</b>
                      </td>
                      <td data-label="Designation">{dash(l.designation)}</td>
                      <td data-label="Organisation">{l.organisation}</td>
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
