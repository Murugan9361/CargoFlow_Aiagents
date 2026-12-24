import { ApiError } from './client'

/**
 * What to do when the gateway answers 429, "too many requests": it allows a fixed number a minute for everything
 * on one machine, so a burst (several pages, a click that refreshes a dozen lists) can pass it. The request is not
 * wrong, only early. It is tried again after a wait, three times; what was on the screen stays there meanwhile, and
 * an error is shown only if the gateway is still busy after a whole minute. Any other error is shown at once.
 */
export const retryBusy = (failures: number, error: unknown): boolean =>
  error instanceof ApiError && error.status === 429 && failures < 3

/** 10, 20 and 30 seconds: 60 together, which is longer than the gateway's one-minute window. */
export const busyDelay = (failures: number): number => Math.min(10_000 * (failures + 1), 30_000)

/** Settings for the app's one QueryClient, and for tests that must behave the same way. */
export const queryDefaults = {
  queries: { retry: retryBusy, retryDelay: busyDelay, refetchOnWindowFocus: false },
}
