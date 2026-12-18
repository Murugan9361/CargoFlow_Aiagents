import { useState } from "react";
import { useStudioAction, type Options, type Version } from "../../api/studio";
import { Status } from "./Review";

/** After approval: post now or schedule, on the chosen free platforms. Then the log. */
export function Publish({
  version,
  current,
  options,
}: {
  version: Version;
  current: boolean;
  options: Options;
}) {
  const ui = options.ui;
  const action = useStudioAction();
  const [chosen, setChosen] = useState<string[]>([]);
  const [when, setWhen] = useState("");
  const sent = new Set(
    version.posts.filter((p) => p.status !== "failed").map((p) => p.platform),
  );
  const nameOf = (id: string) =>
    options.platforms.find((p) => p.id === id)?.name ?? id;

  return (
    <div className="stack">
      {current && version.status === "approved" && (
        <form
          className="stack"
          onSubmit={(e) => {
            e.preventDefault();
            action.mutate(
              {
                path: `/versions/${version.version_id}/posts`,
                body: {
                  platforms: chosen,
                  schedule_at: when ? new Date(when).toISOString() : null,
                },
              },
              { onSuccess: () => setChosen([]) },
            );
          }}
        >
          <b>{ui.platforms}</b>
          <p className="small mut">{ui.dry_run_note}</p>
          <div className="pills">
            {options.platforms.map((p) => (
              <label key={p.id} className="ghost">
                <input
                  type="checkbox"
                  disabled={sent.has(p.id)}
                  checked={chosen.includes(p.id)}
                  onChange={(e) =>
                    setChosen(
                      e.target.checked
                        ? [...chosen, p.id]
                        : chosen.filter((x) => x !== p.id),
                    )
                  }
                />{" "}
                {p.name}
              </label>
            ))}
          </div>
          <label className="field">
            {ui.schedule}
            <input
              className="input"
              type="datetime-local"
              value={when}
              onChange={(e) => setWhen(e.target.value)}
            />
          </label>
          <button className="btn" disabled={!chosen.length || action.isPending}>
            {when ? ui.schedule : ui.post_now}
          </button>
          {action.error && (
            <div className="banner" role="alert">
              {action.error.message}
            </div>
          )}
        </form>
      )}
      {version.posts.length > 0 && (
        <div className="stack">
          <b>{ui.log}</b>
          {version.posts.map((p) => (
            <details key={p.platform}>
              <summary>
                {nameOf(p.platform)} <Status status={p.status} ui={ui} />
              </summary>
              {p.error && <p className="small">{p.error}</p>}
              {p.link && <a href={p.link}>{p.link}</a>}
              <pre className="studio-payload">
                {JSON.stringify(p.payload ?? p, null, 2)}
              </pre>
            </details>
          ))}
        </div>
      )}
    </div>
  );
}
