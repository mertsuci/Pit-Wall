import { useEffect, useMemo, useState } from "react";
import uPlot from "uplot";
import { usePoll, type Comparison, type History, type Lap, type Row, type Screen, type TracePoint } from "../api";
import Chart from "../Chart";
import DriverPicker from "../DriverPicker";
import { COLOUR_A, COLOUR_B, lapTime } from "../format";

type Props = {
  rows: Row[]; history: History | null; selected: number[];
  onSelect: (driver: number, slot: 0 | 1) => void;
  wanted: Screen | null; // laps the agent asked to show
};
/** "last" and "best" follow the replay; a number pins that lap. */
type Choice = "last" | "best" | number;

const timed = (laps: Lap[]) => laps.filter((l) => l.lap_duration != null);

function resolve(laps: Lap[], choice: Choice): Lap | undefined {
  const done = timed(laps);
  if (choice === "last") return done.at(-1);
  if (choice === "best") return [...done].sort((x, y) => x.lap_duration! - y.lap_duration!)[0];
  return done.find((l) => l.lap_number === choice);
}

function join(a: TracePoint[], b: TracePoint[], field: "speed" | "throttle" | "brake"): uPlot.AlignedData {
  const one = (p: TracePoint[]) =>
    [p.map((r) => Math.round(r.distance_m)), p.map((r) => r[field])] as uPlot.AlignedData;
  return uPlot.join([one(a), one(b)]);
}

const metres = (v: number) => `${Math.round(v)} m`;

export default function Compare({ rows, history, selected, onSelect, wanted }: Props) {
  const [choice, setChoice] = useState<[Choice, Choice]>(["last", "last"]);
  useEffect(() => {
    if (wanted) setChoice([wanted.laps[0] ?? "last", wanted.laps[1] ?? "last"]);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wanted?.seq]);
  const lists = selected.map((d) => history?.laps[d] ?? []);
  const [lapA, lapB] = [resolve(lists[0], choice[0]), resolve(lists[1], choice[1])];
  const [a, b] = selected;
  const url = lapA && lapB
    ? `/api/compare?a=${a}&lap_a=${lapA.lap_number}&b=${b}&lap_b=${lapB.lap_number}`
    : null;
  const result = usePoll<Comparison>(url, 5000);
  const code = (n: number) => rows.find((r) => r.driver_number === n)?.code ?? String(n);
  const series = [{ label: code(a), stroke: COLOUR_A }, { label: code(b), stroke: COLOUR_B }];

  const charts = useMemo(() => result && {
    speed: join(result.a, result.b, "speed"),
    throttle: join(result.a, result.b, "throttle"),
    brake: join(result.a, result.b, "brake"),
    delta: [result.delta.map((d) => d[0]), result.delta.map((d) => d[1])] as uPlot.AlignedData,
  }, [result]);

  const sectors = ["sector_1", "sector_2", "sector_3", "lap_duration"] as const;

  return (
    <main className="stack">
      <section className="panel">
        <header>
          <h2>Lap comparison</h2>
          {[0, 1].map((slot) => (
            <div key={slot} className="pick">
              <DriverPicker label={slot ? "B" : "A"} colour={slot ? COLOUR_B : COLOUR_A} rows={rows}
                value={selected[slot]} onChange={(d) => onSelect(d, slot as 0 | 1)} />
              <select
                aria-label="Lap"
                value={String(choice[slot])}
                onChange={(e) => {
                  const v = e.target.value;
                  const next: [Choice, Choice] = [...choice];
                  next[slot] = v === "last" || v === "best" ? v : Number(v);
                  setChoice(next);
                }}
              >
                <option value="last">Last lap</option>
                <option value="best">Best lap</option>
                {timed(lists[slot]).map((l) => <option key={l.lap_number} value={l.lap_number}>Lap {l.lap_number}</option>)}
              </select>
            </div>
          ))}
        </header>
        {lapA && lapB ? (
          <table className="sectors">
            <thead><tr><th className="left">Driver</th><th>Lap</th><th>S1</th><th>S2</th><th>S3</th><th>Time</th></tr></thead>
            <tbody>
              {[lapA, lapB].map((lap, i) => (
                <tr key={i}>
                  <td className="left"><i className="swatch" style={{ background: i ? COLOUR_B : COLOUR_A }} />{code(selected[i])}</td>
                  <td>{lap.lap_number}</td>
                  {sectors.map((s) => {
                    const other = (i ? lapA : lapB)[s];
                    return <td key={s} className={lap[s] != null && other != null && lap[s]! < other ? "faster" : ""}>{lapTime(lap[s])}</td>;
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="empty">No finished lap yet. Press play or jump ahead.</p>
        )}
      </section>
      {charts && (
        <section className="panel">
          <Chart title={`Delta (s) — above zero: ${code(b)} is behind ${code(a)}`} data={charts.delta}
            series={[{ label: "delta", stroke: "#e6e8eb" }]} height={140} x={metres} syncKey="lap" />
          <Chart title="Speed (km/h)" data={charts.speed} series={series} height={260} x={metres} syncKey="lap" />
          <Chart title="Throttle (%)" data={charts.throttle} series={series} height={140} x={metres} y={[0, 105]} syncKey="lap" />
          <Chart title="Brake (on / off)" data={charts.brake} series={series} height={90} x={metres} y={[0, 105]} syncKey="lap" />
          <p className="note">Distance is integrated from speed (~4 samples per second), so it is an estimate.</p>
        </section>
      )}
    </main>
  );
}
