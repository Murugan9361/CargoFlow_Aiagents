import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Call } from '../api/calling'
import type { Workspace } from '../api/workspace'

const base: Call = {
  id: 0, lead_id: '', company: '', contact: '', phone: '+91 98765 43210', language: 'Tamil', consent: true, asked_for_call: true,
  dnd: false, permission_reason: 'the lead asked for a call', status: 'queued', source: 'whatsapp', chat_summary: '', outcome: null,
  outcome_label: 'Waiting', call_summary: '', duration_s: 0, attempts: 0, callback_at: null, calendar: null, routed_to: null,
  created_at: '2030-01-02T05:00:00', due_by: '2030-01-02T05:05:00', called_at: null, first_called_at: null, retry_at: null,
  role: '', city: '', industry: '', staff: '', pain: '', consent_note: '', transcript: [], demo_at: null, demo_owner: '',
  demo_calendar: null, demo_reminder: null,
}
const rows: Call[] = [
  { ...base, id: 1, lead_id: 'A', company: 'Ready Co', chat_summary: 'Wants a call' },
  { ...base, id: 2, lead_id: 'B', company: 'Cold Co', consent: null, asked_for_call: null, status: 'blocked', outcome_label: 'No permission', routed_to: 'nurture', permission_reason: 'no consent' },
  { ...base, id: 3, lead_id: 'C', company: 'Demo Co', status: 'connected', attempts: 1, duration_s: 252, called_at: '2030-01-02T05:03:00', outcome: 'connected',
    outcome_label: 'Demo booked', demo_at: '2030-01-03T05:30:00', demo_owner: 'Priya', demo_calendar: 'held', demo_reminder: 'not_yet',
    transcript: [{ who: 'ai', text: 'Hello, I am the AI assistant.' }, { who: 'lead', text: 'Yes, go ahead.' }] },
]
const noop = { mutate: vi.fn(), isPending: false, isError: false }
vi.mock('../api/calling', () => ({
  useCalls: () => ({ data: rows }),
  useCallStats: () => ({ data: {
    queued: 1, blocked: 1, placed: 1, connected: 1, connect_rate: 100, avg_duration_s: 220, callbacks: 0, escalated: 0,
    per_day: [{ day: 'Mon', value: 1 }], outcomes: [], total: 3, requests_today: 3, requests_today_whatsapp: 3,
    called_in_5min: 1, on_time_pct: 100, demos: 1, demo_rate: 100, week_calls: 1, by_language: [{ name: 'Tamil', value: 1 }],
    recent: [{ company: 'Demo Co', language: 'Tamil', outcome: 'Demo booked' }] } }),
  useCallingSettings: () => ({ data: { auto_call: true, voice: 'mock' } }),
  useInbox: () => ({ data: { items: [{ id: 1, lead_id: 'A', from: 'whatsapp', reason: 'Wants a call', received_at: '2030-01-02T05:00:00', payload: { summary: 'Asked for a call' }, correlation_id: 'abcdef123456', status: 'done' }] } }),
  useOutbox: () => ({ data: [{ id: 'h1', lead_id: 'B', to: 'nurture', reason: 'no consent', status: 'sent', trigger: null, created_at: '2030-01-02T05:01:00', correlation_id: 'zzzzzzzz1111' }] }),
  useScripts: () => ({ data: { languages: ['English'], scripts: [
    { key: 'opening', name: 'Opening and AI disclosure', body: 'Hello, I am the AI assistant of {company}.', version: 3, status: 'draft', published_version: null, can_roll_back: false },
    { key: 'busy', name: 'Busy or wrong time', body: 'No problem.', version: 2, status: 'published', published_version: 2, can_roll_back: true }] } }),
  useScores: () => ({ data: [{ lead_id: 'C', content: { total: 74, factors: { business_fit: 18, pain_need: 12 } } }] }),
  useCallAction: () => ({ queue: noop, dial: noop, outcome: noop, deleteRecording: noop, autoCall: noop }),
  useScriptAction: () => ({ save: noop, publish: noop, rollback: noop, test: { ...noop, data: undefined } }),
}))
vi.mock('../chat/ChatPanel', () => ({ ChatPanel: () => <div>chat panel</div> }))
import { CallingWorkspace } from '../components/CallingWorkspace'

const ws: Workspace = {
  agent: 'calling', name: 'Calling Agent', number: 5, title: 'Calling Agent', subtitle: '', steps: ['Checks calling permission before every dial'],
  rule: { title: 'Calling permission check', text: 'x' }, tools: [], outcome: null, inputs: [], outputs: [],
  profile: { id: 'p', name: 'Sample', languages: ['English'], scorecard: [{ key: 'business_fit', label: 'Business fit', weight: 20 }, { key: 'pain_need', label: 'Pain / need', weight: 25 }] },
  configured: true, work: { draft: 0, total: 0 },
}
const open = (tab: string) => {
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter><CallingWorkspace data={ws} /></MemoryRouter></QueryClientProvider>)
  if (tab !== 'Chat') fireEvent.click(screen.getByRole('button', { name: tab }))
}

describe('CallingWorkspace', () => {
  afterEach(cleanup)
  it('has every screen from the design', () => {
    open('Chat')
    for (const t of ['Chat', 'Dashboard', 'Call queue', 'Scripts', 'Recordings', 'Booked demos', 'Lead details', 'Lead inputs', 'Passed on', 'AI assistant', 'Reports', 'Flow'])
      expect(screen.getByRole('button', { name: t })).toBeTruthy()
  })
  it('chat: lists calls and shows the call controls for an open lead', () => {
    open('Chat')
    expect(screen.getByText('Auto call on (requested leads only)')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Call now' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Book demo' })).toBeTruthy()
    fireEvent.click(within(screen.getByLabelText('Calls')).getByText('Demo Co'))
    expect(screen.getByText('Yes, go ahead.')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Call now' })).toBeNull()
  })
  it('queue: hides part of the phone number, shows blocked leads and the cold-call note', () => {
    open('Call queue')
    expect(screen.getAllByText('+91 98xxx xx210').length).toBeGreaterThan(0)
    expect(screen.getByText('Blocked')).toBeTruthy()
    expect(screen.getByText(/Cold calling is off/)).toBeTruthy()
    expect(screen.queryByText('Demo Co')).toBeNull()
  })
  it('dashboard: real counts, no invented ones', () => {
    open('Dashboard')
    expect(screen.getByText('Call requests today')).toBeTruthy()
    expect(screen.getByText('3 from the WhatsApp Agent')).toBeTruthy()
    expect(screen.getByText('100% on time')).toBeTruthy()
    expect(screen.getByText('Calls by language')).toBeTruthy()
  })
  it('scripts: shows status and version, and the AI-disclosure rule', () => {
    open('Scripts')
    expect(screen.getByText('Draft v3')).toBeTruthy()
    expect(screen.getByText('Published v2')).toBeTruthy()
    expect(screen.getByText(/always disclose AI, never quote a price/)).toBeTruthy()
    expect((screen.getByRole('button', { name: 'Roll back' }) as HTMLButtonElement).disabled).toBe(true)
  })
  it('recordings: transcript, deletion on request, and no fake audio', () => {
    open('Recordings')
    expect(screen.getByText('Hello, I am the AI assistant.')).toBeTruthy()
    expect(screen.getByText(/Delete on request/)).toBeTruthy()
    expect((screen.getByRole('button', { name: 'Play' }) as HTMLButtonElement).disabled).toBe(true)
  })
  it('booked demos: slot, owner, calendar and reminder', () => {
    open('Booked demos')
    expect(screen.getByText('Priya')).toBeTruthy()
    expect(screen.getByText('Held')).toBeTruthy()
    expect(screen.getByText('Not yet')).toBeTruthy()
  })
  it('lead details: the score uses the profile scorecard maxima', () => {
    open('Lead details')
    fireEvent.change(screen.getByLabelText('Lead'), { target: { value: '3' } })
    expect(screen.getByText('Score 74 / 100 (profile scorecard)')).toBeTruthy()
    expect(screen.getByText('18/20')).toBeTruthy()
    expect(screen.getByText('12/25')).toBeTruthy()
  })
  it('lead inputs and passed on come from the real inbox and outbox', () => {
    open('Lead inputs')
    expect(screen.getByText('Whatsapp agent')).toBeTruthy()
    cleanup()
    open('Passed on')
    expect(screen.getByText('Nurture agent')).toBeTruthy()
    expect(screen.getByText('Delivered', { exact: false })).toBeTruthy()
  })
  it('reports: weekly numbers', () => {
    open('Reports')
    expect(screen.getByText('Calls this week')).toBeTruthy()
    expect(screen.getByText('03:40')).toBeTruthy()
  })
})
