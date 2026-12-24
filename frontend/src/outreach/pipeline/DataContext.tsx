/**
 * The one data service of the Outreach page. Every tab and the chat read `useOutreach()`; none of them keeps
 * its own copy of the data. The data is always live: the Outreach Agent service's database, which holds the
 * leads received from the Research Agent. If it cannot be loaded, the page says so; it never falls back to
 * made-up data.
 *
 * It also holds what is on screen: the open tab (kept in the URL as ?tab=, so a refresh, a link and the back
 * button work) and the rows ticked for an action.
 */
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from 'react'
import { useSearchParams } from 'react-router'
import { useSession } from '../../auth/session'
import { loadLive } from './live'
import type { OutreachData, Sector } from './model'

const LIVE_REFRESH_MS = 15_000
export const LIVE_KEY = ['outreach-ui', 'live'] as const

export const TABS = [
  { value: 'dashboard', label: 'Dashboard' },
  { value: 'leads', label: 'Leads' },
  { value: 'drafts', label: 'Drafts' },
  { value: 'batches', label: 'Sector Batches' },
  { value: 'automation', label: 'Automation' },
  { value: 'events', label: 'Events' },
  { value: 'no-reply', label: 'No Reply' },
  { value: 'bounced', label: 'Bounced' },
  { value: 'viewed', label: 'Viewed' },
  { value: 'handoff', label: 'Handoff' },
  { value: 'whatsapp', label: 'WhatsApp' },
] as const
export type PipelineTab = (typeof TABS)[number]['value']
export const isTab = (v: string | null | undefined): v is PipelineTab => TABS.some((t) => t.value === v)

/** The rows ticked for an action, and the batch under review. */
export interface Selection {
  leadIds: number[]
  emailIds: number[]
  sector: Sector | null
}
const NONE: Selection = { leadIds: [], emailIds: [], sector: null }

interface Ctx {
  /** null while loading or after a failed load. */
  data: OutreachData | null
  state: 'loading' | 'error' | 'ready'
  error: string | null
  refresh: () => Promise<void>
  /** Who is signed in, for the audit log ("owner (name@…)"). */
  actor: string | undefined
  tab: PipelineTab
  selection: Selection
  select: (next: Partial<Selection>) => void
  clearSelection: () => void
  /** Switches tab; the selection is kept only when the target says which rows to select. */
  go: (tab: PipelineTab, selection?: Partial<Selection>) => void
}

const OutreachContext = createContext<Ctx | null>(null)

export function OutreachDataProvider({ children }: { children: ReactNode }) {
  const session = useSession()
  const signedIn = session?.mode === 'gateway'
  const client = useQueryClient()
  const [params, setParams] = useSearchParams()
  const [selection, setSelection] = useState<Selection>(NONE)
  const live = useQuery({
    queryKey: LIVE_KEY,
    queryFn: loadLive,
    enabled: signedIn,
    refetchInterval: LIVE_REFRESH_MS,
    retry: 1,
  })

  const raw = params.get('tab')
  const tab: PipelineTab = isTab(raw) ? raw : 'dashboard'

  const refresh = useCallback(async () => {
    await client.invalidateQueries({ queryKey: ['outreach-ui'] })
  }, [client])

  const go = useCallback(
    (next: PipelineTab, sel?: Partial<Selection>) => {
      setSelection({ ...NONE, ...sel })
      setParams((p) => {
        const out = new URLSearchParams(p)
        out.set('tab', next)
        return out
      })
    },
    [setParams],
  )

  const value: Ctx = useMemo(() => {
    const actor = session?.mode === 'gateway' ? session.email : undefined
    const base = {
      refresh,
      actor,
      tab,
      selection,
      select: (next: Partial<Selection>) => setSelection((s) => ({ ...s, ...next })),
      clearSelection: () => setSelection(NONE),
      go,
    }
    if (!signedIn)
      return {
        ...base,
        data: null,
        state: 'error',
        error: 'The Outreach Agent needs a sign-in with a gateway account (the mock login has no backend, so this agent shows nothing until you sign in).',
      }
    if (live.isError)
      return {
        ...base,
        data: null,
        state: 'error',
        error: live.error instanceof Error ? live.error.message : 'The outreach service did not answer.',
      }
    if (!live.data) return { ...base, data: null, state: 'loading', error: null }
    return { ...base, data: live.data, state: 'ready', error: null }
  }, [signedIn, live.isError, live.error, live.data, refresh, session, tab, selection, go])

  return <OutreachContext.Provider value={value}>{children}</OutreachContext.Provider>
}

export function useOutreach(): Ctx {
  const ctx = useContext(OutreachContext)
  if (!ctx) throw new Error('useOutreach must be used inside OutreachDataProvider')
  return ctx
}

/** The loaded data. Pages render only once it is ready, so this never returns null there. */
export function useData(): OutreachData {
  const { data } = useOutreach()
  if (!data) throw new Error('Outreach data is not loaded')
  return data
}

/** Runs one action: shows it as busy, keeps its error message, and refreshes every tab when it is done. */
export function useAction() {
  const { refresh } = useOutreach()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const run = useCallback(
    async <T,>(fn: () => Promise<T>, done?: (result: T) => string | null): Promise<T | undefined> => {
      setBusy(true)
      setError(null)
      setMessage(null)
      try {
        const result = await fn()
        setMessage(done ? done(result) : null)
        await refresh()
        return result
      } catch (e) {
        setError(e instanceof Error ? e.message : 'Something went wrong.')
        return undefined
      } finally {
        setBusy(false)
      }
    },
    [refresh],
  )
  return { run, busy, error, message }
}
