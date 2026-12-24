/**
 * "Too many requests": the gateway lets one machine make 120 requests a minute, and the Research page, its chat and
 * every other open page share that. The page must ask for less while a search runs, must ask again quietly when
 * the gateway says it is busy, and must say so in plain words when it still is after a minute.
 */
import { cleanup, fireEvent, screen, act } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, gateway } from '../api/client'
import { busyDelay, retryBusy } from '../api/retry'
import {
  batch,
  CHAT,
  gate,
  mount,
  RUN,
  rowView,
  snapshot,
  stages,
  startServer,
  stopServer,
  type Server,
} from './researchHarness'

describe('what the client does with a 429', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('turns it into a plain sentence, not the gateway’s "Too many requests"', async () => {
    vi.stubGlobal('fetch', async () => Response.json({ detail: 'Too many requests' }, { status: 429, headers: { 'Retry-After': '60' } }))
    const error = await gateway.pending('/api/research/mode').catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ApiError)
    expect((error as ApiError).status).toBe(429)
    expect((error as ApiError).message).toBe('The server is busy. Wait a few seconds and try again.')
    expect((error as ApiError).message).not.toMatch(/too many requests/i)
  })

  it('tries a busy answer again three times, 10, 20 and 30 seconds apart, and no other error', () => {
    const busy = new ApiError('busy', 429)
    expect([0, 1, 2, 3].map((n) => retryBusy(n, busy))).toEqual([true, true, true, false])
    expect([0, 1, 2].map(busyDelay)).toEqual([10_000, 20_000, 30_000])
    for (const status of [0, 401, 404, 500, 503]) expect(retryBusy(0, new ApiError('x', status))).toBe(false)
    expect(retryBusy(0, new Error('boom'))).toBe(false)
  })
})

let server: Server

/**
 * Advances the page's clock a second at a time, letting what it asked for come back and render before the next
 * second: one long jump would pass over answers that are still on their way.
 */
const advance = async (ms: number) => {
  for (let done = 0; done < ms; done += 1_000) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(Math.min(1_000, ms - done))
    })
  }
}
const count = (re: RegExp) => server.calls.filter((c) => re.test(c)).length

const runningRun = { ...RUN, status: 'running', stage: 'discover', finished_at: null }
const running = () =>
  snapshot({
    status: 'running',
    finished: false,
    stage: 'discover',
    stages: stages(['done', 'running', 'pending', 'pending', 'pending']),
    gate: undefined,
    rows: [],
    summary: null,
  })

beforeEach(() => {
  vi.useFakeTimers()
  server = startServer()
  vi.spyOn(console, 'error').mockImplementation(() => {})
  sessionStorage.setItem(CHAT, 's1')
})
afterEach(() => {
  cleanup()
  stopServer()
  vi.useRealTimers()
  vi.restoreAllMocks()
})

describe('how much a running search asks for', () => {
  it('stays under 50 requests a minute, well inside the gateway’s 120', async () => {
    server.runs.s1 = [runningRun]
    server.snaps[7] = running()
    mount()
    await advance(6_000) // the first load
    server.calls.length = 0
    await advance(60_000)
    expect(server.calls.length).toBeLessThanOrEqual(50)
  })

  it('refreshes the saved rows once for a burst of live row events, not once for each row', async () => {
    server.runs.s1 = [runningRun]
    server.snaps[7] = running()
    const encoder = new TextEncoder()
    let push!: (text: string) => void
    server.events = new ReadableStream<Uint8Array>({ start: (controller) => void (push = (t) => controller.enqueue(encoder.encode(t))) })
    mount()
    await advance(6_000)
    server.calls.length = 0
    for (let i = 1; i <= 100; i++) {
      push(`event: row.added\ndata: ${JSON.stringify({ run_id: 7, row: rowView(1000 + i) })}\n\n`)
      await advance(100) // 100 rows in 10 seconds
    }
    expect(count(/\/runs\/7\/report/)).toBeLessThanOrEqual(4)
  })
})

describe('when the gateway says it is busy', () => {
  it('asks again later and shows nothing red meanwhile', async () => {
    server.busy = [/^\/runs\/7\/report/]
    mount()
    await advance(5_000)
    expect(screen.queryByText(/busy|too many requests/i)).toBeNull()
    expect(screen.queryAllByText(/could not be shown/)).toEqual([])
    server.busy = []
    await advance(12_000) // the first retry comes at 10 seconds
    expect(screen.queryByText(/busy|too many requests/i)).toBeNull()
    expect(count(/\/runs\/7\/report/)).toBeGreaterThanOrEqual(2)
    expect(screen.getAllByText('Organisation 1').length).toBeGreaterThan(0) // the list is there
  })

  it('keeps what it showed when a later refresh is refused', async () => {
    server.runs.s1 = [runningRun]
    server.snaps[7] = running()
    mount()
    await advance(6_000)
    server.busy = [/^\/runs\/7$/, /^\/runs\/7\/report/, /^\/runs\?/]
    await advance(20_000)
    expect(screen.queryByText(/busy|too many requests/i)).toBeNull()
    expect(screen.getByRole('region', { name: 'Research progress' })).toBeTruthy()
  })

  it('says so in plain words, with Retry, if it is still busy after a minute', async () => {
    server.busy = [/^\/runs\/7\/report/]
    mount()
    // The page asks as it opens, then again 10, 20 and 30 seconds after each refusal: the fourth refusal, a minute
    // after the first, is the one it shows.
    await advance(70_000)
    expect(screen.getByText('The server is busy. Wait a few seconds and try again.')).toBeTruthy()
    expect(screen.queryByText(/too many requests/i)).toBeNull()
    server.busy = []
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    await advance(1_000)
    expect(screen.queryByText(/busy/i)).toBeNull()
  })

  it('an Approve that is refused says the server is busy and leaves the button to press again', async () => {
    const batches = [batch(1), batch(2)]
    server.snaps[7] = snapshot({ batches, gate: gate({ batches }) })
    server.busy = [/^\/runs\/7\/approve/]
    mount()
    await advance(6_000)
    fireEvent.click(screen.getByRole('button', { name: /^Approve batch 1\b/ }))
    await advance(1_000)
    expect(screen.getByText('The server is busy. Wait a few seconds and try again.')).toBeTruthy()
    expect(screen.queryByText(/too many requests/i)).toBeNull()
    expect((screen.getByRole('button', { name: /^Approve batch 1\b/ }) as HTMLButtonElement).disabled).toBe(false)
  })
})
