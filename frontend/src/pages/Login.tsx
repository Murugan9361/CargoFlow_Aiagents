import { useState, type FormEvent } from 'react'
import { Navigate, useLocation } from 'react-router'
import { ApiError, gateway } from '../api/client'
import { USE_MOCKS } from '../api/config'
import { setSession, useSession } from '../auth/session'

export function Login() {
  const session = useSession()
  const location = useLocation()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<ApiError | null>(null)

  if (session) {
    const from = (location.state as { from?: string } | null)?.from
    return <Navigate to={from ?? '/'} replace />
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const { access_token } = await gateway.login({ email, password })
      setSession({ mode: 'gateway', token: access_token, email: email.trim() })
    } catch (e) {
      setError(e instanceof ApiError ? e : new ApiError('Sign-in failed.', 0))
      setBusy(false)
    }
  }

  return (
    <div className="login">
      <div className="login-hero">
        <div className="logo">
          <i>C</i>Cargoflow
        </div>
        <div>
          <h1>Cargoflow AI agents, one sales pipeline.</h1>
          <p>
            Watch every lead move from research to signed deal, and see which agent is working on it right
            now.
          </p>
        </div>
        <div className="chips">
          {['English', 'Tamil', 'Hindi', 'WhatsApp', 'Voice calls'].map((c) => (
            <span key={c}>{c}</span>
          ))}
        </div>
      </div>
      <div className="login-form">
        <form className="login-box" onSubmit={submit}>
          <div>
            <h2>Sign in to Cargoflow</h2>
            <p className="mut">Manage your AI sales agents.</p>
          </div>
          <label className="field">
            Work email
            <input
              className="input"
              type="email"
              autoComplete="username"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </label>
          <label className="field">
            Password
            <input
              className="input"
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </label>
          <button className="btn wide" disabled={busy}>
            {busy ? 'Signing in…' : 'Sign in'}
          </button>
          {error && (
            <p className="formerr" role="alert">
              {error.message}
            </p>
          )}
          {error?.gatewayDown && USE_MOCKS && (
            <button type="button" className="ghost" onClick={() => setSession({ mode: 'mock' })}>
              Continue with mock data
            </button>
          )}
        </form>
      </div>
    </div>
  )
}
