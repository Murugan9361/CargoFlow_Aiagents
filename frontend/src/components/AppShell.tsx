import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { Link, NavLink, Outlet, useLocation, useMatch } from 'react-router'
import { useMockMode } from '../api/ads'
import { AGENTS } from '../api/agents'
import { useAgentsHealth } from '../api/queries'
import { clearSession, useSession } from '../auth/session'
import { ChatPanel } from '../chat/ChatPanel'
import { ErrorBoundary } from './ErrorBoundary'
import { istDate, istGreeting } from '../lib/time'

/** The buttons Outreach's chat offers before its first answer; after that the agent sets them from what has arrived. */
const OUTREACH_STARTERS = ['Collect the data from research', 'Show events']

/** The menu in named groups: each group heading says what the links under it are for. */
const NAV_GROUPS = [
  { name: 'Overview', items: [{ to: '/', icon: '▦', label: 'Dashboard' }] },
  {
    name: 'Sales',
    items: [
      { to: '/leads', icon: '☰', label: 'Leads' },
      { to: '/pipeline', icon: '⇄', label: 'Pipeline' },
      { to: '/handoffs', icon: '➜', label: 'Handoff queue' },
    ],
  },
  {
    name: 'Agents',
    items: [
      { to: '/flow', icon: '⎇', label: 'Agent flow' },
      { to: '/agents', icon: '◉', label: 'Agents' },
    ],
  },
  {
    name: 'Review',
    items: [
      { to: '/approvals', icon: '✓', label: 'Approvals' },
      { to: '/compliance', icon: '◆', label: 'Compliance' },
    ],
  },
  {
    name: 'Setup',
    items: [
      { to: '/connect', icon: '⊕', label: 'Connect' },
      { to: '/knowledge-base', icon: '▤', label: 'Knowledge base' },
      { to: '/settings', icon: '⚙︎', label: 'Settings' },
    ],
  },
]

function initialTheme(): 'light' | 'dark' {
  return localStorage.getItem('cargoflow.theme') === 'dark' ? 'dark' : 'light'
}

function AgentLinks() {
  const location = useLocation()
  const health = useAgentsHealth()
  return (
    <ul className="sub" id="agent-list">
      {AGENTS.map((agent, i) => {
        const h = health.data?.agents.find((x) => x.service === agent.service)
        const tone = !h ? 'tone-off' : !h.healthy ? 'tone-bad' : h.ready ? 'tone-ok' : 'tone-warn'
        const active = location.pathname === `/agents/${agent.id}`
        return (
          <li key={agent.id}>
            <Link to={`/agents/${agent.id}`} className={active ? 'active' : ''}>
              <span className="k">{i + 1}</span>
              {agent.name}
              <span className={`dot ${tone}`} aria-hidden="true" />
            </Link>
          </li>
        )
      })}
    </ul>
  )
}

export function AppShell() {
  const session = useSession()
  const client = useQueryClient()
  const [theme, setTheme] = useState(initialTheme)
  const [agentsOpen, setAgentsOpen] = useState(false)
  const [now, setNow] = useState(() => new Date())
  const { pathname } = useLocation()
  const matched = useMatch('/agents/:id')?.params.id
  // Signed in, the Ad Agent page fills the chat column itself, so it can ask about the ad it is building.
  const mockAds = useMockMode()
  // The Research page places its own chat on the left, so the shell does not add one.
  const chatWith = AGENTS.find((a) => a.id === matched && a.id !== 'research')?.id
  const ownChat = chatWith === 'ad' && !mockAds

  useEffect(() => {
    document.documentElement.dataset.theme = theme
    localStorage.setItem('cargoflow.theme', theme)
  }, [theme])

  useEffect(() => {
    const timer = setInterval(() => setNow(new Date()), 60_000)
    return () => clearInterval(timer)
  }, [])

  const name = session?.mode === 'gateway' ? session.email : 'Demo user'
  const dark = theme === 'dark'

  return (
    <div className={chatWith ? 'app has-chat' : 'app'}>
      <header className="hdr">
        <div className="logo">
          <i>C</i>
          <span>Cargoflow</span>
        </div>
        <time>{istDate(now)}</time>
        <div className="who">
          <div className="avatar" aria-hidden="true">
            {name.slice(0, 2).toUpperCase()}
          </div>
          <div>
            <b>
              <span className="greet">{istGreeting(now)}, </span>
              {name.split('@')[0]}
            </b>
            <span className="role">{session?.mode === 'gateway' ? 'Admin' : 'Mock login'}</span>
          </div>
        </div>
        <button
          className="hb"
          aria-label="Log out"
          onClick={() => {
            clearSession()
            client.clear()
          }}
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9" />
          </svg>
          <span>Log out</span>
        </button>
        <button
          className="hb"
          aria-label={dark ? 'Switch to light theme' : 'Switch to dark theme'}
          onClick={() => setTheme(dark ? 'light' : 'dark')}
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            {dark ? (
              <>
                <circle cx="12" cy="12" r="4" />
                <path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" />
              </>
            ) : (
              <path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" />
            )}
          </svg>
        </button>
      </header>
      <nav className="side" aria-label="Main">
        {NAV_GROUPS.map((group) => (
          <div key={group.name} className="navgroup" role="group" aria-labelledby={`nav-${group.name}`}>
            <h2 id={`nav-${group.name}`} className="navhead">
              {group.name}
            </h2>
            {group.items.map((item) =>
              item.to === '/agents' ? (
                <div key={item.to} style={{ display: 'contents' }}>
                  <div className="navrow">
                    <NavLink className="nav" to={item.to}>
                      <span aria-hidden="true">{item.icon}</span>
                      {item.label}
                    </NavLink>
                    <button
                      className="caret"
                      aria-expanded={agentsOpen}
                      aria-controls="agent-list"
                      aria-label={agentsOpen ? 'Hide agent list' : 'Show agent list'}
                      onClick={() => setAgentsOpen(!agentsOpen)}
                    >
                      <span aria-hidden="true">{agentsOpen ? '▴' : '▾'}</span>
                    </button>
                  </div>
                  {agentsOpen && <AgentLinks />}
                </div>
              ) : (
                <NavLink key={item.to} className="nav" to={item.to} end={item.to === '/'}>
                  <span aria-hidden="true">{item.icon}</span>
                  {item.label}
                </NavLink>
              ),
            )}
          </div>
        ))}
      </nav>
      <main className="main">
        <ErrorBoundary label="This page" resetKey={pathname}>
          <Outlet />
        </ErrorBoundary>
      </main>
      {chatWith && !ownChat && (
        <ErrorBoundary label="The chat" resetKey={chatWith}>
          <ChatPanel
            key={chatWith}
            agent={chatWith}
            noDemo={chatWith === 'outreach'}
            followUpButtons={chatWith === 'outreach' ? OUTREACH_STARTERS : undefined}
          />
        </ErrorBoundary>
      )}
    </div>
  )
}
