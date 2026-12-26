import { useMemo } from "react";
import type { Row, Snapshot } from "./api";
import { COLOUR_A, COLOUR_B } from "./format";

type Props = { track: [number, number][]; cars: Snapshot["cars"]; rows: Row[]; selected: number[] };

export default function TrackMap({ track, cars, rows, selected }: Props) {
  const view = useMemo(() => {
    if (!track.length) return null;
    const xs = track.map((p) => p[0]);
    const ys = track.map((p) => p[1]);
    const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
    // Turn the circuit so its long side is horizontal
    const tall = y1 - y0 > x1 - x0;
    const place = (x: number, y: number): [number, number] => (tall ? [y, x] : [x, -y]);
    const points = track.map(([x, y]) => place(x, y));
    const px = points.map((p) => p[0]);
    const py = points.map((p) => p[1]);
    const width = Math.max(...px) - Math.min(...px);
    const height = Math.max(...py) - Math.min(...py);
    const pad = width * 0.07;
    return {
      place,
      unit: width / 100,
      line: points.map((p) => p.join(",")).join(" "),
      box: `${Math.min(...px) - pad} ${Math.min(...py) - pad} ${width + 2 * pad} ${height + 2 * pad}`,
    };
  }, [track]);

  const info = new Map(rows.map((r) => [r.driver_number, r]));
  // Draw the selected cars last so they are on top
  const ordered = [...cars].sort((a, b) => selected.indexOf(a.driver_number) - selected.indexOf(b.driver_number));

  return (
    <section className="panel map">
      <header><h2>Track</h2></header>
      {view ? (
        <svg viewBox={view.box} role="img" aria-label="Car positions on the circuit">
          <polyline points={view.line} fill="none" stroke="#3a414c" strokeWidth={view.unit * 2.2} strokeLinejoin="round" strokeLinecap="round" />
          {ordered.map((car) => {
            const row = info.get(car.driver_number);
            if (!row || row.retired) return null;
            const [x, y] = view.place(car.x, car.y);
            const slot = selected.indexOf(car.driver_number);
            const r = view.unit * (slot >= 0 ? 2 : 1.4);
            return (
              <g key={car.driver_number} className="car" style={{ transform: `translate(${x}px, ${y}px)` }}>
                <circle r={r} fill={`#${row.team_colour ?? "888"}`}
                  stroke={slot === 0 ? COLOUR_A : slot === 1 ? COLOUR_B : "#0d0f12"}
                  strokeWidth={view.unit * (slot >= 0 ? 0.9 : 0.4)} />
                {slot >= 0 && (
                  <text y={-r - view.unit} textAnchor="middle" fontSize={view.unit * 4}>{row.code}</text>
                )}
                <title>{`P${row.position ?? "?"} ${row.code}`}</title>
              </g>
            );
          })}
        </svg>
      ) : (
        <p className="empty">No location data. Run <code>make fetch DRIVERS=all</code>.</p>
      )}
    </section>
  );
}
