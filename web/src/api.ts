import { useEffect, useRef, useState } from "react";

export type Row = {
  driver_number: number; code: string; team: string | null; team_colour: string | null;
  position: number | null; gap_s: number | null; gap_laps: number | null;
  interval_s: number | null; interval_laps: number | null; laps_done: number;
  last_lap: number | null; best_lap: number | null; compound: string | null;
  tyre_age: number | null; stops: number; retired: boolean;
};
export type ReplayState = {
  clock: number; playing: boolean; speed: number; lap: number; total_laps: number;
  busy: boolean; error: string | null; sent: number;
};
export type Message = {
  at: number; lap_number: number | null; category: string | null; flag: string | null; message: string;
};
/** [seconds before now, speed, throttle, brake, gear] */
export type Sample = [number, number, number | null, number | null, number | null];
export type Snapshot = {
  replay: ReplayState; tower: Row[];
  cars: { driver_number: number; x: number; y: number }[];
  traces: Record<string, Sample[]>; race_control: Message[];
  weather: { air_temperature: number; track_temperature: number; rainfall: number } | null;
  lag: number; query_ms: number; screen: Screen | null;
};
/** What the agent asked to show; seq grows with every request */
export type Screen = {
  seq: number; view: "Live" | "Compare" | "Strategy"; drivers: [number, number];
  laps: [number | null, number | null];
};
export type Alert = {
  id: string; at: number; lap: number; kind: string; urgency: "high" | "normal" | "info"; text: string;
};
export type Call = {
  id: number; lap: number; driver: string; model: string; recommendation: string; message: string;
  confidence: number; evidence: { tool: string; fact: string }[];
  prediction: {
    type: "finishes_ahead" | "passes_within" | "pits_within";
    driver: number; other?: number; laps?: number; probability: number;
  } | null;
  came_true: boolean | null; blind: boolean;
};
export type Feed = {
  alerts: Alert[]; calls: Call[];
  scorecard: { calls: number; predictions_decided: number; brier: number | null };
};
export type Lap = {
  driver_number: number; lap_number: number; lap_duration: number | null;
  sector_1: number | null; sector_2: number | null; sector_3: number | null;
  is_pit_out_lap: boolean | null;
};
export type History = {
  gaps: { driver_number: number; lap_number: number; gap_s: number }[];
  laps: Record<string, Lap[]>;
  stints: { driver_number: number; stint_number: number; lap_start: number; compound: string | null }[];
  pits: { driver_number: number; lap_number: number; lane_duration: number | null }[];
};
export type TracePoint = {
  t: number; distance_m: number; speed: number; throttle: number | null; brake: number | null;
};
export type Comparison = { a: TracePoint[]; b: TracePoint[]; delta: [number, number][] };
type Car = { driver: number; seconds: number };
export type PitWindow = {
  loss: number; loss_source: "manual" | "observed" | "default";
  rejoin: { position: number; gap_after: number; ahead: Car | null; behind: Car | null } | null;
};
export type Catch =
  | { error: string }
  | {
      error?: undefined; gap: number; closing_per_lap: number; laps: number | null;
      catches: boolean; laps_left: number; needed_per_lap: number | null;
      chaser_pace: number; target_pace: number;
    };

/** Live snapshots over WebSocket; reconnects on its own. */
export function useLive(selected: number[]) {
  const [data, setData] = useState<Snapshot | null>(null);
  const [connected, setConnected] = useState(false);
  const socket = useRef<WebSocket | null>(null);
  const wanted = useRef(selected);
  wanted.current = selected;

  useEffect(() => {
    let closed = false;
    let retry = 0;
    const open = () => {
      const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
      socket.current = ws;
      ws.onopen = () => {
        setConnected(true);
        ws.send(JSON.stringify({ select: wanted.current }));
      };
      ws.onmessage = (event) => setData(JSON.parse(event.data));
      ws.onclose = () => {
        setConnected(false);
        if (!closed) retry = window.setTimeout(open, 1000);
      };
    };
    open();
    return () => {
      closed = true;
      clearTimeout(retry);
      socket.current?.close();
    };
  }, []);

  useEffect(() => {
    if (socket.current?.readyState === WebSocket.OPEN) {
      socket.current.send(JSON.stringify({ select: selected }));
    }
  }, [selected]);

  return { data, connected };
}

/** GET a URL, again every `every` ms. Null URL: nothing. */
export function usePoll<T>(url: string | null, every = 2000): T | null {
  const [state, setState] = useState<{ url: string; data: T } | null>(null);
  useEffect(() => {
    if (!url) return;
    let stopped = false;
    let timer = 0;
    const load = async () => {
      try {
        const response = await fetch(url);
        if (response.ok && !stopped) setState({ url, data: await response.json() });
      } catch {
        /* the next round tries again */
      }
      if (!stopped) timer = window.setTimeout(load, every);
    };
    load();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [url, every]);
  return state && state.url === url ? state.data : null;
}

export function control(action: string, value?: number) {
  return fetch("/api/control", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action, value }),
  });
}
