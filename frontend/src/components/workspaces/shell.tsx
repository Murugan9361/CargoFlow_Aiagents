/** One tabbed page for an agent: Overview (its flow diagram), Chat, its own screens, AI assistant, Reports. */
import { useState, type ReactNode } from 'react'
import type { Workspace } from '../../api/workspace'
import { ChatPanel } from '../../chat/ChatPanel'
import { FlowWorkspace } from '../FlowWorkspace'
import { loadSession } from '../../chat/api'
import { useQuery } from '@tanstack/react-query'
import { gateway } from '../../api/client'
import { getSession } from '../../auth/session'
import { Empty, Table, stamp } from './ui'

export interface Tab {
  id: string
  label: string
  render: () => ReactNode
}

interface Session { id: string; title: string; created_at?: string | null; updated_at?: string | null }

/** Saved chats of this agent, newest first, with the messages of the one picked. */
export function ChatHistory({ agent }: { agent: string }) {
  const [open, setOpen] = useState<string | null>(null)
  const list = useQuery({
    queryKey: ['agent', agent, 'sessions'],
    queryFn: () => (getSession()?.mode === 'gateway' ? gateway.pending<Session[]>(`/api/${agent}/chat/sessions`) : Promise.resolve([])),
    refetchInterval: 10_000,
  })
  const msgs = useQuery({
    queryKey: ['agent', agent, 'session', open],
    enabled: !!open,
    queryFn: () => loadSession(agent, open as string),
  })
  const rows = list.data ?? []
  if (rows.length === 0) return <Empty>No chats yet. Use the AI assistant tab to start one.</Empty>
  return (
    <div className="stack">
      <Table head={['Chat', 'Started', '']}>
        {rows.map((s) => (
          <tr key={s.id}>
            <td>{s.title || s.id}</td>
            <td>{stamp(s.created_at ?? s.updated_at)}</td>
            <td><button className="chip" onClick={() => setOpen(open === s.id ? null : s.id)}>{open === s.id ? 'Hide' : 'Open'}</button></td>
          </tr>
        ))}
      </Table>
      {open && (
        <section className="card" aria-label="Chat messages">
          {(msgs.data ?? []).map((m, i) => (
            <p key={i} className="small"><b>{m.role === 'user' ? 'You' : 'Agent'}:</b> {m.content}</p>
          ))}
        </section>
      )}
    </div>
  )
}

export function Assistant({ agent, name, examples }: { agent: string; name: string; examples: string[] }) {
  return (
    <section className="card" aria-label="AI assistant">
      <h3>AI assistant for the {name}</h3>
      <ChatPanel agent={agent} examples={examples} hint={`Ask the ${name} anything about its work.`} />
    </section>
  )
}

export function AgentWorkspace({ agent, data, tabs }: { agent: string; data: Workspace; tabs: Tab[] }) {
  const all: Tab[] = [{ id: 'overview', label: 'Overview', render: () => <FlowWorkspace data={data} /> }, ...tabs]
  const [view, setView] = useState('overview')
  const cur = all.find((t) => t.id === view) ?? all[0]
  return (
    <div className="wa-app wa-top" data-agent={agent}>
      <nav className="wa-menu" aria-label={`${agent} screens`}>
        {all.map((t) => (
          <button key={t.id} type="button" className={cur.id === t.id ? 'on' : ''} aria-current={cur.id === t.id ? 'page' : undefined} onClick={() => setView(t.id)}>
            {cur.id === t.id && <i className="wa-pick" />}
            <span>{t.label}</span>
          </button>
        ))}
      </nav>
      <div className="wa-main">{cur.render()}</div>
    </div>
  )
}
