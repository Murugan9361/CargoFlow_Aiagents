import type { Ranking } from '../api/research'
import { safeLink } from '../components/Verification'
import { dayOf } from './when'

/**
 * What a "top" or "best" request rests on: the published ranking with its link, who published it, its own date and
 * the day it was read. When no such ranking was found, that is said plainly with what was used instead, so the
 * list is never passed off as ranked.
 */
export function RankingNote({ ranking }: { ranking: Ranking | null | undefined }) {
  if (!ranking) return null
  if (ranking.status === 'found') {
    const href = safeLink(ranking.source_url)
    const read = dayOf(ranking.fetched_at)
    const name = ranking.title || ranking.source_url
    return (
      <p className="rankingnote" role="note">
        Ranking source:{' '}
        {href ? (
          <a href={href} target="_blank" rel="noopener noreferrer">
            {name}
          </a>
        ) : (
          name
        )}{' '}
        <span className="srcbadge other">{ranking.source_type}</span> · dated {ranking.published}
        {read && ` · read ${read}`}
      </p>
    )
  }
  if (ranking.status !== 'none') return null
  return (
    <div className="rankingnote" role="note">
      <p className="stagenote amber">{ranking.note}</p>
      <p className="small mut">{ranking.criteria}</p>
    </div>
  )
}
