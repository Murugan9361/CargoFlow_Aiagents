import { useState, type ReactNode } from 'react'
import { useRunReport, type Found, type ResearchRun, type ResultRow, type RunReport } from '../api/research'
import { ErrorState, Loading } from '../components/States'
import { EvidencePanel } from '../components/Verification'
import { useApproval } from './approval'
import { ApprovalQuestion } from './ApprovalQuestion'
import { asked, useRunLeads, wasSent } from './leads'
import { Badge, Grid, LeadsTable, LevelBadge, Out, Sources, Tiles, type Tone } from './parts'
import { MODULES, type Module } from './modules'

const OUTCOME: Record<string, [Tone, string]> = {
  saved: ['pill', 'Saved'],
  checked: ['pill', 'Checked'],
  duplicate: ['pill off', 'Duplicate'],
  merged: ['pill off', 'Merged'],
  not_confirmed: ['pill warn', 'Not confirmed'],
  over_limit: ['pill off', 'Not needed'],
}

const MATCHED: Record<string, string> = {
  domain: 'Same website',
  phone: 'Same phone number',
  address: 'Same address and similar name',
  company_name: 'Same name',
  gst_number: 'Same GST number',
}

interface Data {
  run: ResearchRun
  report: RunReport
  /** The saved records. Empty until the search has completed. */
  rows: ResultRow[]
}

const nameOf = (f: Found) => f.name ?? f.website ?? '—'
const placeOf = (run: ResearchRun) => [run.query?.area, run.query?.city].filter(Boolean).join(', ') || '—'

/** Searches from before step details were kept show what was saved, and say so. */
function NotRecorded() {
  return (
    <p className="small mut">
      This search ran before step details were kept, so only the organisations it saved are shown.
    </p>
  )
}

function Discover({ run, report, rows }: Data) {
  if (!report.recorded) {
    return (
      <>
        <NotRecorded />
        <Tiles of={[['Organisations saved', rows.length]]} />
        <Grid
          head={['Organisation', 'Category and city', 'Source', 'Status']}
          rows={rows.map((r) => ({
            key: r.id,
            cells: [
              <b>{r.company}</b>,
              `${r.business_type ?? '—'} · ${r.city ?? '—'}`,
              <Sources row={r} />,
              <Badge of={OUTCOME[r.result === 'Duplicate' ? 'duplicate' : 'saved']!} />,
            ],
          }))}
        />
      </>
    )
  }
  return (
    <>
      <Tiles
        of={[
          ['Organisations discovered', report.found.length],
          ['Already known, skipped', report.known.length],
          ['Sources used', report.sources?.length ? report.sources.filter((x) => x.state === 'answering').length : new Set(report.found.map((f) => f.source)).size],
        ]}
      />
      {report.sources?.some((x) => x.state === 'skipped' || x.state === 'failed') && (
        <p className="mut" role="note">
          {report.sources
            .filter((x) => x.state === 'skipped' || x.state === 'failed')
            .map((x) => `${x.name}: ${x.state}${x.reason ? ` (${x.reason})` : ''}`)
            .join(' · ')}
        </p>
      )}
      <Grid
        head={['Organisation', 'Category and city', 'Discovery source', 'Status']}
        rows={report.found.map((f, i) => ({
          key: i,
          cells: [
            <b>{nameOf(f)}</b>,
            `${run.query?.what ?? '—'} · ${placeOf(run)}`,
            <>
              {f.source}
              <br />
              <Out to={f.source_url} label="Source" />
            </>,
            <Badge of={OUTCOME[f.outcome ?? ''] ?? ['pill', 'Discovered']} />,
          ],
        }))}
      />
    </>
  )
}

/** [badge, what happened when the site was opened] */
function website(status: string, running: boolean): [[Tone, string], string] {
  if (status === 'opened') return [['pill', 'Checked'], 'Opened']
  if (status === 'failed') return [['pill warn', 'Failed'], 'Could not be opened']
  if (status === 'none') return [['pill off', 'No website'], 'No official website listed']
  if (status === 'not_tried') return [['pill off', 'Not tried'], 'Website reading off, or its limit reached']
  if (!running) return [['pill warn', 'Failed'], 'The search stopped before this was done']
  if (status === 'processing') return [['pill warn', 'Processing'], 'Being opened now']
  return [['pill off', 'Pending'], 'Waiting its turn']
}

function Websites({ run, report, rows }: Data) {
  const head = ['Organisation', 'Official website', 'Status', 'Accessibility', 'Source']
  if (!report.recorded) {
    return (
      <>
        <NotRecorded />
        <Grid
          head={head}
          rows={rows.map((r) => {
            const opened = r.evidence?.fields?.website?.status === 'verified'
            const failed = !!(r.evidence as { website_not_opened?: boolean } | null)?.website_not_opened
            return {
              key: r.id,
              cells: [
                <b>{r.company}</b>,
                <Out to={r.website} />,
                <Badge
                  of={failed ? ['pill warn', 'Failed'] : opened ? ['pill', 'Checked'] : ['pill off', '—']}
                />,
                failed ? 'Could not be opened' : opened ? 'Opened' : 'Not recorded',
                <Sources row={r} />,
              ],
            }
          })}
        />
      </>
    )
  }
  const count = (status: string) => report.found.filter((f) => f.website_status === status).length
  const running = run.status === 'running'
  return (
    <>
      <Tiles
        of={[
          ['Checked', count('opened')],
          ['Failed', count('failed')],
          ['No website', count('none')],
          ['Pending', count('pending') + count('processing')],
        ]}
      />
      <Grid
        head={head}
        rows={report.found.map((f, i) => {
          const [badge, result] = website(f.website_status, running)
          return {
            key: i,
            cells: [
              <b>{nameOf(f)}</b>,
              <Out to={f.website} />,
              <Badge of={badge} />,
              result,
              <Out to={f.source_url} label="Source" />,
            ],
          }
        })}
      />
    </>
  )
}

function Verify({ report, rows }: Data) {
  const [open, setOpen] = useState<number | null>(null)
  const saved = rows.filter((r) => r.result !== 'Duplicate')
  const dropped = report.found.filter((f) => f.outcome === 'not_confirmed')
  const count = (level: string) => saved.filter((r) => (r.verification ?? 'unverified') === level).length
  const shown = saved.find((r) => r.id === open)
  return (
    <>
      <Tiles
        of={[
          ['Verified', count('verified')],
          ['Partially verified', count('partial')],
          ['Unverified', count('unverified')],
          ['Not kept', dropped.length],
        ]}
      />
      {!saved.length && <p className="mut">Contact details appear here once the organisations are saved.</p>}
      <Grid
        head={['Organisation', 'Phone and email', 'Address and website', 'Verification', 'Evidence']}
        rows={saved.map((r) => ({
          key: r.id,
          cells: [
            <b>{r.company}</b>,
            <>
              {r.phone ?? '—'}
              <br />
              {r.email ?? '—'}
            </>,
            <>
              {r.address ?? '—'}
              <br />
              <Out to={r.website} />
            </>,
            <>
              <LevelBadge row={r} />
              {r.verification_reasons?.map((reason) => (
                <small className="stamp" key={reason}>
                  {reason}
                </small>
              ))}
            </>,
            <>
              <Sources row={r} />
              {r.evidence && (
                <button
                  type="button"
                  className="ghost small"
                  aria-expanded={open === r.id}
                  aria-label={`${open === r.id ? 'Hide' : 'View'} evidence for ${r.company}`}
                  onClick={() => setOpen(open === r.id ? null : r.id)}
                >
                  {open === r.id ? 'Hide' : 'View'}
                </button>
              )}
            </>,
          ],
        }))}
      />
      {shown?.evidence && (
        <>
          <h4>Evidence for {shown.company}</h4>
          <EvidencePanel evidence={shown.evidence} />
        </>
      )}
      {dropped.length > 0 && (
        <>
          <h4>Not kept: the details could not be confirmed</h4>
          <Grid
            head={['Organisation', 'Website', 'Source']}
            rows={dropped.map((f, i) => ({
              key: i,
              cells: [<b>{nameOf(f)}</b>, <Out to={f.website} />, <Out to={f.source_url} label="Source" />],
            }))}
          />
        </>
      )}
    </>
  )
}

function Dedupe({ report, rows }: Data) {
  const head = ['Record', 'Matches', 'Matched on', 'What happened']
  if (!report.recorded) {
    return (
      <>
        <NotRecorded />
        <Tiles of={[['Organisations saved', rows.length]]} />
        <p className="mut">How many duplicates this search found was not kept.</p>
      </>
    )
  }
  const of = (...outcomes: string[]) => report.found.filter((f) => outcomes.includes(f.outcome ?? ''))
  const matches = [
    ...report.known.map((k) => [k.name, 'An earlier record', k.why, 'Skipped']),
    ...of('duplicate').map((f) => [
      nameOf(f),
      f.matched_name ?? '—',
      MATCHED[f.matched_on ?? ''] ?? f.matched_on ?? '—',
      'Kept out of the list',
    ]),
    ...of('merged').map((f) => [nameOf(f), nameOf(f), 'Same name from a second source', 'Merged into one']),
  ]
  const unique = of('saved').length
  return (
    <>
      <Tiles
        of={[
          ['Records checked', of('saved', 'duplicate', 'merged').length + report.known.length],
          ['Duplicates detected', matches.length],
          ['Duplicates removed', matches.length],
          ['Unique organisations', unique],
        ]}
      />
      {!matches.length && <p className="mut">No duplicates have been found in this search.</p>}
      <Grid
        head={head}
        rows={matches.map(([record, ...rest], i) => ({ key: i, cells: [<b>{record}</b>, ...rest] }))}
      />
      {matches.length > 0 && (
        <p className="small mut">
          Removed means left out of the final list. Nothing is deleted from the database.
        </p>
      )}
    </>
  )
}

function Prepare({ run, rows }: Data) {
  const approval = useApproval(run)
  if (run.status !== 'completed') {
    return (
      <p className="mut">
        {run.status === 'running'
          ? 'The final list appears when the review stage is done.'
          : 'The research was not completed, so there is nothing to approve. Please try again.'}
      </p>
    )
  }
  const final = rows.filter((r) => r.result !== 'Duplicate')
  if (!final.length) {
    return <p>No organisations were found for this request. Try another kind, city or area.</p>
  }
  const contactable = final.filter((r) => r.email || r.phone).length
  return (
    <>
      <Tiles
        of={[
          ['Organisations', final.length],
          ['With email or phone', contactable],
          ['Approved', final.filter((r) => r.review_status === 'approved').length],
          ['Sent to Outreach', final.filter(wasSent).length],
        ]}
      />
      <div className="dashapproval" role="group" aria-label="Approve the list">
        <ApprovalQuestion approval={approval} />
      </div>
      <LeadsTable rows={final} />
    </>
  )
}

const DASHBOARDS: Record<Module, (d: Data) => ReactNode> = {
  query: Discover,
  discover: Discover,
  verify: (d) => (
    <>
      <Websites {...d} />
      <Verify {...d} />
    </>
  ),
  review: (d) => (
    <>
      <Dedupe {...d} />
      <Prepare {...d} />
    </>
  ),
  outreach: Prepare,
}

function Body({ run, module }: { run: ResearchRun; module: Module }) {
  const report = useRunReport(run.id, run.status === 'running')
  const leads = useRunLeads(run)
  const failed = report.isError ? report : leads.isError ? leads : null
  if (failed) return <ErrorState error={failed.error!} onRetry={() => void failed.refetch()} />
  if (!report.data || (run.status === 'completed' && leads.isPending)) return <Loading />
  return <>{DASHBOARDS[module]({ run, report: report.data, rows: leads.data?.items ?? [] })}</>
}

/** The dashboard of the chosen module, for the latest search. */
export function ResearchOutput({ run, module }: { run: ResearchRun | null; module: Module }) {
  const name = MODULES.find(([key]) => key === module)![1]
  return (
    <section className="card output" id="module-dashboard" role="tabpanel" aria-labelledby={`tab-${module}`}>
      <h3>
        {name}
        {run && <small className="mut"> · {asked(run)}</small>}
      </h3>
      <div className="outputbody" tabIndex={0} key={module}>
        {run ? (
          <Body run={run} module={module} />
        ) : (
          <p className="mut">Ask in the chat what you want to research. The details will appear here.</p>
        )}
      </div>
    </section>
  )
}
