import { FACTORS, type ScoreBreakdownData } from '../api/types'

export type ScoreBand = 'qualified' | 'nurture' | 'long_nurture' | 'unscored'

export const BAND_LABELS: Record<ScoreBand, string> = {
  qualified: 'Qualified (70+)',
  nurture: 'Nurture (40-69)',
  long_nurture: 'Long nurture (below 40)',
  unscored: 'Not scored yet',
}

export function totalScore(score: ScoreBreakdownData): number {
  return FACTORS.reduce((sum, f) => sum + score[f.id], 0)
}

export function bandFor(score: ScoreBreakdownData | null): ScoreBand {
  if (!score) return 'unscored'
  const total = totalScore(score)
  if (total >= 70) return 'qualified'
  if (total >= 40) return 'nurture'
  return 'long_nurture'
}
