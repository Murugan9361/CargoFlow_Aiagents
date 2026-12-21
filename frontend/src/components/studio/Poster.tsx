import { useState } from "react";
import { usePoster, type Language, type Options } from "../../api/studio";
import { ErrorState, Loading } from "../States";

const dataUrl = (svg: string) =>
  `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;

function save(href: string, name: string) {
  const link = document.createElement("a");
  link.href = href;
  link.download = name;
  link.click();
}

/** Platforms that need an image get a PNG of the still frame, drawn by the browser. */
function savePng(svg: string, width: number, height: number, name: string) {
  const image = new Image();
  image.onload = () => {
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    canvas.getContext("2d")?.drawImage(image, 0, 0);
    save(canvas.toDataURL("image/png"), name);
  };
  image.src = dataUrl(svg);
}

export function Poster({
  versionId,
  language,
  options,
  tucked = false,
}: {
  /** Shows only the poster, with size and download folded away below it. */
  tucked?: boolean;
  versionId: number;
  language: Language;
  options: Options;
}) {
  const [size, setSize] = useState("square");
  const [playing, setPlaying] = useState(true);
  const poster = usePoster(versionId, language, size, playing);
  const ui = options.ui;
  const chosen = options.sizes.find((s) => s.id === size);

  const controls = (
    <div className="filters">
      <label className="field">
        {ui.size}
        <select
          className="input"
          value={size}
          onChange={(e) => setSize(e.target.value)}
        >
          {options.sizes.map((s) => (
            <option key={s.id} value={s.id}>
              {s.id} {s.width}×{s.height}
            </option>
          ))}
        </select>
      </label>
      <button
        className="ghost"
        aria-pressed={!playing}
        onClick={() => setPlaying(!playing)}
      >
        {playing ? ui.pause : ui.play}
      </button>
      {poster.data && chosen && (
        <button
          className="ghost"
          onClick={() =>
            playing
              ? save(dataUrl(poster.data.svg), `ad-${versionId}-${size}.svg`)
              : savePng(
                  poster.data.svg,
                  chosen.width,
                  chosen.height,
                  `ad-${versionId}-${size}.png`,
                )
          }
        >
          {ui.download} ({playing ? "SVG" : "PNG"})
        </button>
      )}
    </div>
  );

  return (
    <div className="stack">
      {!tucked && controls}
      {poster.isError ? (
        <ErrorState
          error={poster.error}
          onRetry={() => void poster.refetch()}
        />
      ) : !poster.data ? (
        <Loading />
      ) : (
        <img
          className="studio-poster"
          src={dataUrl(poster.data.svg)}
          alt={`Poster, ${language}, ${size}`}
        />
      )}
      {tucked && (
        <details>
          <summary>{ui.size}</summary>
          {controls}
        </details>
      )}
    </div>
  );
}
