import { describe, expect, it } from 'vitest'
import { STAGES } from '../api/types'
import { groupByStage, isStage, moveLead } from '../lib/kanban'
import { buildLeads } from '../mocks/leads'

const leads = buildLeads()
const first = leads[0]
const other = STAGES.find((s) => s.id !== first.pipelineStage)!.id

describe('moveLead', () => {
  it('moves the lead and marks it as moved manually', () => {
    const moved = moveLead(leads, first.id, other)[0]
    expect(moved.stage).toBe(other)
    expect(moved.movedManually).toBe(true)
  })

  it('never changes the score', () => {
    for (const s of STAGES) {
      expect(moveLead(leads, first.id, s.id)[0].score).toEqual(first.score)
    }
  })

  it('clears the flag when the lead goes back to its pipeline stage', () => {
    const back = moveLead(moveLead(leads, first.id, other), first.id, first.pipelineStage)[0]
    expect(back.stage).toBe(first.pipelineStage)
    expect(back.movedManually).toBe(false)
  })

  it('returns the same lead when dropped in its own column', () => {
    expect(moveLead(leads, first.id, first.stage)[0]).toBe(first)
  })

  it('leaves every other lead untouched and does not mutate the input', () => {
    const snapshot = structuredClone(leads)
    const result = moveLead(leads, first.id, other)
    expect(result.slice(1)).toEqual(leads.slice(1))
    expect(leads).toEqual(snapshot)
  })

  it('does nothing for an unknown id', () => {
    expect(moveLead(leads, 'missing', other)).toEqual(leads)
  })

  it.each(STAGES.map((s) => s.id))('accepts a drop on %s', (to) => {
    expect(moveLead(leads, first.id, to)[0].stage).toBe(to)
  })
})

describe('isStage', () => {
  it.each(STAGES.map((s) => s.id))('accepts %s', (id) => expect(isStage(id)).toBe(true))
  it.each([undefined, null, '', 'pricing', 7])('rejects %s', (value) => expect(isStage(value)).toBe(false))
})

describe('groupByStage', () => {
  it('has all nine columns, even when empty', () => {
    expect(Object.keys(groupByStage([]))).toEqual(STAGES.map((s) => s.id))
  })

  it('puts every lead in exactly one column', () => {
    const groups = groupByStage(leads)
    expect(Object.values(groups).flat()).toHaveLength(leads.length)
    for (const s of STAGES) expect(groups[s.id].every((l) => l.stage === s.id)).toBe(true)
  })
})
