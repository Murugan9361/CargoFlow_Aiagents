import { useState } from 'react'
import { Link } from 'react-router'
import { useLatestRun, useRefreshWhenFinished, useServerMode, type ServerMode } from '../api/research'
import { ChatPanel } from '../chat/ChatPanel'
import { ErrorBoundary } from '../components/ErrorBoundary'
import { PageHead } from '../components/PageHead'
import { ErrorState, Loading } from '../components/States'
import { ApprovalPrompt } from '../research/ApprovalPrompt'
import type { Module } from '../research/modules'
import { ResearchOutput } from '../research/ResearchOutput'
import { RunSteps } from '../research/RunSteps'
import { SavedSearches } from '../research/SavedSearches'
import { GREETING, useGuide } from '../research/useGuide'
import { ViewTabs, type View } from '../research/ViewTabs'

/** Why a search can't be run, or null if it can. */
function blocked(server: ServerMode): string | null {
  if (server.mode !== 'web') return 'Real search is switched off on the server.'
  if (server.missing.length) return `Real search is not set up yet. Missing: ${server.missing.join(', ')}.`
  return null
}

export function Research() {
  const serverMode = useServerMode()
  const latest = useLatestRun('web').data
  useRefreshWhenFinished(latest)
  const guide = useGuide()
  // "New chat" also remounts the approval, so an old confirmation does not carry over.
  const [chat, setChat] = useState(0)
  // The module clicked, for the search it was clicked on. A new search goes back to following along.
  const [picked, setPicked] = useState<{ run?: number; module: Module }>()

  // The tab chosen, and the earlier search opened in it. A new search goes back to the chat tab.
  const [chosen, setChosen] = useState<{ run?: number; view: View; open?: number }>()

  if (serverMode.isError && !serverMode.data) {
    return <ErrorState error={serverMode.error} onRetry={() => void serverMode.refetch()} />
  }
  if (!serverMode.data) return <Loading />
  const blocker = blocked(serverMode.data)
  const following = !latest
    ? 'discover'
    : latest.status === 'completed'
      ? 'prepare'
      : latest.stage || 'discover'
  const module = picked && picked.run === latest?.id ? picked.module : following
  const current = chosen && chosen.run === latest?.id ? chosen : undefined
  const view = current?.view ?? 'chat'
  const show = (next: View, open?: number) => setChosen({ run: latest?.id, view: next, open })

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
              <RunSteps
                run={latest ?? null}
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
              keylessNote="No AI key: fixed rules read your message"
              answer={guide.answer}
              suggestions={guide.suggestions}
              onReset={() => {
                guide.reset()
                setChat((n) => n + 1)
              }}
              footerKey={latest ? `${latest.id}-${latest.status}` : undefined}
              footer={latest && <ApprovalPrompt key={`${latest.id}-${chat}`} run={latest} />}
            />
          </ErrorBoundary>
        </div>
      </div>
    </div>
  )
}
