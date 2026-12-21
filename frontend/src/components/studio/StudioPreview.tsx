import { useState } from "react";
import type { AdDraft } from "../../api/ads";
import { useDraftAd, useOptions, type Language } from "../../api/studio";
import { finishedAd } from "../../assets/finishedAds";
import "../../studio.css";
import { ErrorState, Loading } from "../States";
import { Poster } from "./Poster";
import { Publish } from "./Publish";
import { Review } from "./Review";

/** The moving left side of the Ad Agent page: animated poster, text, approval and posting. */
export function StudioPreview({
  draft,
  language,
}: {
  draft: AdDraft;
  language: Language;
}) {
  const options = useOptions("english");
  const ad = useDraftAd(draft.id);
  const [versionId, setVersionId] = useState<number | null>(null);

  const failed = options.isError ? options : ad.isError ? ad : null;
  if (failed)
    return (
      <ErrorState error={failed.error} onRetry={() => void failed.refetch()} />
    );
  if (!options.data || !ad.data) return <Loading />;

  // A hand edit makes a new version, which is then the one shown.
  const versions = ad.data.versions;
  const version =
    versions.find((v) => v.version_id === versionId) ?? versions[0]!;
  const finished = finishedAd(draft.category_id, draft.product, language);
  const ui = options.data.ui;

  return (
    <div className="stack">
      <div key={`${version.version_id}-${language}`} className="studio-enter">
        <Poster
          versionId={version.version_id}
          language={language}
          options={options.data}
        />
      </div>
      <Review
        key={`${version.version_id}-${language}`}
        ad={ad.data}
        version={version}
        language={language}
        options={options.data}
        onRejected={() => setVersionId(null)}
      />
      <Publish
        key={version.version_id}
        version={version}
        current={version === versions[0]}
        options={options.data}
      />
      {versions.length > 1 && (
        <label className="field">
          {ui.versions}
          <select
            className="input"
            value={version.version_id}
            onChange={(e) => setVersionId(Number(e.target.value))}
          >
            {versions.map((v) => (
              <option key={v.version_id} value={v.version_id}>
                v{v.number}
              </option>
            ))}
          </select>
        </label>
      )}
      {finished && (
        <details>
          <summary>Finished design</summary>
          <img
            className="adcard adcard-finished"
            src={finished}
            alt="Finished design"
          />
        </details>
      )}
    </div>
  );
}
