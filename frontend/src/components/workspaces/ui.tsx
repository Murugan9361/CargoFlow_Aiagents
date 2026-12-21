/** Small pieces every agent workspace uses: tables, pills, bars, and hooks for the agent's own endpoints. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { gateway } from '../../api/client'
import { getSession } from '../../auth/session'
import { decideWorkItem, loadWorkItems, type WorkItem } from '../../chat/api'

export { Kpi } from '../Kpi'
export { Empty } from '../States'

export const Table = ({ head, children }: { head: string[]; children: ReactNode }) => (
  <section className="card">
    <div className="tablewrap">
      <table className="tb fit">
        <thead>
          <tr>{head.map((h) => <th key={h} scope="col">{h}</th>)}</tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  </section>
)
export const Pill = ({ children, bad }: { children: ReactNode; bad?: boolean }) => (
  <span className={`pill ${bad ? 'warn' : ''}`}>{children}</span>
)
export const Bars = ({ rows, title }: { rows: { name: string; value: number }[]; title: string }) => {
  const max = Math.max(1, ...rows.map((r) => r.value))
  return (
    <section className="card" aria-label={title}>
      <h3>{title}</h3>
      {rows.length === 0 && <p className="small mut">Nothing logged yet.</p>}
      {rows.map((r) => (
        <div key={r.name} className="wa-bar">
          <span className="small">{r.name}</span>
          <div><i style={{ width: `${(r.value / max) * 100}%` }} /></div>
          <b className="small">{r.value}</b>
        </div>
      ))}
    </section>
  )
}

const live = () => getSession()?.mode === 'gateway'
const EVERY = 10_000

/** GET /api/<agent><path>. Empty with the mock login: nothing is saved there. */
export const useAgentGet = <T,>(agent: string, path: string, empty: T) =>
  useQuery({
    queryKey: ['agent', agent, path],
    queryFn: () => (live() ? gateway.pending<T>(`/api/${agent}${path}`) : Promise.resolve(empty)),
    refetchInterval: EVERY,
  })

/** POST to the agent, then refresh everything that agent shows. */
export function useAgentPost<B = unknown, R = unknown>(agent: string, path: (b: B) => string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (b: B) => gateway.send<R>('POST', `/api/${agent}${path(b)}`, b as object),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['agent', agent] }),
  })
}

/** What the agent made, by kind (draft, approved, rejected, done). */
export const useItems = (agent: string, kind?: string) =>
  useQuery({
    queryKey: ['agent', agent, 'items', kind ?? 'all'],
    queryFn: async () => (await loadWorkItems(agent)).filter((i) => !kind || i.kind === kind),
    refetchInterval: EVERY,
  })

export function useDecide(agent: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, approve }: { id: number; approve: boolean }) => decideWorkItem(agent, id, approve),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['agent', agent] }),
  })
}

/** Save a draft by hand (needs the kind in the agent's manual_kinds). */
export function useSaveItem(agent: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (b: { kind: string; title: string; content: Record<string, unknown>; lead_id?: string }) =>
      gateway.send<WorkItem>('POST', `/api/${agent}/agent/work-items`, b),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['agent', agent] }),
  })
}

export const stamp = (iso: string | null | undefined) =>
  iso
    ? new Date(iso.endsWith('Z') || /[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`).toLocaleString('en-IN', {
        timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit',
      })
    : '—'
