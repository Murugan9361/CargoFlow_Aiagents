import { useResultPage, useRunSnapshot, useSavedHistory, type SavedSearch } from '../api/research'
import { ErrorState, Loading } from '../components/States'
import { istDay } from '../lib/time'
import { asked } from './leads'
import { stampOf } from './when'
import { Grid, LeadsTable, Tiles, type Tone } from './parts'
import { ReviewGate } from './ReviewGate'

const STATUS: Record<SavedSearch['status'], [Tone, string]> = {
  completed: ['pill', 'Completed'],
  running: ['pill warn', 'Running'],
  failed: ['pill off', 'Failed'],
  budget_stopped: ['pill off', 'Stopped at daily limit'],
}

const when = stampOf

function SearchTable({ searches, onOpen }: { searches: SavedSearch[]; onOpen: (id: number) => void }) {
  if (!searches.length) return <p className="mut">No searches yet. Ask in the chat to start one.</p>
  return (
    <Grid
      head={['Search', 'Place', 'Date', 'Results', 'Status']}
      rows={searches.map((s) => {
        const [tone, label] = STATUS[s.status]
        return {
          key: s.id,
          cells: [
            <button type="button" className="searchlink" onClick={() => onOpen(s.id)}>
              {asked(s)}
            </button>,
            s.query?.world ? 'Worldwide' : [s.query?.area, s.query?.city].filter(Boolean).join(', ') || '—',
            when(s.started_at),
            s.results,
            <span className={tone}>{label}</span>,
          ],
        }
      })}
    />
  )
}

/** What one earlier search saved, as it stands now. */
function SavedResults({ search }: { search: SavedSearch }) {
  const dates = {
    from: istDay(new Date(search.started_at)),
    to: istDay(search.finished_at ? new Date(search.finished_at) : new Date()),
    city: '',
  }
  const options = { q: '', review: 'all' as const, page: 1, run: search.id, size: 100 }
  const saved = useResultPage(dates, 'web', options, search.status === 'running')
  // A search that is still waiting for approval can be approved from here too, days later.
  const snapshot = useRunSnapshot(search.id).data
  if (snapshot?.gate?.open) return <ReviewGate snapshot={snapshot} />
  if (saved.isError) {
    return <ErrorState error={saved.error} onRetry={() => void saved.refetch()} />
  }
  if (!saved.data) return <Loading />
  const rows = saved.data.items.filter((r) => r.result !== 'Duplicate')
  if (!rows.length) return <p className="mut">This search saved no organisations.</p>
  return <LeadsTable rows={rows} />
}

/** The totals, or the list of searches and one of them opened. */
export function SavedSearches({
  view,
  open,
  onOpen,
}: {
  view: 'dashboard' | 'history'
  open?: number
  onOpen: (id?: number) => void
}) {
  const history = useSavedHistory()
  const search = history.data?.searches?.find((s) => s.id === open)
  const data = history.data
  // The opened run's own title, as the server wrote it. The list itself carries none.
  const snapshot = useRunSnapshot(search ? search.id : null).data
  const title = search && ((snapshot?.run_id === search.id && snapshot.query?.title) || asked(search))
  return (
    <section className="card output" aria-label={view === 'dashboard' ? 'Dashboard' : 'Search History'}>
      <h3>
        {view === 'dashboard' ? 'Dashboard' : 'Search History'}
        {search && (
          <small className="mut">
            {' '}
            · {title} · {when(search.started_at)}
          </small>
        )}
      </h3>
      <div className="outputbody" tabIndex={0} key={`${view}-${open}`}>
        {history.isError && !data ? (
          <ErrorState error={history.error} onRetry={() => void history.refetch()} />
        ) : !data ? (
          <Loading />
        ) : view === 'dashboard' ? (
          <>
            <Tiles
              of={[
                ['Total searches', data.totals.searches],
                ['Organisations found', data.totals.organisations],
                ['Verified', data.totals.verified],
                ['Partially verified', data.totals.partial],
                ['Unverified', data.totals.unverified],
                ['Rejected by you', data.totals.rejected],
                ['Approved leads', data.totals.approved],
                ['Sent to Outreach', data.totals.sent],
              ]}
            />
            <h4>Recent search activity</h4>
            <SearchTable searches={data.searches} onOpen={onOpen} />
          </>
        ) : search ? (
          <>
            <button type="button" className="chip" onClick={() => onOpen()}>
              ← All searches
            </button>
            <SavedResults search={search} />
          </>
        ) : (
          <SearchTable searches={data.searches} onOpen={onOpen} />
        )}
      </div>
    </section>
  )
}
