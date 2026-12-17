import { Fragment, useState } from 'react'
import { Link } from 'react-router'
import { Area, AreaChart, Bar, BarChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { useAgentsHealth } from '../api/queries'
import {
  CITIES,
  useLatestRun,
  useResearch,
  useSearchCities,
  useServerMode,
  useStartRun,
  type Mode,
  type ResearchData,
  type ResearchFilters,
  type ServerMode,
} from '../api/research'
import { Kpi } from '../components/Kpi'
import { PageHead } from '../components/PageHead'
import { Segmented } from '../components/Segmented'
import { Empty, ErrorState, Loading } from '../components/States'
import { EvidencePanel, VerificationBadge } from '../components/Verification'
import { chart, color } from '../design/tokens'
import { formatIST, istDay, shiftDay } from '../lib/time'

const tick = { fontSize: chart.fontSize, fill: color.mute }
const tooltip = {
  contentStyle: { background: color.card, borderColor: color.line, color: color.ink },
  cursor: { fill: color.bg },
}

const utcFormat = (options: Intl.DateTimeFormatOptions) =>
  new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', ...options })
const weekday = utcFormat({ weekday: 'short' })
const dayMonth = utcFormat({ day: 'numeric', month: 'short' })

export function ResearchStats({ stats }: { stats: ResearchData['stats'] }) {
  const share = stats.companies_found ? Math.round((stats.leads_enriched / stats.companies_found) * 100) : 0
  return (
    <div className="kpis">
      <Kpi label="Companies found" value={stats.companies_found} note="In the selected dates" />
      <Kpi label="Leads enriched" value={stats.leads_enriched} note={`${share}% of companies found`} />
      <Kpi label="Verified contacts" value={stats.verified_contacts} note="Phone or email confirmed" />
      <Kpi label="Duplicates removed" value={stats.duplicates_removed} note="Before entering the pipeline" />
    </div>
  )
}

export function ResearchFilterBar({
  value,
  onChange,
  cities = CITIES,
}: {
  value: ResearchFilters
  onChange: (value: ResearchFilters) => void
  cities?: readonly string[]
}) {
  const set = (patch: Partial<ResearchFilters>) => onChange({ ...value, ...patch })
  return (
    <div className="filters">
      <label className="field">
        City
        <select className="input" value={value.city} onChange={(e) => set({ city: e.target.value })}>
          <option value="">All cities</option>
          {cities.map((city) => (
            <option key={city}>{city}</option>
          ))}
        </select>
      </label>
      <label className="field">
        From
        <input
          className="input"
          type="date"
          value={value.from}
          max={value.to}
          onChange={(e) => e.target.value && set({ from: e.target.value })}
        />
      </label>
      <label className="field">
        To
        <input
          className="input"
          type="date"
          value={value.to}
          min={value.from}
          onChange={(e) => e.target.value && set({ to: e.target.value })}
        />
      </label>
    </div>
  )
}

function Charts({ data }: { data: ResearchData }) {
  const format = data.perDay.length <= 7 ? weekday : dayMonth
  const days = data.perDay.map((d) => ({ day: format.format(new Date(d.date)), count: d.count }))
  return (
    <div className="grid2">
      <section className="card">
        <h3>Companies found per day</h3>
        <div
          className="chartbox"
          role="img"
          aria-label={`Companies found per day: ${days.map((d) => `${d.day} ${d.count}`).join(', ')}`}
        >
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={days} margin={chart.margin}>
              <XAxis dataKey="day" tick={tick} axisLine={false} tickLine={false} />
              <YAxis
                width={chart.valueAxisWidth}
                allowDecimals={false}
                tick={tick}
                axisLine={false}
                tickLine={false}
              />
              <Tooltip {...tooltip} />
              <Area
                dataKey="count"
                name="Companies"
                stroke={color.teal}
                strokeWidth={chart.strokeWidth}
                fill={color.teal}
                fillOpacity={chart.areaOpacity}
                dot={{ r: chart.dotRadius, fill: color.teal }}
                isAnimationActive={false}
              />
            </AreaChart>
          </ResponsiveContainer>
        </div>
      </section>
      <section className="card">
        <h3>Leads by business type</h3>
        <div
          className="chartbox"
          role="img"
          aria-label={`Leads by business type: ${data.byType.map((t) => `${t.business_type} ${t.count}`).join(', ')}`}
        >
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={data.byType} layout="vertical" margin={chart.margin}>
              <XAxis type="number" hide />
              <YAxis
                type="category"
                dataKey="business_type"
                width={chart.labelAxisWidth}
                tick={tick}
                axisLine={false}
                tickLine={false}
                interval={0}
              />
              <Tooltip {...tooltip} />
              <Bar
                dataKey="count"
                name="Leads"
                fill={color.teal}
                barSize={chart.barSize}
                radius={[0, chart.barRadius, chart.barRadius, 0]}
                label={{ position: 'right', fontSize: chart.fontSize, fill: color.ink }}
                isAnimationActive={false}
              />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </section>
    </div>
  )
}

const VIEWS = [
  { value: 'web', label: 'Real companies' },
  { value: 'mock', label: 'Mock data' },
] as const

/** Why "Run research now" can't be used in this view, or null if it can. */
function runBlocker(view: Mode, server: ServerMode): string | null {
  if (view === 'web') {
    if (server.mode !== 'web')
      return 'Real search is switched off. The Research Agent is running in MOCK mode.'
    if (server.missing.length) return `Real search is not set up yet. Missing: ${server.missing.join(', ')}.`
  } else if (server.mode !== 'mock') {
    return 'The Research Agent is running in REAL mode. Mock runs are switched off.'
  }
  return null
}

function RecentTable({ rows, view }: { rows: ResearchData['recent']; view: Mode }) {
  const [open, setOpen] = useState<number | null>(null)
  return (
    <div className="tablewrap">
      <table className="tb fit">
        <thead>
          <tr>
            <th scope="col">Company</th>
            <th scope="col">City</th>
            <th scope="col">Type</th>
            <th scope="col">Result</th>
            <th scope="col">Verification</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <Fragment key={row.id}>
              <tr>
                <td>
                  {row.company}
                  <small className="stamp">{formatIST(row.found_at)}</small>
                </td>
                <td>{row.city ?? '—'}</td>
                <td>{row.business_type ?? '—'}</td>
                <td>{row.result}</td>
                <td>
                  <div className="verif">
                    <VerificationBadge mode={view} result={row.result} />
                    {view === 'web' && row.evidence && (
                      <button
                        type="button"
                        className="ghost small"
                        aria-expanded={open === row.id}
                        aria-label={`${open === row.id ? 'Hide' : 'View'} sources for ${row.company}`}
                        onClick={() => setOpen(open === row.id ? null : row.id)}
                      >
                        {open === row.id ? 'Hide sources' : 'View sources'}
                      </button>
                    )}
                  </div>
                </td>
              </tr>
              {view === 'web' && open === row.id && row.evidence && (
                <tr>
                  <td colSpan={5}>
                    <EvidencePanel evidence={row.evidence} />
                  </td>
                </tr>
              )}
            </Fragment>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function Research() {
  const serverMode = useServerMode()
  const [chosen, setChosen] = useState<Mode | null>(null)
  const [searchCity, setSearchCity] = useState('')
  const view: Mode = chosen ?? serverMode.data?.mode ?? 'mock'
  const cities = useSearchCities(view === 'web')
  const [filters, setFilters] = useState<ResearchFilters>(() => {
    const today = istDay(new Date())
    return { from: shiftDay(today, -6), to: today, city: '' }
  })
  const validRange = filters.from <= filters.to
  const query = useResearch(filters, view, validRange && !!serverMode.data)
  const latest = useLatestRun(view).data
  const start = useStartRun()
  const health = useAgentsHealth()

  const h = health.data?.agents.find((x) => x.service === 'research-agent')
  const [tone, status] = !h
    ? ['tone-off', 'No data']
    : !h.healthy
      ? ['tone-bad', 'Down']
      : h.ready
        ? ['tone-ok', 'Healthy']
        : ['tone-warn', 'Not ready']
  const running = start.isPending || latest?.status === 'running'
  const d = query.data
  if (serverMode.isError && !serverMode.data) {
    return <ErrorState error={serverMode.error} onRetry={() => void serverMode.refetch()} />
  }
  if (!serverMode.data) return <Loading />
  const blocker = runBlocker(view, serverMode.data)
  const switchView = (next: Mode) => {
    setChosen(next)
    setFilters({ ...filters, city: '' })
    start.reset()
  }

  return (
    <>
      <Link className="back" to="/agents">
        ← All agents
      </Link>
      <PageHead title="Research Agent" subtitle="Finds freight companies and enriches them into leads." />
      <div className={`modebar ${view}`}>
        <span className={view === 'web' ? 'pill' : 'pill warn'}>{view === 'web' ? 'REAL' : 'MOCK'}</span>
        <span className="small">
          {view === 'web'
            ? 'Companies found on the web and checked against their own websites.'
            : 'Made-up companies for development and testing. None of them are real.'}
        </span>
        <Segmented label="Data shown" options={VIEWS} value={view} onChange={switchView} />
      </div>
      <div className="agentbar">
        <span className={`st ${tone}`}>{status}</span>
        <span className="small mut">
          {latest
            ? `Last run ${formatIST(latest.finished_at ?? latest.started_at)} · ${latest.status.replace('_', ' ')}`
            : 'No runs yet'}
        </span>
        <div className="runbox">
          {view === 'web' && (
            <select
              className="input"
              aria-label="City to search"
              value={searchCity}
              onChange={(e) => setSearchCity(e.target.value)}
            >
              <option value="">Choose a city…</option>
              {cities.data?.map((city) => (
                <option key={city}>{city}</option>
              ))}
            </select>
          )}
          <button
            className="btn"
            disabled={running || !!blocker || (view === 'web' && !searchCity)}
            onClick={() => start.mutate(view === 'web' ? searchCity : undefined)}
          >
            {running ? 'Research running…' : 'Run research now'}
          </button>
        </div>
      </div>
      {blocker && <p className="small mut runnote">{blocker}</p>}
      {start.error && (
        <div className="banner" role="alert">
          {start.error.message}
        </div>
      )}
      {latest?.alert && (
        <div className="banner" role="alert">
          {latest.alert}
        </div>
      )}
      <ResearchFilterBar
        value={filters}
        onChange={setFilters}
        cities={view === 'web' ? (cities.data ?? []) : CITIES}
      />
      {!validRange ? (
        <Empty>The “From” date must be on or before the “To” date.</Empty>
      ) : query.isPending ? (
        <Loading />
      ) : query.isError ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : !d ? null : (
        <>
          <ResearchStats stats={d.stats} />
          <div className="stack">
            <Charts data={d} />
            <section className="card">
              <h3>Recent research</h3>
              {d.recent.length ? (
                <RecentTable rows={d.recent} view={view} />
              ) : (
                <Empty>
                  {view === 'web'
                    ? 'No real companies have been found yet.'
                    : 'No companies match these filters.'}
                </Empty>
              )}
            </section>
          </div>
        </>
      )}
    </>
  )
}
