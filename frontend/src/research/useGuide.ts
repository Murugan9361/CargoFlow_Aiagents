import { useState } from 'react'
import { useSearchCities, useStartRun } from '../api/research'

export const GREETING =
  'What would you like me to research? Name a kind of organisation, such as hospitals. I will then ask where and how many. You can also type it all at once: “find 10 hospitals in Chennai”.'

// The most the server will save in one search.
const MOST = 50

/** A whole request, a question or small talk: the agent itself reads these. */
const FOR_AGENT =
  /(\b(find|search|look|get|list|show|check|near|within|in|at)\b|https?:|\?|^(hi|hello|hey|help|approve|reject|pause|resume|stop|status|yes|no|ok|thanks?|thank you)$|^\d+$)/i

type Step =
  | { ask: 'what' }
  | { ask: 'city'; what: string }
  | { ask: 'count'; what: string; city: string; area?: string }

/** Asks for the kind, the place and the number, then starts the same search the server always runs. */
export function useGuide() {
  const [step, setStep] = useState<Step>({ ask: 'what' })
  const cities = useSearchCities(true).data ?? []
  const start = useStartRun()
  const cityNamed = (text: string) => cities.find((c) => c.toLowerCase() === text.toLowerCase())

  /** The reply to show, or null to let the agent read the message. */
  async function answer(message: string, agentAsked: boolean): Promise<string | null> {
    const text = message.trim().replace(/[.!]+$/, '')
    if (/^(cancel|start over)$/i.test(text)) {
      setStep({ ask: 'what' })
      return 'Cancelled. What would you like me to research?'
    }
    if (/^(find|search|list|show|check)\b/i.test(text)) {
      setStep({ ask: 'what' })
      return null
    }

    if (step.ask === 'what') {
      // The agent asked something itself, so this is the answer to it.
      if (agentAsked || FOR_AGENT.test(text) || cityNamed(text) || text.split(/\s+/).length > 4) return null
      setStep({ ask: 'city', what: text })
      return `Which city should I search for ${text}? You can add an area, such as “Adyar, Chennai”.`
    }

    if (step.ask === 'city') {
      const parts = text.split(',').map((p) => p.trim())
      const named = parts.pop() ?? ''
      const city = cityNamed(named) ?? (cities.length ? undefined : named)
      if (!city) return `I can't search “${named}” yet. Please choose one of: ${cities.join(', ')}.`
      const area = parts.join(', ') || undefined
      setStep({ ask: 'count', what: step.what, city, area })
      return `How many ${step.what} should I find? Any number from 1 to ${MOST}.`
    }

    const limit = Number(/\d+/.exec(text)?.[0])
    if (!limit || limit > MOST) return `Please give a number from 1 to ${MOST}.`
    const { what, city, area } = step
    setStep({ ask: 'what' })
    try {
      await start.mutateAsync({ what, city, limit, ...(area && { area }) })
    } catch (error) {
      return error instanceof Error ? error.message : 'The search could not be started.'
    }
    const place = area ? `${area}, ${city}` : city
    return `Started: up to ${limit} ${what} in ${place}. The result will appear on the left, and then I will ask for your approval.`
  }

  const suggestions = step.ask === 'city' ? cities.slice(0, 6) : step.ask === 'count' ? ['5', '10', '20'] : []
  return { answer, suggestions, reset: () => setStep({ ask: 'what' }) }
}
