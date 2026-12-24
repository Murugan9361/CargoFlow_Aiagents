import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useResearchSettings } from '../api/research'
import { testConnection } from '../chat/api'

/**
 * Shown while the model cannot be used (a bad key, no credits, a provider that is down): "The model key is invalid.
 * Running in basic mode." Approval still works then, because a contact is checked by code from the organisation's own
 * website. Test connection asks the provider again; when the key works the banner goes away.
 */
export function ModelBanner() {
  const settings = useResearchSettings()
  const client = useQueryClient()
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<{ ok: boolean; message: string } | null>(null)
  const mode = settings.data?.basic_mode
  if (!mode) return null
  const test = async () => {
    setBusy(true)
    setResult(null)
    const done = await testConnection('research')
    setResult({ ok: done.ok, message: done.message })
    setBusy(false)
    if (done.ok) void client.invalidateQueries({ queryKey: ['research', 'switch'] })
  }
  return (
    <div className="banner modelbanner" role="status">
      <b>{mode.message}</b> <span>{mode.still_works}</span>{' '}
      <button type="button" className="chip" disabled={busy} onClick={() => void test()}>
        {busy ? 'Testing...' : 'Test connection'}
      </button>
      {result && (
        <span className={result.ok ? 'tone-text-ok' : 'tone-text-bad'} role="alert">
          {' '}
          {result.message}
        </span>
      )}
    </div>
  )
}
