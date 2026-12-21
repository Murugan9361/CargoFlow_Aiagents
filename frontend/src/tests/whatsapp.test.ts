import { describe, expect, it } from 'vitest'
import { toDashboard } from '../api/whatsapp'

describe('WhatsApp dashboard', () => {
  const stats = {
    messages_sent_7d: 3,
    active_chats: 1,
    response_rate: null,
    opt_outs: 0,
    calls_requested: 1,
    handoffs: 0,
    by_language: { ta: 1, en: 2 },
    sent_per_day: [{ date: '2026-12-18', count: 3 }],
  }

  it('turns the agent’s numbers into a live dashboard', () => {
    const d = toDashboard(stats, [
      {
        id: 1,
        phone: '919000000000',
        name: null,
        language: 'ta',
        state: 'call_requested',
        updated_at: '2026-12-18T05:00:00',
      },
    ])
    expect(d.live).toBe(true)
    expect(d.kpis[2]?.value).toBe('—')
    expect(d.trend.points).toEqual([{ day: 'Fri', value: 3 }])
    expect(d.breakdown.items.map((i) => i.name)).toEqual(['English', 'Tamil'])
    expect(d.table.rows[0]).toEqual([
      'Unknown',
      '919000000000',
      'Tamil',
      expect.stringMatching(/10:30/),
      'Call requested',
    ])
  })
})
