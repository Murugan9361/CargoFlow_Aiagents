import type { ReactNode } from 'react'

export function Loading() {
  return (
    <div className="skeleton" role="status" aria-label="Loading">
      <i />
      <i />
      <i />
    </div>
  )
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  return (
    <div className="errbox" role="alert">
      <div>{error instanceof Error ? error.message : 'Something went wrong.'}</div>
      <button className="ghost" onClick={onRetry}>
        Retry
      </button>
    </div>
  )
}
