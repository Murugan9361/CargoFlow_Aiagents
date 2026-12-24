import { redact } from './redact'

/** A short number to quote: it is shown on the screen and written in the log next to the details. */
export function newErrorId(): string {
  const bytes = new Uint8Array(4)
  globalThis.crypto.getRandomValues(bytes)
  return [...bytes].map((b) => b.toString(16).padStart(2, '0')).join('')
}

/** What an error says, with any key or contact detail taken out. */
export function messageOf(error: unknown): string {
  const text = error instanceof Error ? `${error.name}: ${error.message}` : String(error)
  return redact(text)
}

/** The component stack, without keys or contact details. In a production build only its first lines are kept. */
export function stackOf(componentStack: string | null | undefined): string {
  const lines = redact(componentStack).split('\n').filter((l) => l.trim())
  return (import.meta.env.DEV ? lines : lines.slice(0, 8)).join('\n')
}

/**
 * Writes one error to the log with its id. The same id is on the screen, so a person who reports it can be found
 * in the log. Everything passes through `redact` first, in every build.
 */
export function logRenderError(id: string, label: string, error: unknown, componentStack?: string | null): void {
  console.error(`[error ${id}] ${label} crashed. ${messageOf(error)}`, stackOf(componentStack))
}
