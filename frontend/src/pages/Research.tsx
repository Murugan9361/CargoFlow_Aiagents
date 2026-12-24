import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router'
import {
  runOf,
  useRefreshWhenFinished,
  useRunChat,
  useRunEvents,
  useRunSnapshot,
  useSessionRuns,
  useServerMode,
  type PanelTarget,
  type ServerMode,
} from '../api/research'
import { ErrorBoundary } from '../components/ErrorBoundary'
import { PageHead } from '../components/PageHead'
import { ErrorState, Loading } from '../components/States'
import { ApprovalPrompt } from '../research/ApprovalPrompt'
import { Batches } from '../research/Batches'
import { ApprovalWhere } from '../research/ApprovalWhere'
import { BlockedCountries } from '../research/BlockedCountries'
import { ModelBanner } from '../research/ModelBanner'
import type { Module } from '../research/modules'
import { ResearchOutput } from '../research/ResearchOutput'
import { Funnel } from '../research/Funnel'
import { RequestCard } from '../research/RequestCard'
import { CHAT_KEY, ResearchChat } from '../research/ResearchChat'
import { RunHeader } from '../research/RunHeader'
import { RunSteps } from '../research/RunSteps'
import { SavedSearches } from '../research/SavedSearches'
import { GREETING } from '../research/greeting'
import { asked } from '../research/leads'
import { ViewTabs, type View } from '../research/ViewTabs'

const TAB_KEY = 'research.tab'
const TAB_NAME: Record<View, string> = { chat: 'Chat', dashboard: 'Dashboard', history: 'Search History' }

function readTab(): { view: View; open?: number } | undefined {
  try {
    const saved = JSON.parse(sessionStorage.getItem(TAB_KEY) ?? 'null')
    return ['chat', 'dashboard', 'history'].includes(saved?.view) ? saved : undefined
  } catch {
    return undefined
  }
}

/** Why a search can't be run, or null if it can. */
function blocked(server: ServerMode): string | null {
  if (server.mode !== 'web') return 'Real search is switched off on the server.'
  if (server.missing.length) return `Real search is not set up yet. Missing: ${server.missing.join(', ')}.`
  return null
}

export function Research({ initialView = 'chat' }: { initialView?: View }) {
  const serverMode = useServerMode()
  const [sessionId, setSessionId] = useState<string | null>(() => sessionStorage.getItem(CHAT_KEY))
  /*
   * What the left panel shows is decided by the newest chat reply, never by whichever run came before it:
   *   a reply about a run          -> that run, with its own title;
   *   a reply with no run but a request (a question is open, or it could not start) -> the request card;
   *   any other reply (an answer, help) -> no change.
   * null: no reply has decided yet, so the panel shows the chat session's newest run, if it has one.
   * undefined: the stored conversation is still being read, so nothing is shown yet.
   */
  const [target, setTarget] = useState<PanelTarget | null | undefined>(() =>
    sessionStorage.getItem(CHAT_KEY) ? undefined : null,
  )
  const sessionRuns = useSessionRuns(sessionId).data
  const runId =
    target === undefined
      ? undefined
      : target === null
        ? sessionRuns?.[0]?.id
        : target.kind === 'run'
          ? target.runId
          : undefined
  const read = useRunSnapshot(runId ?? null)
  // Only this run's own state is ever shown: a snapshot of another run is not used while this one loads.
  const snapshot = Array.isArray(read.data?.stages) && read.data.run_id === runId ? read.data : undefined
  // A run the chat opened from another session is not in this session's list: its own snapshot describes it.
  const latest =
    runId === undefined
      ? undefined
      : (sessionRuns?.find((r) => r.id === runId) ?? (snapshot ? runOf(snapshot) : undefined))
  const request = target?.kind === 'request' ? target.request : undefined
  useRefreshWhenFinished(latest)
  // The step cards and rows follow the run as it happens, with no refresh.
  useRunEvents(latest?.id ?? null, latest?.status === 'running')
  // "New chat" also remounts the approval, so an old confirmation does not carry over.
  const [chat, setChat] = useState(0)
  // The module clicked, for the search it was clicked on. A new search goes back to following along.
  const [picked, setPicked] = useState<{ run?: number; module: Module }>()

  // The tab chosen, and the earlier search opened in it. It survives a reload; a new request goes back to chat.
  const [chosen, setChosen] = useState<{ view: View; open?: number } | undefined>(readTab)
  const seen = useRef<number | undefined>(undefined)
  useEffect(() => {
    if (latest?.id === undefined) return
    if (seen.current !== undefined && seen.current !== latest.id) setChosen(undefined)
    seen.current = latest.id
  }, [latest?.id])
  useEffect(() => {
    if (chosen) sessionStorage.setItem(TAB_KEY, JSON.stringify(chosen))
    else sessionStorage.removeItem(TAB_KEY)
  }, [chosen])
  const restored = useRunChat(chosen?.view === 'history' ? chosen.open : undefined, latest?.query ?? null)

  const follow = useCallback((next: PanelTarget | null, live: boolean) => {
    if (live) {
      if (!next) return
      setTarget(next)
      // A request that has no run yet is shown in the chat view, where its question is.
      if (next.kind === 'request') setChosen(undefined)
    } else {
      // The stored conversation has been read. A reply that arrived meanwhile has the last word.
      setTarget((now) => (now === undefined ? next : now))
    }
  }, [])
  const onSession = useCallback((id: string | null) => {
    setSessionId(id)
    if (id === null) setTarget(null) // New chat: the panel starts empty
  }, [])

  if (serverMode.isError && !serverMode.data) {
    return <ErrorState error={serverMode.error} onRetry={() => void serverMode.refetch()} />
  }
  if (!serverMode.data) return <Loading />
  const blocker = blocked(serverMode.data)
  const running = snapshot?.stages.find((x) => x.state === 'running' || x.state === 'failed')
  const following: Module = !latest
    ? 'query'
    : (running?.key ?? (latest.status === 'completed' ? 'review' : 'discover'))
  const module = picked && picked.run === latest?.id ? picked.module : following
  const current = chosen
  const view = current?.view ?? initialView
  const show = (next: View, open?: number) => setChosen({ view: next, open })
  const title = latest ? snapshot?.query?.title || asked(latest) : undefined
  const opening = !latest && !request && (target === undefined || (runId !== undefined && !read.isError))
  const failed =
    !latest && runId !== undefined && read.isError
      ? `Run ${runId} could not be opened. ${read.error.message}`
      : null
  // What a broken panel belongs to: this tab, the earlier search opened in it, and this run. A new run, another
  // search or another tab clears the error, so a good state is never stuck behind an old one.
  const scope = `${view}:${current?.open ?? ''}:${latest?.id ?? (request ? 'request' : 'none')}`

  return (
    <div className="researchpage">
      <div className={`research view-${view}`}>
        <div className="research-head">
          <Link className="back" to="/agents">
            ← All agents
          </Link>
          <PageHead title="Research Agent" subtitle="Ask in the chat. You decide what goes to Outreach." />
          <ViewTabs view={view} onSelect={(next) => show(next)} />
        </div>
        <div className="research-results">
          <ModelBanner />
          {blocker && (
            <div className="banner" role="alert">
              {blocker}
            </div>
          )}
          {/* Each tab and each panel has its own boundary: one broken panel shows its own card and the rest works. */}
          <ErrorBoundary label={`The ${TAB_NAME[view]} tab`} resetKey={scope}>
            {view === 'chat' ? (
              <>
                <ErrorBoundary label="The request" resetKey={scope}>
                  {request ? (
                    <RequestCard request={request} />
                  ) : (
                    <RunHeader run={latest ?? null} snapshot={snapshot} opening={opening} failed={failed} />
                  )}
                </ErrorBoundary>
                <ErrorBoundary label="The stage cards" resetKey={scope}>
                  <RunSteps
                    run={latest ?? null}
                    snapshot={snapshot}
                    selected={module}
                    onSelect={(chosen) => setPicked({ run: latest?.id, module: chosen })}
                  />
                </ErrorBoundary>
                <ErrorBoundary label="The funnel" resetKey={scope}>
                  <Funnel snapshot={snapshot} />
                </ErrorBoundary>
                <ErrorBoundary label="The batches" resetKey={scope}>
                  <Batches snapshot={snapshot} />
                </ErrorBoundary>
                <ErrorBoundary label="The results" resetKey={`${scope}:${module}`}>
                  <ResearchOutput run={latest ?? null} module={module} title={title} />
                </ErrorBoundary>
              </>
            ) : (
              <>
                <ErrorBoundary label="Search History" resetKey={scope}>
                  <SavedSearches view={view} open={current?.open} onOpen={(id) => show('history', id)} />
                </ErrorBoundary>
                {view === 'dashboard' && (
                  <>
                    <ErrorBoundary label="Where approval happens" resetKey={scope}>
                      <ApprovalWhere />
                    </ErrorBoundary>
                    <ErrorBoundary label="Blocked countries" resetKey={scope}>
                      <BlockedCountries />
                    </ErrorBoundary>
                  </>
                )}
              </>
            )}
          </ErrorBoundary>
        </div>
        <div className="research-chat">
          {/* If the chat breaks, the panel on the left stops waiting for it and shows the session's newest run. */}
          <ErrorBoundary
            label="The chat"
            resetKey={sessionId ?? 'new'}
            onError={() => setTarget((now) => (now === undefined ? null : now))}
          >
            <ResearchChat
              greeting={GREETING}
              keylessNote="No API key set for the Research Agent"
              restored={restored}
              onSession={onSession}
              onReset={() => setChat((n) => n + 1)}
              onPanel={follow}
              footerKey={latest ? `${latest.id}-${latest.status}` : undefined}
              footer={latest && <ApprovalPrompt key={`${latest.id}-${chat}`} run={latest} />}
            />
          </ErrorBoundary>
        </div>
      </div>
    </div>
  )
}
