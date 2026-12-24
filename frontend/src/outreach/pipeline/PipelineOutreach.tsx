/**
 * The Outreach Agent body: one nav bar with 11 tabs on one live data service. The chat is the app's standard
 * agent chat panel on the right, as for every other agent.
 * The active tab lives in the URL (?tab=) so a refresh, a link and the back button work. Badges are counted
 * from the loaded data and show 0 when empty; a lead is counted in one stage tab only.
 */
import { Loading } from '../../components/States'
import { TABS, useOutreach, type PipelineTab } from './DataContext'
import { counts } from './model'
import { AutomationPage } from './pages/AutomationPage'
import { BatchesPage } from './pages/BatchesPage'
import { DashboardPage } from './pages/DashboardPage'
import { DraftsPage } from './pages/DraftsPage'
import { EventsPage } from './pages/EventsPage'
import { LeadsPage } from './pages/LeadsPage'
import { BouncedPage, NoReplyPage, ViewedPage } from './pages/OutcomePages'
import { HandoffPage, WhatsAppPage } from './pages/RoutingPages'
import { useSubmissions } from './submissions'
import './pipeline.css'

type Counts = ReturnType<typeof counts>
const BADGE: Record<PipelineTab, { count: (c: Counts) => number; note: string }> = {
  dashboard: { count: (c) => c.leads, note: 'leads in total' },
  leads: { count: (c) => c.leads, note: 'leads' },
  drafts: { count: (c) => c.drafts, note: 'leads with a draft waiting' },
  batches: { count: (c) => c.waitingBatches, note: 'batches and submissions waiting for approval' },
  automation: { count: (c) => c.automation, note: 'leads approved, not sent yet' },
  events: { count: (c) => c.events, note: 'events' },
  'no-reply': { count: (c) => c.noReply, note: 'leads waiting for a reply' },
  bounced: { count: (c) => c.bounced, note: 'leads bounced' },
  viewed: { count: (c) => c.viewed, note: 'leads not interested' },
  handoff: { count: (c) => c.handoff, note: 'leads handed off' },
  whatsapp: { count: (c) => c.whatsapp, note: 'leads with the WhatsApp Agent' },
}

export function PipelineOutreach() {
  const { data, state, error, refresh, tab, go } = useOutreach()
  const c = data ? counts(data) : null
  // Submissions from the Research Agent waiting for a person count on the Sector Batches tab, with the batches.
  const waitingSubmissions = (useSubmissions().data ?? []).filter((s) => s.awaiting > 0).length

  return (
    <div className="os">
      <div className="os-main">
        <nav className="os-tabs" aria-label="Outreach sections">
          {TABS.map((t, i) => {
            const n = c ? BADGE[t.value].count(c) + (t.value === 'batches' ? waitingSubmissions : 0) : null
            return (
              <button
                key={t.value}
                type="button"
                className={t.value === tab ? 'on' : ''}
                aria-current={t.value === tab ? 'page' : undefined}
                onClick={() => go(t.value)}
              >
                <span className="os-tab-no">{i + 1}</span>
                {t.label}
                <span
                  className="os-badge"
                  aria-label={n === null ? 'loading' : `${n} ${BADGE[t.value].note}`}
                >
                  {n === null ? '-' : n}
                </span>
              </button>
            )
          })}
        </nav>

        {state === 'loading' && <Loading />}
        {state === 'error' && (
          <div className="ob-note ob-note-bad os-unavailable" role="alert">
            <div>
              <b>Live data unavailable</b>
              <p className="small">{error}</p>
            </div>
            <div className="ob-actions">
              <button type="button" className="btn" onClick={() => void refresh()}>
                Retry
              </button>
            </div>
          </div>
        )}
        {state === 'ready' && data && (
          <>
            {tab === 'dashboard' && <DashboardPage />}
            {tab === 'leads' && <LeadsPage />}
            {tab === 'drafts' && <DraftsPage />}
            {tab === 'batches' && <BatchesPage />}
            {tab === 'automation' && <AutomationPage />}
            {tab === 'events' && <EventsPage />}
            {tab === 'no-reply' && <NoReplyPage />}
            {tab === 'bounced' && <BouncedPage />}
            {tab === 'viewed' && <ViewedPage />}
            {tab === 'handoff' && <HandoffPage />}
            {tab === 'whatsapp' && <WhatsAppPage />}
          </>
        )}
      </div>
    </div>
  )
}
