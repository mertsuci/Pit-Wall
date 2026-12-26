import { useCallback, useEffect, useRef, useState } from "react";
import { control, useLive, usePoll, type History, type Message, type ReplayState, type Snapshot } from "./api";
import Compare from "./views/Compare";
import Engineer from "./views/Engineer";
import Live from "./views/Live";
import Strategy from "./views/Strategy";

const VIEWS = ["Live", "Compare", "Strategy", "Engineer"] as const;
type View = (typeof VIEWS)[number];
const SPEEDS = [1, 2, 5, 10, 30];

function initialView(): View {
  return VIEWS.find((v) => `#${v.toLowerCase()}` === location.hash) ?? "Live";
}

function Controls({ replay }: { replay: ReplayState }) {
  const laps = Array.from({ length: replay.total_laps }, (_, i) => i + 1);
  return (
    <div className="controls">
      <button className="play" onClick={() => control(replay.playing ? "pause" : "play")} title="Space">
        {replay.playing ? "❚❚ Pause" : "▶ Play"}
      </button>
      <div className="segmented" aria-label="Replay speed">
        {SPEEDS.map((s) => (
          <button key={s} className={replay.speed === s ? "on" : ""} onClick={() => control("speed", s)}>
            {s}×
          </button>
        ))}
      </div>
      <div className="segmented">
        <button onClick={() => control("skip", -30)} title="Left arrow">−30s</button>
        <button onClick={() => control("skip", 30)} title="Right arrow">+30s</button>
      </div>
      <label>
        Lap
        <select value={replay.lap} onChange={(e) => control("lap", Number(e.target.value))}>
          {laps.map((l) => <option key={l} value={l}>{l}</option>)}
        </select>
        <span className="muted">/ {replay.total_laps}</span>
      </label>
      {replay.busy && <span className="badge">Seeking…</span>}
    </div>
  );
}

function flagClass(m: Message) {
  if (m.category === "SafetyCar") return "yellow";
  if (m.flag?.includes("YELLOW")) return "yellow";
  if (m.flag === "RED") return "red";
  if (m.flag === "GREEN" || m.flag === "CLEAR") return "green";
  return "";
}

function Status({ data, connected }: { data: Snapshot; connected: boolean }) {
  const latest = data.race_control[0];
  const w = data.weather;
  return (
    <div className="status">
      {latest && (
        <span className={`flag ${flagClass(latest)}`} title="Latest race control message">
          {latest.message}
        </span>
      )}
      {w && <span>Track {w.track_temperature}° · Air {w.air_temperature}°</span>}
      <a href="http://localhost:3001/d/f1-pipeline" target="_blank" rel="noreferrer"
         title="Messages the consumer has not written yet · time to build one screen update">
        {connected ? `lag ${data.lag} · ${data.query_ms} ms` : "disconnected"}
      </a>
    </div>
  );
}

export default function App() {
  const [view, setView] = useState<View>(initialView);
  const [selected, setSelected] = useState<number[]>([16, 81]);
  const { data, connected } = useLive(selected);
  const history = usePoll<History>(view === "Live" || view === "Engineer" ? null : "/api/history");
  const track = usePoll<[number, number][]>("/api/track", 60_000);

  const select = useCallback((driver: number, slot: 0 | 1) => {
    setSelected((current) => {
      const next = [...current];
      const other = slot ? 0 : 1;
      if (next[other] === driver) next[other] = next[slot]; // swap, never the same car twice
      next[slot] = driver;
      return next;
    });
  }, []);

  useEffect(() => {
    const onHash = () => setView(initialView());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).matches("input, select, textarea")) return;
      if (e.code === "Space") control(data?.replay.playing ? "pause" : "play");
      else if (e.code === "ArrowRight") control("skip", 30);
      else if (e.code === "ArrowLeft") control("skip", -30);
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [data?.replay.playing]);

  // The agent can open a view; ignore what it showed before this page was loaded
  const screen = data?.screen ?? null;
  const shown = useRef<number | null>(null);
  useEffect(() => {
    if (!data) return;
    const seq = screen?.seq ?? 0;
    if (shown.current !== null && screen && seq !== shown.current) {
      setSelected(screen.drivers);
      window.location.hash = screen.view.toLowerCase();
    }
    shown.current = seq;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [screen?.seq, data !== null]);

  const open = (v: View) => {
    setView(v);
    window.location.hash = v.toLowerCase();
  };

  return (
    <>
      <header className="top">
        <div className="brand">PIT WALL <span>replay</span></div>
        <nav>
          {VIEWS.map((v) => <button key={v} className={view === v ? "on" : ""} onClick={() => open(v)}>{v}</button>)}
        </nav>
        {data && <Controls replay={data.replay} />}
        {data && <Status data={data} connected={connected} />}
      </header>
      {data?.replay.error && <div className="error">Replay stopped: {data.replay.error}. Restart the web service.</div>}
      {!data ? (
        <p className="empty">{connected ? "Loading race data…" : "Connecting…"}</p>
      ) : view === "Live" ? (
        <Live data={data} track={track ?? []} selected={selected} onSelect={select} />
      ) : view === "Compare" ? (
        <Compare rows={data.tower} history={history} selected={selected} onSelect={select}
          wanted={screen?.view === "Compare" ? screen : null} />
      ) : view === "Engineer" ? (
        <Engineer rows={data.tower} driver={selected[0]} onSelect={select} />
      ) : (
        <Strategy rows={data.tower} history={history} selected={selected} onSelect={select}
          totalLaps={data.replay.total_laps} />
      )}
    </>
  );
}
