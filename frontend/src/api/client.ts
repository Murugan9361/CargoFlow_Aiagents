/** Typed gateway client. Paths and response types come from schema.d.ts (npm run gen:api). */
import { GATEWAY_URL } from './config'
import type { components, paths } from './schema'
import { getSession, clearSession } from '../auth/session'

export type AgentHealth = components['schemas']['AgentHealth']
type Token = components['schemas']['TokenResponse']
type LoginBody = components['schemas']['LoginRequest']

/** What a refused "too many requests" says on the screen. The gateway's own words are not for the owner. */
export const BUSY_MESSAGE = 'The server is busy. Wait a few seconds and try again.'

export class ApiError extends Error {
  constructor(
    message: string,
    /** HTTP status, or 0 when the gateway could not be reached. */
    readonly status: number,
  ) {
    super(message)
  }

  /** The gateway is refusing for now, not failing: the same request will do later. */
  get busy(): boolean {
    return this.status === 429
  }

  get gatewayDown(): boolean {
    return this.status === 0 || this.status >= 500
  }
}

async function request<T>(path: string, init: RequestInit = {}, timeoutMs = 8000): Promise<T> {
  const session = getSession()
  const headers = new Headers(init.headers)
  if (session?.mode === 'gateway') headers.set('Authorization', `Bearer ${session.token}`)
  let response: Response
  try {
    response = await fetch(GATEWAY_URL + path, { ...init, headers, signal: AbortSignal.timeout(timeoutMs) })
  } catch {
    throw new ApiError('The gateway could not be reached.', 0)
  }
  if (!response.ok) {
    if (response.status === 401 && session) clearSession()
    const body = (await response.json().catch(() => null)) as { detail?: unknown } | null
    if (response.status === 429) throw new ApiError(BUSY_MESSAGE, 429)
    throw new ApiError(
      typeof body?.detail === 'string' ? body.detail : `Request failed (${response.status})`,
      response.status,
    )
  }
  return (await response.json()) as T
}

const path = <P extends keyof paths>(p: P) => p

export const gateway = {
  login: (body: LoginBody) =>
    request<Token>(path('/auth/login'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  agentsHealth: () => request<AgentHealth[]>(path('/api/agents/health')),
  send: <T>(method: 'POST' | 'PUT' | 'DELETE', p: string, body?: unknown, timeoutMs?: number) =>
    request<T>(
      p,
      {
        method,
        headers: { 'Content-Type': 'application/json' },
        body: body === undefined ? undefined : JSON.stringify(body),
      },
      timeoutMs,
    ),
  /** For endpoints that are not in the gateway's OpenAPI yet. */
  pending: <T>(p: string) => request<T>(p),
}
