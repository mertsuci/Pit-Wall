import { useState } from "react";
import type { Row } from "./api";
import { COLOUR_A, COLOUR_B, COMPOUNDS, lapTime } from "./format";

type Props = { rows: Row[]; selected: number[]; onSelect: (driver: number, slot: 0 | 1) => void };

function gap(row: Row, mode: "gap" | "int") {
  if (row.retired) return "OUT";
  if (row.position === 1) return mode === "gap" ? "Leader" : "–";
  const [s, laps] = mode === "gap" ? [row.gap_s, row.gap_laps] : [row.interval_s, row.interval_laps];
  if (laps) return `+${laps} lap${laps > 1 ? "s" : ""}`;
  return s == null ? "–" : `+${s.toFixed(3)}`;
}

export function Tyre({ compound }: { compound: string | null }) {
  const c = compound ? COMPOUNDS[compound] : undefined;
  if (!c) return <span className="tyre">?</span>;
  return (
    <span className="tyre" style={{ borderColor: c.colour, color: c.colour }} title={compound!}>
      {c.letter}
    </span>
  );
}

export default function Tower({ rows, selected, onSelect }: Props) {
  const [mode, setMode] = useState<"gap" | "int">("gap");
  const best = Math.min(...rows.map((r) => r.best_lap ?? Infinity));
  return (
    <section className="panel tower">
      <header>
        <h2>Timing</h2>
        <div className="segmented">
          <button className={mode === "gap" ? "on" : ""} onClick={() => setMode("gap")}>Gap</button>
          <button className={mode === "int" ? "on" : ""} onClick={() => setMode("int")}>Interval</button>
        </div>
      </header>
      <table>
        <thead>
          <tr>
            <th>P</th><th className="left">Driver</th><th>{mode === "gap" ? "Gap" : "Int"}</th>
            <th>Last</th><th>Best</th><th className="left">Tyre</th><th>Pit</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const slot = selected.indexOf(row.driver_number);
            return (
              <tr
                key={row.driver_number}
                className={[row.retired ? "retired" : "", slot >= 0 ? "picked" : ""].join(" ")}
                style={slot >= 0 ? { boxShadow: `inset 3px 0 0 ${slot ? COLOUR_B : COLOUR_A}` } : undefined}
                onClick={(e) => onSelect(row.driver_number, e.shiftKey || e.metaKey ? 1 : 0)}
                title="Click: driver A · Shift-click: driver B"
              >
                <td>{row.position ?? "–"}</td>
                <td className="left">
                  <i className="team" style={{ background: `#${row.team_colour ?? "666"}` }} />
                  <b>{row.code}</b>
                  {slot >= 0 && <em style={{ color: slot ? COLOUR_B : COLOUR_A }}>{slot ? "B" : "A"}</em>}
                </td>
                <td>{gap(row, mode)}</td>
                <td className={row.last_lap != null && row.last_lap === best ? "fastest" : ""}>{lapTime(row.last_lap)}</td>
                <td className={row.best_lap === best ? "fastest" : ""}>{lapTime(row.best_lap)}</td>
                <td className="left"><Tyre compound={row.compound} /> {row.tyre_age ?? ""}</td>
                <td>{row.stops}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}
