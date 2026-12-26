import { useState } from "react";
import { type Alert, type Call, type Feed, type Row, usePoll } from "../api";
import DriverPicker from "../DriverPicker";
import { COLOUR_A } from "../format";

const QUESTIONS = [
  "Should we stop now or stay out to the flag?",
  "Is the car behind a threat, and what should we do about it?",
  "Can we catch the car ahead before the flag?",
  "Should we react to the latest rival stop?",
];
const LABELS: Record<string, string> = {
  box_now: "BOX NOW", stay_out: "STAY OUT", push: "PUSH", manage_tyres: "MANAGE TYRES",
  defend: "DEFEND", no_action: "NO ACTION",
};

export function Alerts({ items }: { items: Alert[] }) {
  if (!items.length) return <p className="empty">Nothing has affected this car yet.</p>;
  return (
    <ul>
      {items.map((a) => (
        <li key={a.id} className={a.urgency === "high" ? "urgent" : ""}>
          <span className="muted">L{a.lap}</span>{a.text}
        </li>
      ))}
    </ul>
  );
}

function describe(call: Call, code: (n: number) => string) {
  const p = call.prediction;
  if (!p) return null;
  const claim = {
    finishes_ahead: () => `${code(p.driver)} finishes ahead of ${code(p.other!)}`,
    passes_within: () => `${code(p.driver)} is ahead of ${code(p.other!)} within ${p.laps} laps`,
    pits_within: () => `${code(p.driver)} stops within ${p.laps} laps`,
  }[p.type]();
  const result = call.came_true == null ? "open" : call.came_true ? "came true" : "did not happen";
  return (
    <p className="claim">
      {claim}: {Math.round(p.probability * 100)}% ·{" "}
      <b className={call.came_true == null ? "" : call.came_true ? "yes" : "no"}>{result}</b>
      {!call.blind && <span title="The model had already seen a later point of the race"> · not blind, not scored</span>}
    </p>
  );
}

function CallCard({ call, code }: { call: Call; code: (n: number) => string }) {
  return (
    <article className="call">
      <header>
        <b>{LABELS[call.recommendation] ?? call.recommendation}</b>
        <span className="muted">{call.driver} · L{call.lap} · {Math.round(call.confidence * 100)}% sure · {call.model}</span>
      </header>
      <p>{call.message}</p>
      {describe(call, code)}
      <details>
        <summary>Evidence ({call.evidence.length})</summary>
        <dl>
          {call.evidence.map((e, i) => (
            <div key={i}><dt>{e.tool}</dt><dd>{e.fact}</dd></div>
          ))}
        </dl>
      </details>
    </article>
  );
}

function Ask({ driver }: { driver: string }) {
  const [question, setQuestion] = useState(QUESTIONS[0]);
  const [prompt, setPrompt] = useState("");
  const [model, setModel] = useState("ChatGPT");
  const [answer, setAnswer] = useState("");
  const [note, setNote] = useState("");

  const build = async () => {
    setNote("");
    try {
      const query = new URLSearchParams({ driver, question });
      const response = await fetch(`/api/agent/prompt?${query}`);
      const body = await response.json();
      if (!response.ok) return setNote(body.detail);
      setPrompt(body.prompt);
      await navigator.clipboard.writeText(body.prompt);
      setNote("Copied. Paste it into a new chat, then bring the answer back here.");
    } catch {
      setNote("Could not copy automatically; select the text below and copy it.");
    }
  };
  const save = async () => {
    try {
      const response = await fetch("/api/agent/answer", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: answer, model }),
      });
      const body = await response.json();
      if (!response.ok) return setNote(`Not accepted: ${body.detail}`);
      setAnswer("");
      setPrompt("");
      setNote("Logged.");
    } catch {
      setNote("The pit wall did not answer; try again.");
    }
  };

  return (
    <section className="panel ask">
      <header><h2>Ask without an API</h2></header>
      <div className="body">
        <div className="presets">
          {QUESTIONS.map((q) => <button key={q} className={q === question ? "on" : ""} onClick={() => setQuestion(q)}>{q}</button>)}
        </div>
        <textarea rows={2} value={question} onChange={(e) => setQuestion(e.target.value)} aria-label="Question" />
        <div><button className="primary" disabled={!question.trim()} onClick={build}>Copy prompt with race data</button></div>
        {prompt && <textarea rows={6} readOnly value={prompt} aria-label="Prompt" />}
        <label>Answered by <input className="wide" value={model} onChange={(e) => setModel(e.target.value)} /></label>
        <textarea rows={5} value={answer} onChange={(e) => setAnswer(e.target.value)} placeholder="Paste the JSON answer here" aria-label="Answer" />
        <div><button disabled={!answer.trim() || !model.trim()} onClick={save}>Log answer</button></div>
        <p className="note" role="status">{note || "Pause the replay first: the answer is logged at the current replay time."}</p>
      </div>
    </section>
  );
}

export default function Engineer({ rows, driver, onSelect }: {
  rows: Row[]; driver: number; onSelect: (driver: number, slot: 0 | 1) => void;
}) {
  const feed = usePoll<Feed>(`/api/agent/feed?driver=${driver}`, 1000);
  const code = (n: number) => rows.find((r) => r.driver_number === n)?.code ?? String(n);
  const score = feed?.scorecard;
  return (
    <main className="engineer">
      <section className="panel messages">
        <header>
          <h2>Alerts</h2>
          <DriverPicker label="Our car" colour={COLOUR_A} rows={rows} value={driver} onChange={(d) => onSelect(d, 0)} />
        </header>
        <Alerts items={feed?.alerts ?? []} />
      </section>
      <section className="panel log">
        <header>
          <h2>Radio calls</h2>
          {score && score.predictions_decided > 0 && (
            <span className="muted" title="Brier score: 0 is perfect, always saying 50% scores 0.25">
              {score.predictions_decided} decided · Brier {score.brier?.toFixed(3)}
            </span>
          )}
        </header>
        {feed?.calls.length ? feed.calls.map((c) => <CallCard key={c.id} call={c} code={code} />)
          : <p className="empty">No calls yet. They appear here when an agent logs one, or when you paste an answer.</p>}
      </section>
      <Ask driver={code(driver)} />
    </main>
  );
}
