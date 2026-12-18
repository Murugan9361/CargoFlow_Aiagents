import { useState } from "react";
import {
  useStudioAction,
  type Ad,
  type Copy,
  type Language,
  type Options,
  type Version,
} from "../../api/studio";

const TONE: Record<string, string> = {
  draft: "tone-warn",
  pending_second: "tone-warn",
  scheduled: "tone-warn",
  approved: "tone-ok",
  dry_run: "tone-ok",
  posted: "tone-ok",
  rejected: "tone-bad",
  failed: "tone-bad",
  superseded: "tone-off",
  cancelled: "tone-off",
};

export const Status = ({
  status,
  ui,
}: {
  status: string;
  ui: Record<string, string>;
}) => (
  <span className={`st ${TONE[status] ?? "tone-off"}`}>
    {ui[status] ?? status}
  </span>
);

/** Text, reviews and the approve / edit / reject buttons for one version. */
export function Review({
  ad,
  version,
  language,
  options,
  onRejected,
}: {
  ad: Ad;
  version: Version;
  language: Language;
  options: Options;
  onRejected: (reason: string) => void;
}) {
  const ui = options.ui;
  const action = useStudioAction();
  const [edit, setEdit] = useState<Copy | null>(null);
  const [reason, setReason] = useState<string | null>(null);
  const copy = version.content.best[language];
  const current = version === ad.versions[0];
  const open =
    current &&
    (version.status === "draft" || version.status === "pending_second");
  const needsReview = version.reviews_needed.filter(
    (l) => !version.reviewed.includes(l),
  );
  const path = `/versions/${version.version_id}`;

  return (
    <div className="stack">
      <div className="agentbar">
        <Status status={version.status} ui={ui} />
        <span className="pill">
          {version.source === "mock" ? ui.mock_label : ui.live_label}
        </span>
        {ad.regulated && <span className="pill warn">{ui.regulated}</span>}
        {version.approvals.length > 0 && (
          <span className="small mut">
            {ui.approved_by}: {version.approvals.join(", ")} (
            {version.approvals.length}/{version.approvals_needed})
          </span>
        )}
      </div>
      {version.reject_reason && (
        <p className="small">
          {ui.reason}: {version.reject_reason}
        </p>
      )}
      <div className="studio-copy">
        <b>{copy.headline}</b>
        <p>{copy.primary_text}</p>
        <span className="pill">{copy.cta}</span>
      </div>
      {version.content.channel_problems.map((p) => (
        <div key={p} className="banner">
          {p}
        </div>
      ))}
      {version.reviews_needed.includes(language) && (
        <div className="agentbar">
          {version.reviewed.includes(language) ? (
            <span className="st tone-ok">{ui.reviewed}</span>
          ) : (
            <>
              <span className="st tone-warn">{ui.needs_review}</span>
              {open && (
                <button
                  className="ghost"
                  onClick={() =>
                    action.mutate({
                      path: `${path}/review`,
                      body: { language },
                    })
                  }
                >
                  {ui.mark_reviewed}
                </button>
              )}
            </>
          )}
        </div>
      )}
      {action.error && (
        <div className="banner" role="alert">
          {action.error.message}
        </div>
      )}
      {open && (
        <div className="agentbar">
          <button
            className="btn"
            disabled={action.isPending || needsReview.length > 0}
            title={
              needsReview.length
                ? `${ui.needs_review}: ${needsReview.join(", ")}`
                : undefined
            }
            onClick={() => action.mutate({ path: `${path}/approve` })}
          >
            {ui.approve}
          </button>
          <button className="ghost" onClick={() => setEdit(edit ? null : copy)}>
            {ui.edit}
          </button>
          <button
            className="ghost"
            onClick={() => setReason(reason === null ? "" : null)}
          >
            {ui.reject}
          </button>
        </div>
      )}
      {!open && current && version.status !== "draft" && (
        <button className="ghost" onClick={() => setEdit(edit ? null : copy)}>
          {ui.edit}
        </button>
      )}
      {edit && (
        <form
          className="stack"
          onSubmit={(e) => {
            e.preventDefault();
            action.mutate(
              { path: `/ads/${ad.ad_id}/edit`, body: { language, ...edit } },
              { onSuccess: () => setEdit(null) },
            );
          }}
        >
          {(["headline", "primary_text", "cta"] as const).map((field) => (
            <label key={field} className="field">
              {ui[field]}
              <input
                className="input"
                value={edit[field]}
                onChange={(e) => setEdit({ ...edit, [field]: e.target.value })}
              />
            </label>
          ))}
          <button className="btn">{ui.save}</button>
        </form>
      )}
      {reason !== null && open && (
        <form
          className="studio-send"
          onSubmit={(e) => {
            e.preventDefault();
            if (!reason.trim()) return;
            action.mutate(
              { path: `${path}/reject`, body: { reason } },
              {
                onSuccess: () => {
                  setReason(null);
                  onRejected(`${ui.rejected}: ${reason}`);
                },
              },
            );
          }}
        >
          <input
            className="input"
            aria-label={ui.reason}
            placeholder={ui.reason}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
          <button className="ghost">{ui.reject}</button>
        </form>
      )}
      <details>
        <summary>{ui.alternates}</summary>
        {version.content.alternates.map((a) => (
          <div key={a.name} className="studio-copy">
            <b>{a[language].headline}</b>
            <p>{a[language].primary_text}</p>
          </div>
        ))}
      </details>
    </div>
  );
}
