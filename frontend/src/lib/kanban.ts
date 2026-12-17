import { STAGES, type Lead, type StageId } from '../api/types'

export function isStage(value: unknown): value is StageId {
  return STAGES.some((s) => s.id === value)
}

/**
 * Moves one lead to another column. The score is never changed. The lead is
 * flagged as moved manually unless it lands back where the pipeline put it.
 */
export function moveLead(leads: Lead[], leadId: string, to: StageId): Lead[] {
  return leads.map((lead) =>
    lead.id === leadId && lead.stage !== to
      ? { ...lead, stage: to, movedManually: to !== lead.pipelineStage }
      : lead,
  )
}

export function groupByStage(leads: Lead[]): Record<StageId, Lead[]> {
  const groups = Object.fromEntries(STAGES.map((s) => [s.id, [] as Lead[]])) as Record<StageId, Lead[]>
  for (const lead of leads) groups[lead.stage].push(lead)
  return groups
}
