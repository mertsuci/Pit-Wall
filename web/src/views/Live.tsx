import { useMemo } from "react";
import uPlot from "uplot";
import type { Sample, Snapshot } from "../api";
import Chart from "../Chart";
import DriverPicker from "../DriverPicker";
import { COLOUR_A, COLOUR_B } from "../format";
import Tower from "../Tower";
import TrackMap from "../TrackMap";

type Props = {
  data: Snapshot; track: [number, number][]; selected: number[];
  onSelect: (driver: number, slot: 0 | 1) => void;
};

/** Both drivers' samples on one time axis. */
function join(a: Sample[], b: Sample[], field: 1 | 2 | 3 | 4): uPlot.AlignedData {
  const one = (s: Sample[]) => [s.map((r) => r[0]), s.map((r) => r[field])] as uPlot.AlignedData;
  return uPlot.join([one(a), one(b)]);
}

const ago = (v: number) => (v === 0 ? "now" : `${Math.round(v * 10) / 10}s`);

export default function Live({ data, track, selected, onSelect }: Props) {
  const [a, b] = selected;
  const code = (n: number) => data.tower.find((r) => r.driver_number === n)?.code ?? String(n);
  const series = [
    { label: code(a), stroke: COLOUR_A },
    { label: code(b), stroke: COLOUR_B },
  ];
  const [speed, throttle, brake, gear] = useMemo(
    () => ([1, 2, 3, 4] as const).map((f) => join(data.traces[a] ?? [], data.traces[b] ?? [], f)),
    [data.traces, a, b],
  );
  const last = (n: number) => data.traces[n]?.at(-1);

  return (
    <main className="live">
      <Tower rows={data.tower} selected={selected} onSelect={onSelect} />

      <section className="panel telemetry">
        <header>
          <h2>Telemetry</h2>
          <DriverPicker label="A" colour={COLOUR_A} rows={data.tower} value={a} onChange={(d) => onSelect(d, 0)} />
          <DriverPicker label="B" colour={COLOUR_B} rows={data.tower} value={b} onChange={(d) => onSelect(d, 1)} />
        </header>
        <div className="readouts">
          {[a, b].map((n, i) => (
            <div key={i} style={{ borderColor: i ? COLOUR_B : COLOUR_A }}>
              <b>{code(n)}</b>
              <span><strong>{last(n)?.[1] ?? "–"}</strong> km/h</span>
              <span>gear <strong>{last(n)?.[4] ?? "–"}</strong></span>
              <span>thr <strong>{last(n)?.[2] ?? "–"}</strong>%</span>
              <span className={last(n)?.[3] ? "braking" : "muted"}>BRAKE</span>
            </div>
          ))}
        </div>
        <Chart title="Speed (km/h)" data={speed} series={series} height={200} x={ago} y={[0, 370]} syncKey="live" />
        <Chart title="Throttle (%)" data={throttle} series={series} height={110} x={ago} y={[0, 105]} syncKey="live" />
        <Chart title="Brake (on / off)" data={brake} series={series} height={80} x={ago} y={[0, 105]} syncKey="live" />
        <Chart title="Gear" data={gear} series={series} height={100} x={ago} y={[0, 8]} syncKey="live" />
      </section>

      <div className="side">
        <TrackMap track={track} cars={data.cars} rows={data.tower} selected={selected} />
        <section className="panel messages">
          <header><h2>Race control</h2></header>
          <ul>
            {data.race_control.map((m, i) => (
              <li key={`${m.at}-${i}`}>
                <span className="muted">{m.lap_number ? `L${m.lap_number}` : ""}</span>
                {m.message}
              </li>
            ))}
          </ul>
        </section>
      </div>
    </main>
  );
}
