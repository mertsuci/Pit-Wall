export const COLOUR_A = "#338ced";
export const COLOUR_B = "#e76624";

export function lapTime(s: number | null | undefined): string {
  if (s == null) return "–";
  const m = Math.floor(s / 60);
  return m ? `${m}:${(s - 60 * m).toFixed(3).padStart(6, "0")}` : s.toFixed(3);
}

export const seconds = (s: number | null | undefined, digits = 1) => (s == null ? "–" : s.toFixed(digits));

export const COMPOUNDS: Record<string, { letter: string; colour: string }> = {
  SOFT: { letter: "S", colour: "#e5484d" },
  MEDIUM: { letter: "M", colour: "#e9c132" },
  HARD: { letter: "H", colour: "#e6e8eb" },
  INTERMEDIATE: { letter: "I", colour: "#3fb950" },
  WET: { letter: "W", colour: "#338ced" },
};
