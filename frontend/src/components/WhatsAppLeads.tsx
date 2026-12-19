/** The WhatsApp conversations table. Filtered by its own menus, or by asking the agent in the chat. */
import { useQuery } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { gateway } from '../api/client'
import { useLeadFilter } from '../api/leadFilter'
import {
  ALL_LEADS,
  filterLeads,
  toDashboard,
  type WhatsAppConversation,
  type WhatsAppStats,
} from '../api/whatsapp'

const RECENT = 10
const NO_STATS: WhatsAppStats = {
  messages_sent_7d: 0,
  active_chats: 0,
  response_rate: null,
  opt_outs: 0,
  calls_requested: 0,
  handoffs: 0,
  by_language: {},
  sent_per_day: [],
}
const STATUS_OPTIONS = [
  ['all', 'All statuses'],
  ['call_requested', 'Call requested'],
  ['declined', 'Declined'],
  ['handed_off', 'With a person'],
  ['waiting', 'Waiting for lead'],
  ['opted_out', 'Opted out'],
  ['new', 'New'],
]
const LANGUAGE_OPTIONS = [
  ['any', 'All languages'],
  ['en', 'English'],
  ['ta', 'Tamil'],
]

export function WhatsAppLeads() {
  const [filter, set] = useLeadFilter()
  const card = useRef<HTMLElement>(null)
  const leads = useQuery({
    queryKey: ['whatsapp-leads'],
    refetchInterval: 15_000,
    queryFn: () => gateway.pending<WhatsAppConversation[]>('/api/whatsapp/conversations?limit=200'),
  })
  const filtered = filter.status !== 'all' || filter.language !== 'any' || !!filter.search?.trim()

  useEffect(() => {
    if (filter.asked) card.current?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
  }, [filter.asked])

  const matching = filterLeads(leads.data ?? [], filter)
  const { table } = toDashboard(NO_STATS, filtered ? matching : matching.slice(0, RECENT))

  return (
    <section className="card" ref={card}>
      <h3>{filtered ? `Filtered conversations (${matching.length})` : table.title}</h3>
      <div className="flowpick">
        <input
          className="input"
          type="search"
          aria-label="Search by name or phone"
          placeholder="Search name or phone"
          value={filter.search ?? ''}
          onChange={(e) => set({ search: e.target.value })}
        />
        <select
          className="input"
          aria-label="Filter by status"
          value={filter.status}
          onChange={(e) => set({ status: e.target.value })}
        >
          {STATUS_OPTIONS.map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
        <select
          className="input"
          aria-label="Filter by language"
          value={filter.language}
          onChange={(e) => set({ language: e.target.value })}
        >
          {LANGUAGE_OPTIONS.map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
        {filtered && (
          <button type="button" className="chip" onClick={() => set(ALL_LEADS)}>
            Clear filter
          </button>
        )}
      </div>
      {leads.isError ? (
        <p className="small mut">The conversations could not be loaded.</p>
      ) : (
        <div className="tablewrap">
          <table className="tb fit">
            <thead>
              <tr>
                {table.columns.map((column) => (
                  <th key={column} scope="col">
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {table.rows.map((row) => (
                <tr key={row[1]}>
                  {row.map((cell, i) => (
                    <td key={table.columns[i]}>{cell}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
          {leads.data && matching.length === 0 && <p className="small mut">No leads match this filter.</p>}
        </div>
      )}
    </section>
  )
}
