import { describe, expect, it } from 'vitest'
import { FLOW, isAllowedRoute, outgoing, qualifierRoute } from '../flow/flow'

const pairs = FLOW.edges.map((e) => `${e.from}>${e.to}`).sort()

describe('agent flow config', () => {
  it('has the connections in agent-flow.jpeg plus the four approved escalations', () => {
    const normal = FLOW.edges.filter((e) => (e.kind ?? 'normal') === 'normal').map((e) => `${e.from}>${e.to}`)
    const escalation = FLOW.edges.filter((e) => e.kind === 'escalation').map((e) => `${e.from}>${e.to}`)
    expect(normal.sort()).toEqual(
      [
        'research>outreach',
        'ad>whatsapp',
        'outreach>whatsapp',
        'whatsapp>calling',
        'calling>qualifier',
        'calling>nurture',
        'qualifier>handoff',
        'qualifier>nurture',
        'nurture>qualifier',
        'handoff>salesperson',
        'closing>salesperson',
      ].sort(),
    )
    expect(escalation.sort()).toEqual(
      ['calling>handoff', 'nurture>handoff', 'outreach>handoff', 'whatsapp>handoff'].sort(),
    )
    expect(pairs).toHaveLength(15)
  })
  it('only connects nodes that exist', () => {
    const ids = new Set(FLOW.nodes.map((n) => n.id))
    for (const e of FLOW.edges) expect(ids.has(e.from) && ids.has(e.to)).toBe(true)
  })
  it('rejects a route that is not in the config', () => {
    expect(isAllowedRoute('research', 'whatsapp')).toBe(false)
    expect(isAllowedRoute('whatsapp', 'handoff')).toBe(false)
    expect(isAllowedRoute('whatsapp', 'handoff', 'asks_price')).toBe(true)
    expect(isAllowedRoute('whatsapp', 'handoff', 'likes_cargo')).toBe(false)
    expect(isAllowedRoute('research', 'outreach', 'asks_price')).toBe(false)
    expect(isAllowedRoute('research', 'handoff', 'asks_price')).toBe(false)
    expect(isAllowedRoute('research', 'outreach')).toBe(true)
  })
  it('routes 70+ to Handoff and everything below to Nurture (below 40 is the long track)', () => {
    expect(qualifierRoute(70)?.to).toBe('handoff')
    expect(qualifierRoute(100)?.to).toBe('handoff')
    expect(qualifierRoute(69)?.to).toBe('nurture')
    expect(qualifierRoute(40)?.to).toBe('nurture')
    expect(qualifierRoute(39)?.to).toBe('nurture')
  })
  it('sends a Nurture reply back to Qualifier', () => {
    expect(
      outgoing('nurture')
        .filter((e) => e.kind !== 'escalation')
        .map((e) => e.to),
    ).toEqual(['qualifier'])
  })
  it('gives Analytics no outgoing lead connection', () => {
    expect(outgoing('analytics')).toEqual([])
  })
})
