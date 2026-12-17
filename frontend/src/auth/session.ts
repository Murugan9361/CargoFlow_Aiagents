import { useSyncExternalStore } from 'react'

export type Session = { mode: 'gateway'; token: string; email: string } | { mode: 'mock' }

const KEY = 'cargoflow.session'
const listeners = new Set<() => void>()

function read(): Session | null {
  try {
    return JSON.parse(sessionStorage.getItem(KEY) ?? 'null') as Session | null
  } catch {
    return null
  }
}

let current: Session | null = read()

export const getSession = () => current

export function setSession(session: Session) {
  current = session
  sessionStorage.setItem(KEY, JSON.stringify(session))
  listeners.forEach((l) => l())
}

export function clearSession() {
  current = null
  sessionStorage.removeItem(KEY)
  listeners.forEach((l) => l())
}

export function useSession(): Session | null {
  return useSyncExternalStore((listener) => {
    listeners.add(listener)
    return () => listeners.delete(listener)
  }, getSession)
}
