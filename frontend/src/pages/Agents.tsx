import { useEffect, useState } from 'react'
import { Link, useLocation } from 'react-router'
import { AGENTS } from '../api/agents'
import { USE_MOCKS } from '../api/config'
import { useAgentsHealth } from '../api/queries'
import { useResearchSwitch } from '../api/research'
import { PageHead } from '../components/PageHead'
import { Segmented } from '../components/Segmented'
import { Empty, ErrorState, Loading } from '../components/States'
import { mockAgents } from '../mocks/api'

const SWITCH = [
  { value: 'on', label: 'On' },
  { value: 'off', label: 'Off' },
] as const

export function Agents() {
  const query = useAgentsHealth()
  const { hash } = useLocation()
  const [, rerender] = useState(0)
  const research = useResearchSwitch()
  const data = query.data
  const loaded = !!data

  useEffect(() => {
    if (loaded && hash) document.getElementById(hash.slice(1))?.scrollIntoView?.({ block: 'nearest' })
  }, [hash, loaded])

  return (
    <>
      <PageHead title="Agents" subtitle="One service per agent. Health refreshes every 15 seconds." />
      {query.isPending ? (
        <Loading />
      ) : query.isError ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : !data?.agents.length ? (
        <Empty>No agent services reported.</Empty>
      ) : (
        <div className="stack">
          {data.source === 'mock' && (
            <div className="banner" role="status">
              The gateway isn’t connected, so health below is sample data.
            </div>
          )}
          <div className="agents">
            {AGENTS.map((agent, i) => {
              const h = data.agents.find((x) => x.service === agent.service)
              const [tone, status] = !h
                ? ['tone-off', 'No data']
                : !h.healthy
                  ? ['tone-bad', 'Down']
                  : h.ready
                    ? ['tone-ok', 'Healthy']
                    : ['tone-warn', 'Not ready']
              return (
                <section
                  key={agent.id}
                  id={agent.service}
                  className={hash === `#${agent.service}` ? 'card agent focused' : 'card agent'}
                  aria-label={agent.name}
                >
                  <div className="head">
                    <span className="num">{i + 1}</span>
                    <h3>{agent.name}</h3>
                    <span className={`st ${tone}`}>{status}</span>
                  </div>
                  <div className="stats">
                    <div>
                      <small>Health check</small>
                      <b>{h?.latency_ms != null ? `${Math.round(h.latency_ms)} ms` : '—'}</b>
                    </div>
                    <div>
                      <small>Health source</small>
                      <b>{data.source === 'gateway' ? 'Live' : 'Sample'}</b>
                    </div>
                    <div>
                      <small>Last run (sample)</small>
                      <b>{mockAgents.lastRun(i)}</b>
                    </div>
                    <div>
                      <small>Queue size (sample)</small>
                      <b>{mockAgents.queueSize(i)}</b>
                    </div>
                  </div>
                  <Link className="btn open" to={`/agents/${agent.id}`}>
                    Open dashboard
                  </Link>
                  <Segmented
                    label={`${agent.name} on or off`}
                    options={SWITCH}
                    value={
                      (
                        agent.id === 'research' && research.live
                          ? research.enabled !== false
                          : mockAgents.isEnabled(i)
                      )
                        ? 'on'
                        : 'off'
                    }
                    disabled={agent.id === 'research' && research.live ? research.busy : !USE_MOCKS}
                    onChange={(v) => {
                      if (agent.id === 'research' && research.live) return research.set(v === 'on')
                      mockAgents.setEnabled(i, v === 'on')
                      rerender((n) => n + 1)
                    }}
                  />
                </section>
              )
            })}
          </div>
          <p className="small mut">
            {USE_MOCKS
              ? research.live
                ? 'The Research Agent switch is live. The other switches are a preview until their backends support it.'
                : 'The On / Off switch is a preview here. Sign in to the gateway to switch the Research Agent for real.'
              : 'The On / Off switch is disabled until the backend supports it.'}
          </p>
        </div>
      )}
    </>
  )
}
