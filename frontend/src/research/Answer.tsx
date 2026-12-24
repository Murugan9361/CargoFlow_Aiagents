import type { ChatAnswer } from '../api/research'
import { safeLink } from '../components/Verification'
import { dayOf } from './when'

/**
 * A research answer under the agent's words: each point with the number of its source, then the sources as links
 * with the kind of source and the day each page was read. When nothing was found, the pages that were read are
 * still listed.
 */
export function Answer({ answer }: { answer: ChatAnswer }) {
  const points = Array.isArray(answer.points) ? answer.points : []
  const sources = Array.isArray(answer.sources) ? answer.sources : []
  if (!points.length && !sources.length) return null
  return (
    <div className="answer" role="group" aria-label="Answer with sources">
      {points.length > 0 && (
        <ol className="answerpoints">
          {points.map((point, i) => {
            const href = safeLink(point.source_url)
            return (
              <li key={i}>
                {point.text}{' '}
                {href ? (
                  <a href={href} target="_blank" rel="noopener noreferrer">
                    [{point.source}]
                  </a>
                ) : (
                  <span>[{point.source}]</span>
                )}
                {point.quote && (
                  <details>
                    <summary>Exact words</summary>
                    <q>{point.quote}</q>
                  </details>
                )}
              </li>
            )
          })}
        </ol>
      )}
      {sources.length > 0 && (
        <>
          <p className="answerhead">
            <b>{points.length ? 'Sources' : 'Pages read'}</b>
          </p>
          <ol className="answersources" aria-label="Sources">
            {sources.map((source) => {
              const href = safeLink(source.url)
              const read = dayOf(source.fetched_at)
              const name = source.title || source.url
              return (
                <li key={source.n}>
                  [{source.n}]{' '}
                  {href ? (
                    <a href={href} target="_blank" rel="noopener noreferrer">
                      {name}
                    </a>
                  ) : (
                    name
                  )}
                  <small className="mut">
                    {' '}
                    · {source.source_type ?? 'source'}
                    {read && ` · read ${read}`}
                  </small>
                </li>
              )
            })}
          </ol>
        </>
      )}
    </div>
  )
}
