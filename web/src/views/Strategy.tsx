import { useMemo, useState } from "react";
import uPlot from "uplot";
import { usePoll, type Catch, type History, type PitWindow, type Row } from "../api";
import Chart from "../Chart";
import DriverPicker from "../DriverPicker";
import { COLOUR_A, COLOUR_B, COMPOUNDS, lapTime, seconds } from "../format";

type Props = {
  rows: Row[]; history: History | null; selected: number[]; totalLaps: number;
  onSelect: (driver: number, slot: 0 | 1) => void;
};

const LOSS_SOURCE = { manual: "your value", observed: "measured from stops so far", default: "assumed, no stop seen yet" };

function PitCard({ rows, driver, onDriver }: { rows: Row[]; driver: number; onDriver: (d: number) => void }) {
  const [loss, setLoss] = useState("");
  const value = Number(loss);
  const manual = loss !== "" && value > 0 && value < 120 ? `&loss=${value}` : "";
  const result = usePoll<PitWindow>(`/api/strategy/pit?driver=${driver}${manual}`, 1000);
  const code = (n: number) => rows.find((r) => r.driver_number === n)?.code ?? String(n);
  const r = result?.rejoin;
  return (
    <section className="panel card">
      <header>
        <h2>If we box now</h2>
        <DriverPicker label="Driver" rows={rows} value={driver} onChange={onDriver} />
        <label>
          Pit loss (s)
          <input type="number" min="1" max="119" step="0.5" value={loss} placeholder={result?.loss.toFixed(1)}
            onChange={(e) => setLoss(e.target.value)} />
        </label>
      </header>
      {r ? (
        <>
          <p className="headline">Rejoins <strong>P{r.position}</strong></p>
          <dl>
            <dt>Car ahead</dt><dd>{r.ahead ? `${code(r.ahead.driver)}, ${seconds(r.ahead.seconds)} s up the road` : "none"}</dd>
            <dt>Car behind</dt><dd>{r.behind ? `${code(r.behind.driver)}, ${seconds(r.behind.seconds)} s back` : "none"}</dd>
            <dt>Gap to leader after</dt><dd>{seconds(r.gap_after)} s</dd>
            <dt>Pit loss used</dt><dd>{seconds(result!.loss)} s ({LOSS_SOURCE[result!.loss_source]})</dd>
          </dl>
        </>
      ) : (
        <p className="empty">{result ? "No gap known for this car (retired or lapped)." : "…"}</p>
      )}
      <p className="note">Assumes the others keep their gaps and do not stop. Safety car not modelled.</p>
    </section>
  );
}

function CatchCard({ rows, chaser, target, onSelect }: {
  rows: Row[]; chaser: number; target: number; onSelect: Props["onSelect"];
}) {
  const result = usePoll<Catch>(`/api/strategy/catch?chaser=${chaser}&target=${target}`, 1000);
  return (
    <section className="panel card">
      <header>
        <h2>Laps to catch</h2>
        <DriverPicker label="Chaser" rows={rows} value={chaser} onChange={(d) => onSelect(d, 1)} />
        <DriverPicker label="Target" rows={rows} value={target} onChange={(d) => onSelect(d, 0)} />
      </header>
      {!result ? <p className="empty">…</p> : result.error !== undefined ? <p className="empty">{result.error}</p> : (
        <>
          <p className="headline">
            {result.laps == null ? "Not closing" : result.catches ? <>Catches in <strong>{result.laps}</strong> laps</> : <>Needs <strong>{result.laps}</strong> laps, {result.laps_left} left</>}
          </p>
          <dl>
            <dt>Gap now</dt><dd>{seconds(result.gap, 3)} s</dd>
            <dt>Gaining per lap</dt><dd>{result.closing_per_lap.toFixed(3)} s</dd>
            <dt>Needed to catch by the flag</dt><dd>{seconds(result.needed_per_lap, 3)} s per lap</dd>
            <dt>Pace (chaser / target)</dt><dd>{lapTime(result.chaser_pace)} / {lapTime(result.target_pace)}</dd>
          </dl>
        </>
      )}
      <p className="note">Pace: median of the last 5 clean laps. Tyre wear and overtaking are not modelled.</p>
    </section>
  );
}

function Stints({ rows, history, totalLaps }: { rows: Row[]; history: History; totalLaps: number }) {
  return (
    <section className="panel stints">
      <header><h2>Tyre stints</h2></header>
      {rows.map((row) => {
        const own = history.stints.filter((s) => s.driver_number === row.driver_number);
        return (
          <div key={row.driver_number} className="stint-row">
            <span>{row.code}</span>
            <div className="stint-track">
              {own.map((s, i) => {
                const end = own[i + 1] ? own[i + 1].lap_start - 1 : Math.max(row.laps_done, s.lap_start);
                const c = COMPOUNDS[s.compound ?? ""] ?? { letter: "?", colour: "#8b929c" };
                return (
                  <i key={s.stint_number} title={`${s.compound ?? "unknown"}: laps ${s.lap_start}–${end}`}
                    style={{
                      left: `${((s.lap_start - 1) / totalLaps) * 100}%`,
                      width: `calc(${((end - s.lap_start + 1) / totalLaps) * 100}% - 2px)`,
                      background: c.colour,
                    }}>
                    {c.letter} {end - s.lap_start + 1}
                  </i>
                );
              })}
            </div>
          </div>
        );
      })}
    </section>
  );
}

export default function Strategy({ rows, history, selected, totalLaps, onSelect }: Props) {
  const [a, b] = selected;
  // Whoever of the two selected cars is behind is the chaser
  const position = (n: number) => rows.find((r) => r.driver_number === n)?.position ?? 99;
  const [target, chaser] = position(a) <= position(b) ? [a, b] : [b, a];

  const gaps = useMemo(() => {
    if (!history?.gaps.length) return null;
    const drivers = [...new Set(history.gaps.map((g) => g.driver_number))]
      // selected last, so their lines are drawn on top
      .sort((x, y) => [a, b].indexOf(x) - [a, b].indexOf(y));
    const tables = drivers.map((d) => {
      const own = history.gaps.filter((g) => g.driver_number === d);
      return [own.map((g) => g.lap_number), own.map((g) => g.gap_s)] as uPlot.AlignedData;
    });
    return { drivers, data: uPlot.join(tables) };
  }, [history, a, b]);
  const code = (n: number) => rows.find((r) => r.driver_number === n)?.code ?? String(n);

  return (
    <main className="stack">
      <div className="cards">
        <PitCard rows={rows} driver={chaser} onDriver={(d) => onSelect(d, chaser === a ? 0 : 1)} />
        <CatchCard rows={rows} chaser={chaser} target={target}
          onSelect={(d, slot) => onSelect(d, slot === 1 ? (chaser === a ? 0 : 1) : (target === a ? 0 : 1))} />
      </div>
      {history && <Stints rows={rows} history={history} totalLaps={totalLaps} />}
      {gaps ? (
        <section className="panel">
          <Chart title="Gap to leader at the end of each lap (s)" height={320} data={gaps.data}
            x={(v) => `L${v}`}
            series={gaps.drivers.map((d) => ({
              label: code(d),
              stroke: d === a ? COLOUR_A : d === b ? COLOUR_B : "#4a525f",
              width: d === a || d === b ? 2 : 1,
            }))} />
        </section>
      ) : (
        <p className="empty">The gap chart appears after the first finished lap.</p>
      )}
    </main>
  );
}
