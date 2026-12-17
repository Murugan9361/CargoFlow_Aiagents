import { FACTORS, type ScoreBreakdownData } from '../api/types'
import { BAND_LABELS, bandFor, totalScore } from '../lib/score'
import { Empty } from './States'

export function ScoreBreakdown({ score }: { score: ScoreBreakdownData | null }) {
  if (!score)
    return <Empty>This lead has not been scored yet. A score appears after the first reply or call.</Empty>
  const total = totalScore(score)
  return (
    <div>
      <span className="big" data-testid="score-total">
        {total}
      </span>{' '}
      <span className="mut">out of 100</span>
      <div className="zone">
        <i style={{ left: `${total}%` }} aria-hidden="true" />
        <span>Long nurture</span>
        <span>40 Nurture</span>
        <span>70 Qualified</span>
      </div>
      <p>
        <b>{BAND_LABELS[bandFor(score)]}</b>
      </p>
      <div className="factors">
        {FACTORS.map((f) => (
          <div className="factor" key={f.id}>
            <span>
              {f.label}
              <b>
                {score[f.id]}/{f.max}
              </b>
            </span>
            <div
              className="bar"
              role="progressbar"
              aria-label={f.label}
              aria-valuemin={0}
              aria-valuemax={f.max}
              aria-valuenow={score[f.id]}
            >
              <i style={{ width: `${(score[f.id] / f.max) * 100}%` }} />
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}
