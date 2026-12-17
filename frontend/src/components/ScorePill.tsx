import type { ScoreBreakdownData } from '../api/types'
import { bandFor, totalScore } from '../lib/score'

export function ScorePill({ score }: { score: ScoreBreakdownData | null }) {
  if (!score) return <span className="mut">Not scored</span>
  return (
    <span className={bandFor(score) === 'qualified' ? 'pill' : 'pill warn'}>{totalScore(score)} / 100</span>
  )
}
