import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ErrorBoundary } from '../components/ErrorBoundary'
import { redact } from '../lib/redact'
import { rootOptions } from '../rootOptions'

/** Things that must never be shown or logged, as an error message could carry them. */
const SECRETS = [
  'sk-or-v1-0123456789abcdef0123456789abcdef0123456789abcdef',
  'Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dBjftJeZ4CVPmB92K27uhbUJU1p1r',
  'owner@kaveri-hospital.co.in',
  '+91 44 2345 6789',
  '9840012345',
]

let spy: ReturnType<typeof vi.spyOn>
beforeEach(() => {
  spy = vi.spyOn(console, 'error').mockImplementation(() => {})
})
afterEach(() => {
  cleanup()
  vi.unstubAllEnvs()
  vi.restoreAllMocks()
})

const logged = () => spy.mock.calls.map((call: unknown[]) => call.map(String).join(' ')).join('\n')
const show = (ui: React.ReactElement) => render(ui, { reactStrictMode: true, onCaughtError: rootOptions.onCaughtError })

function Boom({ message }: { message: string }): never {
  throw new Error(message)
}

describe('a panel that breaks', () => {
  it('shows its own card with Try again, and the panel next to it keeps working', () => {
    show(
      <>
        <ErrorBoundary label="The funnel">
          <Boom message="funnel broke" />
        </ErrorBoundary>
        <ErrorBoundary label="The batches">
          <p>batches are fine</p>
        </ErrorBoundary>
      </>,
    )
    expect(screen.getByText('The funnel could not be shown')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Try again' })).toBeTruthy()
    expect(screen.getByText('batches are fine')).toBeTruthy()
    expect(screen.queryByText('The batches could not be shown')).toBeNull()
  })

  it('Try again shows the panel when the fault has gone', () => {
    let fail = true
    const Flaky = () => (fail ? <Boom message="not yet" /> : <p>back</p>)
    show(
      <ErrorBoundary label="The funnel">
        <Flaky />
      </ErrorBoundary>,
    )
    expect(screen.getByText('The funnel could not be shown')).toBeTruthy()
    fail = false
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(screen.getByText('back')).toBeTruthy()
    expect(screen.queryByText(/could not be shown/)).toBeNull()
  })

  it('clears itself when the run or the tab changes, without Try again', () => {
    let fail = true
    const Flaky = () => (fail ? <Boom message="old error" /> : <p>good state</p>)
    const tree = (key: string) => (
      <ErrorBoundary label="The results" resetKey={key}>
        <Flaky />
      </ErrorBoundary>
    )
    const { rerender } = show(tree('chat:7'))
    expect(screen.getByText('The results could not be shown')).toBeTruthy()
    fail = false
    rerender(tree('chat:8')) // another run
    expect(screen.getByText('good state')).toBeTruthy()
  })

  it('a fault that is still there comes back on the card after the key changes', () => {
    const tree = (key: string) => (
      <ErrorBoundary label="The results" resetKey={key}>
        <Boom message="still broken" />
      </ErrorBoundary>
    )
    const { rerender } = show(tree('a'))
    rerender(tree('b'))
    expect(screen.getByText('The results could not be shown')).toBeTruthy()
  })
})

describe('in a development build', () => {
  it('shows the full message and the component stack', () => {
    function Inner(): never {
      throw new Error('the real reason')
    }
    show(
      <ErrorBoundary label="The batches">
        <Inner />
      </ErrorBoundary>,
    )
    const card = screen.getByRole('alert')
    expect(card.textContent).toContain('the real reason')
    expect(card.textContent).toMatch(/Component stack/)
    expect(card.textContent).toMatch(/Inner/)
  })
})

describe('in a production build', () => {
  beforeEach(() => vi.stubEnv('DEV', false))

  it('shows a short message and an error id, no stack and not the message', () => {
    show(
      <ErrorBoundary label="The batches">
        <Boom message="internal detail that is not for the screen" />
      </ErrorBoundary>,
    )
    const card = screen.getByRole('alert')
    expect(card.textContent).toContain('The batches could not be shown')
    expect(card.textContent).not.toContain('internal detail')
    expect(card.textContent).not.toMatch(/Component stack/)
    expect(card.querySelector('code')!.textContent).toMatch(/^[0-9a-f]{8}$/)
  })

  it('writes the same id to the log, with the details', () => {
    show(
      <ErrorBoundary label="The batches">
        <Boom message="internal detail" />
      </ErrorBoundary>,
    )
    const id = screen.getByRole('alert').querySelector('code')!.textContent!
    expect(logged()).toContain(`[error ${id}] The batches crashed.`)
    expect(logged()).toContain('internal detail')
  })
})

describe('keys and contact details', () => {
  for (const dev of [true, false]) {
    it.each(SECRETS)(`never reach the screen or the log (${dev ? 'development' : 'production'}): %s`, (secret) => {
      vi.stubEnv('DEV', dev)
      show(
        <ErrorBoundary label="The results">
          <Boom message={`could not read ${secret} from the page`} />
        </ErrorBoundary>,
      )
      expect(document.body.textContent).not.toContain(secret)
      expect(logged()).not.toContain(secret)
      expect(logged()).toContain('[error ')
    })
  }

  it('an error that no boundary catches is logged without them as well', () => {
    const secret = SECRETS[0]!
    rootOptions.onUncaughtError!(new Error(`bad key ${secret}`), { componentStack: `at Page (key=${SECRETS[2]})` })
    expect(logged()).not.toContain(secret)
    expect(logged()).not.toContain(SECRETS[2])
    expect(logged()).toContain('[error ')
  })
})

describe('redact', () => {
  it('removes keys, tokens, sign-in headers and secrets in addresses', () => {
    expect(redact('sk-or-v1-0123456789abcdef0123456789abcdef')).toBe('[hidden]')
    expect(redact('Authorization: Bearer abc.def.ghi')).not.toMatch(/abc\.def/)
    expect(redact('GET /x?api_key=SECRET123&page=2')).toBe('GET /x?api_key=[hidden]&page=2')
    expect(redact('token=abcDEF123 failed')).toBe('token=[hidden] failed')
  })

  it('removes email addresses and phone numbers', () => {
    expect(redact('write to info@kaveri.co.in now')).toBe('write to [email] now')
    expect(redact('call +91 44 2345 6789 now')).toBe('call [phone] now')
    expect(redact('call 044-23456789')).toBe('call [phone]')
  })

  it('leaves ordinary text, run numbers, dates and line numbers alone', () => {
    const text = 'Run 89 failed at ResearchOutput.tsx:704:34 on 2026-12-23T09:38:00Z with 85 rows'
    expect(redact(text)).toBe(text)
    expect(redact(null)).toBe('')
  })
})
