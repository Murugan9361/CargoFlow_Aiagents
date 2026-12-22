import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router'
import {
  useRefreshWhenFinished,
  useRunChat,
  useRunEvents,
  useRunSnapshot,
  useSessionRun,
  useServerMode,
  type ServerMode,
} from '../api/research'
import { ChatPanel } from '../chat/ChatPanel'
import { ErrorBoundary } from '../components/ErrorBoundary'
import { PageHead } from '../components/PageHead'
import { ErrorState, Loading } from '../components/States'
import { ApprovalPrompt } from '../research/ApprovalPrompt'
import type { Module } from '../research/modules'
import { ResearchOutput } from '../research/ResearchOutput'
import { RunHeader } from '../research/RunHeader'
import { RunSteps } from '../research/RunSteps'
import { SavedSearches } from '../research/SavedSearches'
import { GREETING } from '../research/greeting'
import { ViewTabs, type View } from '../research/ViewTabs'

const TAB_KEY = 'research.tab'
const CHAT_KEY = 'cargoflow.chat.research'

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
  // The left panel belongs to the chat on the right: one chat session, one run.
  const [sessionId, setSessionId] = useState<string | null>(() => sessionStorage.getItem(CHAT_KEY))
  const latest = useSessionRun(sessionId).data ?? undefined
  const fetched = useRunSnapshot(latest?.id ?? null).data
  const snapshot = Array.isArray(fetched?.stages) ? fetched : undefined
  useRefreshWhenFinished(latest)
  // The step cards and rows follow the run as it happens, with no refresh.
  useRunEvents(latest?.id ?? null, latest?.status === 'running')
  // "New chat" also remounts the approval, so an old confirmation does not carry over.
  const [chat, setChat] = useState(0)
  // The module clicked, for the search it was clicked on. A new search goes back to following along.
  const [picked, setPicked] = useState<{ run?: number; module: Module }>()

  // The tab chosen, and the earlier search opened in it. It survives a reload; a new search goes back to chat.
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

  if (serverMode.isError && !serverMode.data) {
    return <ErrorState error={serverMode.error} onRetry={() => void serverMode.refetch()} />
  }
  if (!serverMode.data) return <Loading />
  const blocker = blocked(serverMode.data)
  const running = snapshot?.stages.find((x) => x.state === 'running' || x.state === 'failed')
  const following: Module = !latest ? 'query' : (running?.key ?? (latest.status === 'completed' ? 'review' : 'discover'))
  const module = picked && picked.run === latest?.id ? picked.module : following
  const current = chosen
  const view = current?.view ?? initialView
  const show = (next: View, open?: number) => setChosen({ view: next, open })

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
          {blocker && (
            <div className="banner" role="alert">
              {blocker}
            </div>
          )}
          {view === 'chat' ? (
            <>
              <RunHeader run={latest ?? null} snapshot={snapshot} />
              <RunSteps
                run={latest ?? null}
                snapshot={snapshot}
                selected={module}
                onSelect={(chosen) => setPicked({ run: latest?.id, module: chosen })}
              />
              <ResearchOutput run={latest ?? null} module={module} />
            </>
          ) : (
            <SavedSearches view={view} open={current?.open} onOpen={(id) => show('history', id)} />
          )}
        </div>
        <div className="research-chat">
          <ErrorBoundary label="The chat">
            <ChatPanel
              agent="research"
              plain
              greeting={GREETING}
              keylessNote="No API key set for the Research Agent"
              restored={restored}
              onSession={setSessionId}
              onReset={() => setChat((n) => n + 1)}
              footerKey={latest ? `${latest.id}-${latest.status}` : undefined}
              footer={latest && <ApprovalPrompt key={`${latest.id}-${chat}`} run={latest} />}
            />
          </ErrorBoundary>
        </div>
      </div>
    </div>
  )
}
