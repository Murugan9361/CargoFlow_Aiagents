import { useState } from "react";
import {
  useStudioAction,
  type ChatAnswer,
  type Options,
} from "../../api/studio";

interface Line {
  from: "you" | "agent";
  text: string;
  adId?: number | null;
  question?: ChatAnswer["question"];
}

export function StudioChat({
  options,
  adId,
  note,
  onAnswer,
  onOpen,
}: {
  options: Options;
  adId: number | null;
  /** Set by the page, for example after a rejection. */
  note: string | null;
  onAnswer: (answer: ChatAnswer) => void;
  onOpen: (adId: number) => void;
}) {
  const [lines, setLines] = useState<Line[]>([]);
  const [text, setText] = useState("");
  const [slots, setSlots] = useState<Record<string, unknown>>({});
  const [domain, setDomain] = useState("");
  const [posterType, setPosterType] = useState("");
  const chat = useStudioAction<ChatAnswer>();
  const ui = options.ui;

  const send = (message: string, extra: Record<string, unknown> = {}) => {
    const picked = {
      ...(domain && { domain }),
      ...(posterType && { poster_type: posterType }),
    };
    setLines((all) => [...all, { from: "you", text: message }]);
    setText("");
    chat.mutate(
      {
        path: "/chat",
        body: {
          message,
          ad_id: adId,
          slots: { ...slots, ...picked, ...extra },
        },
      },
      {
        onSuccess: (answer) => {
          setSlots(answer.slots);
          // A picked value applies once; after that the chat remembers it.
          setDomain("");
          setPosterType("");
          setLines((all) => [
            ...all,
            {
              from: "agent",
              text: answer.reply,
              adId: answer.ad_id,
              question: answer.question,
            },
          ]);
          onAnswer(answer);
        },
        onError: (error) =>
          setLines((all) => [...all, { from: "agent", text: error.message }]),
      },
    );
  };

  return (
    <aside className="card studio-chat" aria-label={ui.chat_title}>
      <h3>{ui.chat_title}</h3>
      <div className="studio-picks">
        <label className="field">
          {ui.domain}
          <select
            className="input"
            value={domain}
            onChange={(e) => setDomain(e.target.value)}
          >
            <option value="">{ui.any}</option>
            {options.domains.map((d) => (
              <option key={d.id} value={d.id}>
                {d.status === "ready"
                  ? d.name
                  : `${d.name} (${ui.to_be_added})`}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          {ui.poster_type}
          <select
            className="input"
            value={posterType}
            onChange={(e) => setPosterType(e.target.value)}
          >
            <option value="">{ui.any}</option>
            {options.poster_types.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="studio-log" role="log">
        {lines.map((line, i) => (
          <div key={i} className={`studio-line ${line.from}`}>
            <p>{line.text}</p>
            {line.adId && !line.question && (
              <button className="ghost" onClick={() => onOpen(line.adId!)}>
                {ui.draft} #{line.adId}
              </button>
            )}
            {line.question && i === lines.length - 1 && (
              <div className="pills">
                {line.question.choices.map((c) => (
                  <button
                    key={c.value}
                    className="ghost"
                    onClick={() =>
                      send(c.label, { [line.question!.key]: c.value })
                    }
                  >
                    {c.label}
                  </button>
                ))}
              </div>
            )}
          </div>
        ))}
        {note && <p className="studio-line agent">{note}</p>}
      </div>
      <form
        className="studio-send"
        onSubmit={(e) => {
          e.preventDefault();
          const message =
            text.trim() || [domain, posterType].filter(Boolean).join(" ");
          if (message) send(message);
        }}
      >
        <input
          className="input"
          aria-label={ui.chat_title}
          placeholder={ui.placeholder}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <button className="btn" disabled={chat.isPending}>
          {ui.send}
        </button>
      </form>
    </aside>
  );
}
