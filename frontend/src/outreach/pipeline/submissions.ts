/**
 * What the Research Agent has submitted, waiting for a person: the list, the drafting progress of an approved
 * submission, and one approve or reject call. The list is one query in the same cache as the rest of the page
 * (key starts with 'outreach-ui'), so "refresh" after any action reads it again too.
 */
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useRef, useState } from 'react'
import { ApiError } from '../../api/client'
import { useSession } from '../../auth/session'
import { useOutreach } from './DataContext'
import { submissionApi, type Submission } from './live'

export const SUBMISSIONS_KEY = ['outreach-ui', 'submissions'] as const
/** New submissions arrive at any time; the live data of the page is read on the same beat. */
const LIST_REFRESH_MS = 15_000
/** How often the drafting progress of an approved submission is read while it is being written. */
export const PROGRESS_POLL_MS = 3_000

/** The submissions, newest first. Not read until there is a gateway sign-in. */
export function useSubmissions() {
  const signedIn = useSession()?.mode === 'gateway'
  return useQuery({
    queryKey: SUBMISSIONS_KEY,
    queryFn: submissionApi.list,
    enabled: signedIn,
    refetchInterval: LIST_REFRESH_MS,
  })
}

/**
 * Drafting is still going on for an approved submission. A finished run is done even when fewer were written than
 * the total (some are skipped or need review), so "done" always ends the polling.
 */
export const needsPolling = (s: Submission) =>
  s.approved > 0 &&
  s.drafting.state !== 'done' &&
  (s.drafting.state === 'running' || s.drafting.written < s.drafting.total)

/**
 * Reads GET /submissions/{run_id} every 3 s while drafting goes on, and writes the answer into the list, so the
 * list stays the one place the screen reads from. It stops by itself when drafting is done, and when the component
 * that called it goes away (the query's own timer ends with its last observer).
 */
export function useDraftingPoll(sub: Submission) {
  const client = useQueryClient()
  const active = needsPolling(sub)
  return useQuery({
    queryKey: [...SUBMISSIONS_KEY, 'progress', sub.run_id],
    queryFn: async () => {
      const fresh = await submissionApi.get(sub.run_id)
      client.setQueryData<Submission[]>(SUBMISSIONS_KEY, (list) =>
        list?.map((s) => (s.run_id === fresh.run_id ? fresh : s)),
      )
      return fresh
    },
    enabled: active,
    refetchInterval: active ? PROGRESS_POLL_MS : false,
  })
}

export type Decision = 'approve' | 'reject'

/** What the screen says when an approve or reject call fails: the service's own words, never a swallowed error. */
export function decisionError(e: unknown, kind: Decision): string {
  if (e instanceof ApiError && e.status === 401) return `Sign in again to ${kind}.`
  if (e instanceof Error && e.message) return e.message
  return 'Something went wrong.'
}

/**
 * One approve or reject call at a time for one card: busy while it is in flight (and a second click while busy
 * does nothing), the error it ended with, and a note on what the service left out. When it worked, the leads,
 * drafts, batches and submissions the page holds are read again.
 */
export function useDecision(onDecided: () => void) {
  const { refresh } = useOutreach()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [note, setNote] = useState<string | null>(null)
  const inFlight = useRef(false)
  const run = useCallback(
    async <T>(kind: Decision, call: () => Promise<T>, summarize: (result: T) => string | null) => {
      if (inFlight.current) return false
      inFlight.current = true
      setBusy(true)
      setError(null)
      setNote(null)
      try {
        const result = await call()
        setNote(summarize(result))
        onDecided()
        await refresh()
        return true
      } catch (e) {
        setError(decisionError(e, kind))
        return false
      } finally {
        inFlight.current = false
        setBusy(false)
      }
    },
    [refresh, onDecided],
  )
  return { run, busy, error, note }
}
