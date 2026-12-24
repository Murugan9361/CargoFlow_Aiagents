import { useMemo, useState } from 'react'
import { useCanReview, useCountries, useResearchSettings, useSaveBlockedCountries } from '../api/research'

const SHOWN = 8

/**
 * The one country setting of the Research Agent: the countries whose leads are never sent to the Outreach Agent.
 * It does not limit where a search runs. The countries come from the server, and a change is kept only when Save
 * is pressed. A country blocked by the service's own configuration is shown and cannot be removed here.
 */
export function BlockedCountries() {
  const signedIn = useCanReview()
  const settings = useResearchSettings()
  const countries = useCountries()
  const save = useSaveBlockedCountries()
  // The codes as edited and not yet saved. null: nothing was changed, so the server's list is shown.
  const [draft, setDraft] = useState<string[] | null>(null)
  const [find, setFind] = useState('')

  const data = settings.data
  const fixed = useMemo(() => (Array.isArray(data?.blocked_by_config) ? data.blocked_by_config : []), [data])
  const stored = useMemo(
    () => (Array.isArray(data?.blocked_countries) ? data.blocked_countries.filter((code) => !fixed.includes(code)) : []),
    [data, fixed],
  )
  const names = useMemo(
    () => new Map((Array.isArray(countries.data) ? countries.data : []).map((c) => [c.code, c.name])),
    [countries.data],
  )
  const nameOf = (code: string) => names.get(code) ?? code
  const byName = (a: string, b: string) => nameOf(a).localeCompare(nameOf(b))

  const chosen = draft ?? stored
  const shown = [...new Set([...fixed, ...chosen])].sort(byName)
  const changed = draft !== null && [...draft].sort().join() !== [...stored].sort().join()
  const wanted = find.trim().toLowerCase()
  const matches = wanted
    ? [...names]
        .filter(([code, name]) => !shown.includes(code) && (name.toLowerCase().includes(wanted) || code.toLowerCase() === wanted))
        .slice(0, SHOWN)
    : []
  const change = (next: string[]) => {
    save.reset()
    setDraft(next)
  }

  return (
    <section className="card settingscard" aria-label="Settings">
      <h3>Settings</h3>
      <h4 id="blocked-countries-title">Do not send leads from these countries</h4>
      <p className="small mut">
        This never limits where a search runs. A lead from one of these countries is still found and listed, but it
        cannot be approved or sent to the Outreach Agent.
      </p>
      {!signedIn ? (
        <p className="mut">Sign in with a real account to see and change this setting.</p>
      ) : settings.isError && !data ? (
        <p className="tone-text-bad" role="alert">
          The settings could not be read. {settings.error.message}
        </p>
      ) : !data ? (
        <p className="mut" role="status">
          Reading the settings...
        </p>
      ) : (
        <>
          {shown.length ? (
            <ul className="countrychips" aria-label="Blocked countries">
              {shown.map((code) => (
                <li key={code} className="chip">
                  <span>{nameOf(code)}</span>
                  {fixed.includes(code) ? (
                    <small className="mut"> · set by the service</small>
                  ) : (
                    <button
                      type="button"
                      className="chipx"
                      aria-label={`Remove ${nameOf(code)}`}
                      disabled={save.isPending}
                      onClick={() => change(chosen.filter((c) => c !== code))}
                    >
                      ×
                    </button>
                  )}
                </li>
              ))}
            </ul>
          ) : (
            <p className="mut">No country is blocked.</p>
          )}
          <div className="countryfind">
            <input
              className="input"
              type="search"
              value={find}
              placeholder="Type a country name"
              aria-label="Find a country to block"
              onChange={(e) => setFind(e.target.value)}
            />
            {matches.map(([code, name]) => (
              <button
                key={code}
                type="button"
                className="chip"
                disabled={save.isPending}
                onClick={() => {
                  change([...chosen, code])
                  setFind('')
                }}
              >
                Add {name}
              </button>
            ))}
            {wanted && !matches.length && <small className="mut">No other country matches.</small>}
          </div>
          <div className="approvebuttons">
            <button
              type="button"
              className="btn"
              disabled={!changed || save.isPending}
              onClick={() =>
                save.mutate({ enabled: data.enabled, codes: [...chosen].sort() }, { onSuccess: () => setDraft(null) })
              }
            >
              Save
            </button>
            {changed && !save.isPending && (
              <button type="button" className="ghost" onClick={() => change(stored)}>
                Undo changes
              </button>
            )}
            <span aria-live="polite">
              {save.isPending && <small role="status">Saving...</small>}
              {save.isSuccess && !changed && <small role="status">Saved.</small>}
            </span>
          </div>
          {save.error && (
            <p className="small tone-text-bad" role="alert">
              {save.error.message}
            </p>
          )}
        </>
      )}
      {data?.guidance && <p className="small mut">{data.guidance}</p>}
    </section>
  )
}
