import { describe, expect, it } from 'vitest'
import { sendMessage } from '../chat/api'

describe('the Outreach chat has no demo mode', () => {
  it('says to sign in and returns no demo reply', async () => {
    const events = []
    for await (const e of sendMessage('outreach', 'demo-1', 'hello', 'L1', true)) events.push(e)
    expect(events).toHaveLength(1)
    expect(events[0].event).toBe('error')
    expect(JSON.stringify(events)).not.toContain('[demo]')
  })
})
