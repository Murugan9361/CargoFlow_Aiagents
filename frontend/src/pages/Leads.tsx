import { Link, useSearchParams } from 'react-router'
import { useLeads } from '../api/queries'
import { STAGES } from '../api/types'
import { PageHead } from '../components/PageHead'
import { ScorePill } from '../components/ScorePill'
import { Empty, ErrorState, Loading } from '../components/States'
import {
  filterLeads,
  paginate,
  sortLeads,
  UNASSIGNED,
  type LeadFilters,
  type SortDir,
  type SortKey,
} from '../lib/leads'
import { BAND_LABELS } from '../lib/score'
import { formatIST } from '../lib/time'

const PAGE_SIZE = 10

const COLUMNS: { key: SortKey; label: string }[] = [
  { key: 'company', label: 'Company' },
  { key: 'city', label: 'City' },
  { key: 'stage', label: 'Stage' },
  { key: 'score', label: 'Score' },
  { key: 'owner', label: 'Owner' },
  { key: 'lastTouchAt', label: 'Last touch' },
]

type Option = { value: string; label: string }
const plain = (values: (string | null)[]): Option[] =>
  [...new Set(values.map((v) => v ?? UNASSIGNED))].sort().map((v) => ({ value: v, label: v }))

export function Leads() {
  const query = useLeads()
  // Filters live in the URL, so a filtered list survives a reload and can be shared.
  const [params, setParams] = useSearchParams()
  const get = (k: string) => params.get(k) ?? ''
  const filters: LeadFilters = {
    search: get('search'),
    stage: get('stage'),
    band: get('band'),
    city: get('city'),
    owner: get('owner'),
    language: get('language'),
  }
  const sortKey: SortKey = COLUMNS.find((c) => c.key === get('sort'))?.key ?? 'lastTouchAt'
  const sortDir: SortDir = get('dir') === 'asc' ? 'asc' : 'desc'

  function update(changes: Record<string, string>) {
    const next = new URLSearchParams(params)
    for (const [k, v] of Object.entries(changes)) {
      if (v) next.set(k, v)
      else next.delete(k)
    }
    if (!('page' in changes)) next.delete('page')
    setParams(next, { replace: true })
  }

  const all = query.data ?? []
  const matching = sortLeads(filterLeads(all, filters), sortKey, sortDir)
  const { items, page, pages } = paginate(matching, Number(get('page') || 1), PAGE_SIZE)

  const selects: { key: keyof LeadFilters; label: string; options: Option[] }[] = [
    { key: 'stage', label: 'Stage', options: STAGES.map((s) => ({ value: s.id, label: s.label })) },
    {
      key: 'band',
      label: 'Score band',
      options: Object.entries(BAND_LABELS).map(([value, label]) => ({ value, label })),
    },
    { key: 'city', label: 'City', options: plain(all.map((l) => l.city)) },
    { key: 'owner', label: 'Owner', options: plain(all.map((l) => l.owner)) },
    { key: 'language', label: 'Language', options: plain(all.map((l) => l.language)) },
  ]

  return (
    <>
      <PageHead title="Leads" subtitle="Freight forwarders, CHAs, NVOCCs and 3PLs in the pipeline" />
      {query.isPending ? (
        <Loading />
      ) : query.isError ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : all.length === 0 ? (
        <Empty>No leads yet. Leads appear here once the Research Agent or an ad brings one in.</Empty>
      ) : (
        <div className="card">
          <div className="filters">
            <label className="field">
              Search
              <input
                className="input"
                type="search"
                placeholder="Company, contact, city"
                value={filters.search}
                onChange={(e) => update({ search: e.target.value })}
              />
            </label>
            {selects.map((s) => (
              <label className="field" key={s.key}>
                {s.label}
                <select
                  className="input"
                  value={filters[s.key]}
                  onChange={(e) => update({ [s.key]: e.target.value })}
                >
                  <option value="">All</option>
                  {s.options.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </label>
            ))}
          </div>
          {matching.length === 0 ? (
            <Empty>
              <p>No leads match these filters.</p>
              <p>
                <button className="ghost" onClick={() => setParams({}, { replace: true })}>
                  Clear filters
                </button>
              </p>
            </Empty>
          ) : (
            <>
              <div className="tablewrap">
                <table className="tb">
                  <thead>
                    <tr>
                      {COLUMNS.map((c) => (
                        <th
                          key={c.key}
                          scope="col"
                          aria-sort={
                            c.key !== sortKey ? undefined : sortDir === 'asc' ? 'ascending' : 'descending'
                          }
                        >
                          <button
                            onClick={() =>
                              update({
                                sort: c.key,
                                dir: c.key === sortKey && sortDir === 'asc' ? 'desc' : 'asc',
                              })
                            }
                          >
                            {c.label} {c.key === sortKey ? (sortDir === 'asc' ? '↑' : '↓') : ''}
                          </button>
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {items.map((l) => (
                      <tr key={l.id}>
                        <td>
                          <Link to={`/leads/${l.id}`}>{l.company}</Link>
                          <div className="small mut">
                            {l.type} · {l.contact.name} · {l.language}
                          </div>
                        </td>
                        <td>{l.city}</td>
                        <td>{STAGES.find((s) => s.id === l.stage)?.label}</td>
                        <td>
                          <ScorePill score={l.score} />
                        </td>
                        <td>{l.owner ?? <span className="mut">{UNASSIGNED}</span>}</td>
                        <td>{formatIST(l.lastTouchAt)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="pager">
                <span className="small mut" aria-live="polite">
                  {matching.length} {matching.length === 1 ? 'lead' : 'leads'} · page {page} of {pages}
                </span>
                <div>
                  <button
                    className="ghost"
                    disabled={page <= 1}
                    onClick={() => update({ page: String(page - 1) })}
                  >
                    Previous
                  </button>
                  <button
                    className="ghost"
                    disabled={page >= pages}
                    onClick={() => update({ page: String(page + 1) })}
                  >
                    Next
                  </button>
                </div>
              </div>
            </>
          )}
        </div>
      )}
    </>
  )
}
