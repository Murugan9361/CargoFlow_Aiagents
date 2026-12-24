import {
  useCanReview,
  useResearchSettings,
  useSaveApprovalWhere,
  type ApprovalWhere as Where,
} from '../api/research'
import { incoming, nodeById } from '../flow/flow'

const CHOICES: { value: Where; label: string; hint: string }[] = [
  {
    value: 'research',
    label: 'In the Research Agent',
    hint: 'You approve the Verified rows here. They arrive in Outreach as approved leads.',
  },
  {
    value: 'outreach',
    label: 'In the Outreach Agent',
    hint: 'You only choose the rows here. They arrive in Outreach as submissions, and you approve them there.',
  },
]

/**
 * Where approval happens, and the one route into Outreach. Either way nothing is emailed until a person approves the
 * drafts in Outreach, and Research is the only agent that can create a lead there.
 */
export function ApprovalWhere() {
  const signedIn = useCanReview()
  const settings = useResearchSettings()
  const save = useSaveApprovalWhere()
  const data = settings.data
  const where: Where = data?.approval_where ?? 'research'
  const routes = incoming('outreach')
  return (
    <section className="card settingscard" aria-label="Where approval happens">
      <h4 id="approval-where-title">Where approval happens</h4>
      {!signedIn ? (
        <p className="mut">Sign in with a real account to see and change this setting.</p>
      ) : !data ? (
        <p className="mut" role="status">
          Reading the settings...
        </p>
      ) : (
        <fieldset aria-labelledby="approval-where-title" disabled={save.isPending}>
          {CHOICES.map((c) => (
            <label key={c.value} className="choice">
              <input
                type="radio"
                name="approval-where"
                checked={where === c.value}
                onChange={() => save.mutate({ enabled: data.enabled, where: c.value })}
              />{' '}
              <b>{c.label}</b>
              {c.value === 'research' && <small className="mut"> (default)</small>}
              <small className="mut"> {c.hint}</small>
            </label>
          ))}
        </fieldset>
      )}
      {save.error && (
        <p className="small tone-text-bad" role="alert">
          {save.error.message}
        </p>
      )}
      <p className="small mut">Routes into the Outreach Agent:</p>
      <ul aria-label="Routes into the Outreach Agent">
        {routes.map((e) => (
          <li key={`${e.from}-${e.to}`}>
            {nodeById(e.from)?.name ?? e.from} → {nodeById(e.to)?.name ?? e.to}
            <small className="mut"> · approved leads or submissions, each with its evidence</small>
          </li>
        ))}
      </ul>
    </section>
  )
}
