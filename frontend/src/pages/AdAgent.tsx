import { useState } from "react";
import { Link } from "react-router";
import {
  useCategories,
  useDecideDraft,
  useDrafts,
  useGenerateDraft,
  useMockMode,
  type AdCategory,
  type AdDraft,
  type Decision,
} from "../api/ads";
import { finishedAd } from "../assets/finishedAds";
import { PageHead } from "../components/PageHead";
import { Segmented } from "../components/Segmented";
import { Empty, ErrorState, Loading } from "../components/States";
import { AdWorkspace } from "../components/studio/AdWorkspace";
import { StudioPreview } from "../components/studio/StudioPreview";

type Language = "english" | "tamil" | "hindi";
const LANG_CODES = { english: "en", tamil: "ta", hindi: "hi" } as const;
const LANGUAGES = [
  { value: "english", label: "English" },
  { value: "tamil", label: "Tamil" },
  { value: "hindi", label: "Hindi" },
] as const;

const DIRECTIONS = {
  import: "Import: ",
  export: "Export: ",
  both: "Import & Export: ",
};
/** Company-wide ads have no "whole category" choice: you pick one of the ad styles. */
const firstChoice = (c: AdCategory | undefined) =>
  c?.direction === "both" ? (c.products[0] ?? "") : "";

const STATUS = {
  draft: ["tone-warn", "Waiting for approval"],
  approved: ["tone-ok", "Approved"],
  rejected: ["tone-bad", "Rejected"],
} as const;

export function AdPreview({
  draft,
  language,
  onDecide,
  busy,
}: {
  draft: AdDraft;
  language: Language;
  onDecide: (decision: Decision) => void;
  busy: boolean;
}) {
  const copy = draft.content[language];
  const lang = LANG_CODES[language];
  const languageName = LANGUAGES.find((l) => l.value === language)?.label;
  const [tone, status] = STATUS[draft.status];
  const finished = finishedAd(draft.category_id, draft.product, language);
  return (
    <div className="stack">
      {finished ? (
        <img
          className="adcard adcard-finished"
          src={finished}
          alt={`Finished ${languageName} ad for ${draft.product ?? "the whole category"}`}
        />
      ) : (
        <div className="adcard">
          <div className="adcard-text">
            <b>CargoFlow</b> <span className="small mut">Sponsored</span>
            <p lang={lang}>{copy.primary_text}</p>
          </div>
          <div className="adcard-image">
            <small>Image to be made in Canva</small>
            {draft.content.image_brief}
          </div>
          <div className="adcard-foot">
            <b lang={lang}>{copy.headline}</b>
            <span className="pill" lang={lang}>
              {copy.cta}
            </span>
          </div>
        </div>
      )}
      {!finished && draft.copy_source === "mock" && (
        <p className="small mut">
          Sample text from a template. Claude writes it once an API key is
          added.
        </p>
      )}
      <div className="agentbar">
        <span className={`st ${tone}`}>{status}</span>
        {draft.status === "draft" && (
          <>
            <button
              className="btn end"
              disabled={busy}
              onClick={() => onDecide({ id: draft.id, action: "approve" })}
            >
              Approve
            </button>
            <button
              className="ghost"
              disabled={busy}
              onClick={() => onDecide({ id: draft.id, action: "reject" })}
            >
              Reject
            </button>
          </>
        )}
      </div>
    </div>
  );
}

function Workspace({
  categories,
  drafts,
}: {
  categories: AdCategory[];
  drafts: AdDraft[];
}) {
  const [categoryId, setCategoryId] = useState(categories[0]?.id ?? "");
  const [product, setProduct] = useState(firstChoice(categories[0]));
  const [language, setLanguage] = useState<Language>("english");
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const generate = useGenerateDraft();
  const decide = useDecideDraft();
  const mock = useMockMode();

  // A new ad, from the button or the chat, takes over the preview.
  const newest = drafts[0]?.id;
  const [seen, setSeen] = useState(newest);
  if (newest !== seen) {
    setSeen(newest);
    setSelectedId(null);
  }

  const category = categories.find((c) => c.id === categoryId);
  if (!category)
    return <Empty>No product categories have been added yet.</Empty>;

  const selected = drafts.find((d) => d.id === selectedId) ?? drafts[0];
  const error = generate.error ?? decide.error;
  const create = () => {
    decide.reset();
    generate.mutate(
      { category_id: category.id, product: product || null },
      { onSuccess: (draft) => setSelectedId(draft.id) },
    );
  };
  const nameOf = (d: AdDraft) =>
    categories.find((c) => c.id === d.category_id)?.name ?? d.category_id;

  return (
    <>
      {error && (
        <div className="banner" role="alert">
          {error.message}
        </div>
      )}
      <div className="stack">
        <section className="card">
          <h3>Create an ad</h3>
          <div className="filters">
            <label className="field">
              Category
              <select
                className="input"
                value={categoryId}
                onChange={(e) => {
                  setCategoryId(e.target.value);
                  setProduct(
                    firstChoice(
                      categories.find((c) => c.id === e.target.value),
                    ),
                  );
                }}
              >
                {categories.map((c) => (
                  <option key={c.id} value={c.id}>
                    {DIRECTIONS[c.direction]}
                    {c.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              {category.direction === "both" ? "Ad style" : "Ad for"}
              <select
                className="input"
                value={product}
                onChange={(e) => setProduct(e.target.value)}
              >
                {category.direction !== "both" && (
                  <option value="">Whole category</option>
                )}
                {category.products.map((p) => (
                  <option key={p}>{p}</option>
                ))}
              </select>
            </label>
            <button
              className="btn"
              disabled={generate.isPending}
              onClick={create}
            >
              {generate.isPending ? "Writing the ad…" : "Generate ad"}
            </button>
          </div>
          <p className="small mut">
            Ads are saved as drafts. Nothing is published from this page.
          </p>
        </section>
        {selected ? (
          <div className="grid2">
            <section className="card">
              <h3>Preview</h3>
              <div className="stack">
                <Segmented
                  label="Language"
                  options={LANGUAGES}
                  value={language}
                  onChange={setLanguage}
                />
                {mock ? (
                  <AdPreview
                    draft={selected}
                    language={language}
                    onDecide={decide.mutate}
                    busy={decide.isPending}
                  />
                ) : (
                  <StudioPreview
                    key={selected.id}
                    draft={selected}
                    language={language}
                  />
                )}
              </div>
            </section>
            <section className="card">
              <h3>Saved ads</h3>
              <div className="opts">
                {drafts.map((d) => (
                  <button
                    key={d.id}
                    type="button"
                    className={`ghost adrow${d.id === selected.id ? " on" : ""}`}
                    aria-pressed={d.id === selected.id}
                    onClick={() => setSelectedId(d.id)}
                  >
                    <b>{d.product ?? nameOf(d)}</b>
                    <small className="mut">
                      {d.product ? nameOf(d) : "Whole category"}
                    </small>
                    <span className={`st ${STATUS[d.status][0]}`}>
                      {STATUS[d.status][1]}
                    </span>
                  </button>
                ))}
              </div>
            </section>
          </div>
        ) : (
          <Empty>No ads yet. Pick a category and generate the first one.</Empty>
        )}
      </div>
    </>
  );
}

/** With the gateway: the two-panel workspace. Mock login has no studio service, so it keeps the classic page. */
export function AdAgent() {
  const mock = useMockMode();
  if (mock) return <ClassicAdAgent />;
  return (
    <>
      <Link className="back" to="/agents">
        ← All agents
      </Link>
      <PageHead
        title="Ad Agent"
        subtitle="Ask for an ad in the chat, watch it on the left, approve it in the chat."
      />
      <AdWorkspace />
    </>
  );
}

function ClassicAdAgent() {
  const categories = useCategories();
  const drafts = useDrafts();
  const failed = categories.isError
    ? categories
    : drafts.isError
      ? drafts
      : null;
  return (
    <>
      <Link className="back" to="/agents">
        ← All agents
      </Link>
      <PageHead
        title="Ad Agent"
        subtitle="Writes English, Tamil and Hindi ads for each product category."
      />
      {failed ? (
        <ErrorState
          error={failed.error}
          onRetry={() => void failed.refetch()}
        />
      ) : !categories.data || !drafts.data ? (
        <Loading />
      ) : (
        <Workspace categories={categories.data} drafts={drafts.data} />
      )}
    </>
  );
}
