/** The WhatsApp Agent page as a dashboard: the chat box first, other screens from the menu on top. */
import { useQuery } from '@tanstack/react-query'
import { animate, motion, MotionConfig, useReducedMotion } from 'motion/react'
import { useEffect, useState, type ReactNode } from 'react'
import { gateway } from '../api/client'
import { activeOn, daysAgo } from '../api/day'
import { useLeadFilter } from '../api/leadFilter'
import { ALL_LEADS, filterLeads } from '../api/whatsapp'
import { AgentContent } from './AgentContent'
import { LeadAssist } from './LeadAssist'
import { LeadInputs } from './LeadInputs'
import { LiveChat } from './LiveChat'
import { LeadCard, type Progress } from './LeadProgress'

type Period = 'new_today' | 'new_yesterday' | 'new_month' | 'new_year'
type View =
  | 'chat'
  | 'dashboard'
  | 'interested'
  | 'not_interested'
  | 'all'
  | 'ai'
  | 'inputs'
  | 'faqs'
  | 'reports'
  | Period

export const notInterested = (lead: Progress) =>
  lead.state === 'declined' || lead.state === 'opted_out' || lead.interest === 'low'
export const interested = (lead: Progress) =>
  !notInterested(lead) &&
  (lead.destination !== null || lead.interest === 'high' || lead.interest === 'medium')

/** New leads by the day they arrived: title, then the first and last "days ago" that count. */
const PERIODS: [Period, string, number, number][] = [
  ['new_today', 'Today', 0, 0],
  ['new_yesterday', 'Yesterday', 1, 1],
  ['new_month', 'Last 30 days', 0, 29],
  ['new_year', 'Last 1 year', 0, 364],
]
const arrived = (leads: Progress[], from: number, to: number) =>
  leads.filter((l) => {
    const ago = daysAgo(l.created_at)
    return ago >= from && ago <= to
  })

const STAGES = ['Input received', 'Input analysed', 'Contacted', 'Greeting sent', 'Followed up', 'Passed on']
const enter = { initial: { opacity: 0, y: 16 }, animate: { opacity: 1, y: 0 } }

function CountUp({ value }: { value: number }) {
  const still = useReducedMotion()
  const [shown, setShown] = useState(0)
  useEffect(() => {
    if (still) return
    const run = animate(0, value, { duration: 0.8, onUpdate: (n) => setShown(Math.round(n)) })
    return () => run.stop()
  }, [value, still])
  return <b>{still ? value : shown}</b>
}

function Bar({ label, count, total, bad }: { label: string; count: number; total: number; bad?: boolean }) {
  return (
    <div className={`wa-bar ${bad ? 'bad' : ''}`}>
      <span className="small">{label}</span>
      <div>
        <motion.i
          initial={{ width: 0 }}
          animate={{ width: `${total ? (count / total) * 100 : 0}%` }}
          transition={{ duration: 0.9, ease: 'easeOut' }}
        />
      </div>
      <b className="small">{count}</b>
    </div>
  )
}

function Overview({ leads, open }: { leads: Progress[]; open: (view: View) => void }) {
  const keen = leads.filter(interested).length
  const cold = leads.filter(notInterested).length
  const tiles: [string, number, View][] = [
    ['All leads', leads.length, 'all'],
    ['Active today', leads.filter((l) => activeOn(l.updated_at, new Date())).length, 'chat'],
    ['Interested', keen, 'interested'],
    ['Not interested', cold, 'not_interested'],
  ]
  return (
    <>
      <div className="wa-tiles">
        {tiles.map(([label, value, view], i) => (
          <motion.button
            key={label}
            type="button"
            {...enter}
            transition={{ delay: i * 0.08 }}
            whileHover={{ y: -4 }}
            whileTap={{ scale: 0.97 }}
            onClick={() => open(view)}
          >
            <span className="small mut">{label}</span>
            <CountUp value={value} />
          </motion.button>
        ))}
      </div>
      <section aria-label="New leads">
        <h4 className="wa-sub">New leads</h4>
        <div className="wa-tiles">
          {PERIODS.map(([view, label, from, to], i) => (
            <motion.button
              key={view}
              type="button"
              {...enter}
              transition={{ delay: 0.2 + i * 0.08 }}
              whileHover={{ y: -4 }}
              whileTap={{ scale: 0.97 }}
              onClick={() => open(view)}
            >
              <span className="small mut">{label}</span>
              <CountUp value={arrived(leads, from, to).length} />
            </motion.button>
          ))}
        </div>
      </section>
      <div className="grid2">
        <motion.section className="card" {...enter} transition={{ delay: 0.3 }}>
          <h3>Stages reached</h3>
          {STAGES.map((label, i) => (
            <Bar
              key={label}
              label={label}
              count={leads.filter((l) => l.steps[i] === 'done').length}
              total={leads.length}
            />
          ))}
        </motion.section>
        <motion.section className="card" {...enter} transition={{ delay: 0.4 }}>
          <h3>Interest</h3>
          <Bar label="Interested" count={keen} total={leads.length} />
          <Bar label="Still unknown" count={leads.length - keen - cold} total={leads.length} />
          <Bar label="Not interested" count={cold} total={leads.length} bad />
          <p className="small mut">
            Interested: passed to calling or a salesperson, or showing interest. Not interested: declined,
            opted out or low interest.
          </p>
        </motion.section>
      </div>
    </>
  )
}

function Messages({ id }: { id: number }) {
  const chat = useQuery({
    queryKey: ['whatsapp-conversation', id],
    refetchInterval: 10_000,
    queryFn: () =>
      gateway.pending<{ messages?: { id: number; direction: string; text: string }[] }>(
        `/api/whatsapp/conversations/${id}`,
      ),
  })
  const messages = chat.data?.messages ?? []
  if (!messages.length) return null
  return (
    <section className="card" aria-label="Conversation">
      <h3>Conversation</h3>
      <div className="wa-chat">
        {messages.map((m, i) => (
          <motion.p
            key={m.id}
            className={`wa-msg ${m.direction}`}
            {...enter}
            transition={{ delay: Math.min(i, 10) * 0.05 }}
          >
            {m.text}
          </motion.p>
        ))}
      </div>
    </section>
  )
}

/** The list on the left, the picked lead on the right. */
function Inbox({ leads, title }: { leads: Progress[]; title: string }) {
  const [filter, set] = useLeadFilter()
  const [picked, setPicked] = useState<number | null>(null)
  const current = leads.find((l) => l.id === picked) ?? leads[0]
  const filtered = filter.status !== 'all' || filter.language !== 'any' || !!filter.search?.trim()

  return (
    <div className="wa-split">
      <div className="wa-list">
        <h3>
          {title} ({leads.length})
        </h3>
        <input
          className="input"
          type="search"
          aria-label="Find a lead"
          placeholder="Name or phone"
          value={filter.search ?? ''}
          onChange={(e) => set({ search: e.target.value })}
        />
        {filtered && (
          <button type="button" className="chip" onClick={() => set(ALL_LEADS)}>
            Clear filter
          </button>
        )}
        {leads.length === 0 && <p className="small mut">No leads here.</p>}
        <ul>
          {leads.map((lead, i) => (
            <motion.li
              key={lead.id}
              initial={{ opacity: 0, x: -20 }}
              animate={{ opacity: 1, x: 0 }}
              transition={{ delay: Math.min(i, 12) * 0.04 }}
            >
              <button
                type="button"
                className={lead.id === current?.id ? 'on' : ''}
                onClick={() => setPicked(lead.id)}
              >
                <b>{lead.name ?? lead.phone}</b>
                <div className="small mut">{lead.label}</div>
              </button>
            </motion.li>
          ))}
        </ul>
      </div>
      {current && (
        <motion.div key={current.id} className="wa-detail" {...enter}>
          <LeadCard lead={current} />
          <Messages id={current.id} />
        </motion.div>
      )}
    </div>
  )
}

export function WhatsAppWorkspace({ reports, drafts }: { reports: ReactNode; drafts: ReactNode }) {
  const [view, setView] = useState<View>('chat')
  const [filter] = useLeadFilter()
  const [asked, setAsked] = useState(filter.asked)
  // "Show the declined leads" in the chat opens the list it filtered.
  if (filter.asked !== asked) {
    setAsked(filter.asked)
    if (filter.asked) setView('all')
  }
  const query = useQuery({
    queryKey: ['whatsapp-progress'],
    refetchInterval: 5_000,
    queryFn: () => gateway.pending<Progress[]>('/api/whatsapp/progress'),
  })
  const leads = Array.isArray(query.data) ? query.data : []
  const matching = filterLeads(leads, filter) as Progress[]

  const menu: [View, string, string][] = [
    ['chat', '💬', 'Chat'],
    ['dashboard', '📊', 'Dashboard'],
    ['interested', '👍', 'Interested'],
    ['not_interested', '👎', 'Not interested'],
    ['all', '👥', 'Lead details'],
    ['ai', '✨', 'AI assistant'],
    ['inputs', '📥', 'Lead inputs'],
    ['faqs', '❓', 'FAQs'],
    ['reports', '📈', 'Reports'],
  ]
  const inbox: Partial<Record<View, [string, Progress[]]>> = {
    interested: ['Interested', matching.filter(interested)],
    not_interested: ['Not interested', matching.filter(notInterested)],
    all: ['Lead details', matching],
  }
  for (const [key, label, from, to] of PERIODS)
    inbox[key] = [`New leads · ${label}`, arrived(matching, from, to)]
  const list = inbox[view]

  return (
    <MotionConfig reducedMotion="user">
      <div className="wa-app">
        <nav className="wa-menu" aria-label="WhatsApp screens">
          {menu.map(([key, icon, label]) => (
            <motion.button
              key={key}
              type="button"
              className={view === key ? 'on' : ''}
              aria-current={view === key ? 'page' : undefined}
              whileHover={{ y: -2 }}
              whileTap={{ scale: 0.96 }}
              onClick={() => setView(key)}
            >
              {view === key && <motion.i layoutId="wa-pick" className="wa-pick" />}
              <span aria-hidden="true">{icon}</span>
              <span>{label}</span>
            </motion.button>
          ))}
        </nav>
        <div className="wa-main">
          {query.isError && <p className="banner">The leads could not be loaded.</p>}
          <motion.div key={view} className="wa-view" {...enter} transition={{ duration: 0.35 }}>
            {view === 'chat' && <LiveChat leads={leads} />}
            {view === 'dashboard' && <Overview leads={leads} open={setView} />}
            {list && <Inbox title={list[0]} leads={list[1]} />}
            {view === 'ai' && (
              <div className="stack">
                {drafts}
                <LeadAssist />
              </div>
            )}
            {view === 'inputs' && <LeadInputs />}
            {view === 'faqs' && (
              <div className="stack">
                <AgentContent />
              </div>
            )}
            {view === 'reports' && reports}
          </motion.div>
        </div>
      </div>
    </MotionConfig>
  )
}
