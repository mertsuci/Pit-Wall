import type { Row } from "./api";

export default function DriverPicker({ rows, value, onChange, colour, label }: {
  rows: Row[]; value: number; onChange: (driver: number) => void; colour?: string; label: string;
}) {
  return (
    <label>
      {colour && <i className="swatch" style={{ background: colour }} />}
      {label}
      <select value={value} onChange={(e) => onChange(Number(e.target.value))}>
        {rows.map((r) => <option key={r.driver_number} value={r.driver_number}>{r.code}</option>)}
      </select>
    </label>
  );
}
