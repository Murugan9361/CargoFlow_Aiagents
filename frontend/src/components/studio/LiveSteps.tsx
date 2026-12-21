import { useQuery } from '@tanstack/react-query'
import { gateway } from '../../api/client'
import type { Language } from '../../api/studio'

export type StepStatus = 'waiting' | 'working' | 'done' | 'failed'

const TONE: Record<StepStatus, string> = {
  waiting: 'tone-off',
  working: 'tone-warn',
  done: 'tone-ok',
  failed: 'tone-bad',
}
const WORD: Record<StepStatus, string> = {
  waiting: 'Waiting',
  working: 'Working',
  done: 'Done',
  failed: 'Failed',
}

/** The same request and cache entry as the square animated poster, made only when its turn comes. */
function usePosterStep(versionId: number | null, language: Language, turn: boolean) {
  const query = useQuery({
    queryKey: ['studio', 'poster', versionId, language, 'square', true],
    queryFn: () =>
      gateway.pending<{ svg: string }>(
        `/api/ad/studio/versions/${versionId}/poster?language=${language}&size=square&animated=true`,
      ),
    enabled: versionId !== null && turn,
  })
  const status: StepStatus = query.isSuccess
    ? 'done'
    : query.isError
      ? 'failed'
      : versionId !== null && turn
        ? 'working'
        : 'waiting'
  return { status, finished: query.isSuccess || query.isError, retry: () => void query.refetch() }
}

/** Posters are drawn one after another, once the text exists, for the chosen languages only. */
export function usePosterSteps(versionId: number | null, languages: Language[]) {
  const wants = (language: Language) => languages.includes(language)
  const english = usePosterStep(versionId, 'english', wants('english'))
  const englishOver = !wants('english') || english.finished
  const tamil = usePosterStep(versionId, 'tamil', wants('tamil') && englishOver)
  const tamilOver = englishOver && (!wants('tamil') || tamil.finished)
  const hindi = usePosterStep(versionId, 'hindi', wants('hindi') && tamilOver)
  return [
    { language: 'english' as const, name: 'Animated poster (video), English', ...english },
    { language: 'tamil' as const, name: 'Animated poster (video), Tamil', ...tamil },
    { language: 'hindi' as const, name: 'Animated poster (video), Hindi', ...hindi },
  ].filter((step) => wants(step.language))
}

export function LiveSteps({ steps }: { steps: { name: string; status: StepStatus; retry?: () => void }[] }) {
  return (
    <ol className="card studio-steps" aria-label="Progress" aria-live="polite">
      {steps.map((step) => (
        <li key={step.name}>
          <span>{step.name}</span>
          <span className={`st ${TONE[step.status]}`}>{WORD[step.status]}</span>
          {step.status === 'failed' && step.retry && (
            <button type="button" className="ghost" onClick={step.retry}>
              Try again
            </button>
          )}
        </li>
      ))}
    </ol>
  )
}
