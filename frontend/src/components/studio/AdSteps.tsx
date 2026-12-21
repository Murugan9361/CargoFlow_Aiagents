export const STEPS = [
  { id: 'dashboard', name: 'Dashboard' },
  { id: 'generate', name: 'Generate AD' },
  { id: 'text', name: 'Build AD text' },
  { id: 'poster', name: 'Poster and Preview' },
  { id: 'approved', name: 'Approved version' },
  {
    id: 'accounts',
    name: 'Accounts',
    planned: 'Connect the social media accounts your ads will go out from.',
  },
  { id: 'post', name: 'Post', planned: 'Send an approved ad to your connected accounts.' },
  { id: 'leads', name: 'Collect leads', planned: 'See the people who replied to your ads.' },
  {
    id: 'whatsapp',
    name: 'Send to WhatsApp Agent',
    planned: 'Pass new leads to the WhatsApp Agent to follow up.',
  },
] as const

export type StepId = (typeof STEPS)[number]['id']

/** The small menu boxes on top of the left side. Each one opens its own screen under them. */
export function AdSteps({ active, onPick }: { active: StepId | null; onPick: (id: StepId | null) => void }) {
  return (
    <ul className="ad-steps" aria-label="Ad menu">
      {STEPS.map((step) => (
        <li key={step.id}>
          <button
            type="button"
            className="btn"
            aria-pressed={active === step.id}
            // Pressing the open one again goes back to the ad being made.
            onClick={() => onPick(active === step.id ? null : step.id)}
          >
            {step.name}
            {'planned' in step && <span className="pill warn">PLANNED</span>}
          </button>
        </li>
      ))}
    </ul>
  )
}
