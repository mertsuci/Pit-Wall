import { useEffect, useRef } from "react";
import uPlot from "uplot";

type Props = {
  data: uPlot.AlignedData;
  series: { label: string; stroke: string; width?: number; dash?: number[] }[];
  height: number;
  title: string;
  x?: (v: number) => string;
  y?: [number, number];
  syncKey?: string;
};

const AXIS = { stroke: "#8b929c", grid: { stroke: "#22262e", width: 1 }, ticks: { show: false }, font: "11px system-ui" };

/** A thin uPlot wrapper: built once per set of series, then only fed new data. */
export default function Chart({ data, series, height, title, x, y, syncKey }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const plot = useRef<uPlot | null>(null);
  const latest = useRef(data);
  latest.current = data;
  const identity = JSON.stringify([series, height, y, syncKey]);

  useEffect(() => {
    const node = box.current!;
    const chart = new uPlot(
      {
        width: node.clientWidth,
        height,
        legend: { show: false },
        cursor: { y: false, sync: syncKey ? { key: syncKey } : undefined },
        scales: { x: { time: false }, y: y ? { range: y } : {} },
        axes: [
          { ...AXIS, size: 24, values: (_u, ticks) => ticks.map((v) => (x ? x(v) : String(v))) },
          { ...AXIS, size: 44, values: (_u, ticks) => ticks.map((v) => String(+v.toFixed(3))) },
        ],
        series: [{}, ...series.map((s) => ({ ...s, width: s.width ?? 1.5, spanGaps: true, points: { show: false } }))],
        plugins: [tooltip(x)],
      },
      latest.current,
      node,
    );
    plot.current = chart;
    const resize = new ResizeObserver(() => chart.setSize({ width: node.clientWidth, height }));
    resize.observe(node);
    return () => {
      resize.disconnect();
      chart.destroy();
      plot.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [identity]);

  useEffect(() => {
    plot.current?.setData(data);
  }, [data]);

  return (
    <figure className="chart">
      <figcaption>{title}</figcaption>
      <div ref={box} />
    </figure>
  );
}

function tooltip(x?: (v: number) => string): uPlot.Plugin {
  const tip = document.createElement("div");
  tip.className = "tip";
  return {
    hooks: {
      init: (u) => u.over.appendChild(tip),
      setCursor: (u) => {
        const i = u.cursor.idx;
        if (i == null || (u.cursor.left ?? -1) < 0) {
          tip.style.display = "none";
          return;
        }
        const at = u.data[0][i];
        const lines = u.series.slice(1).flatMap((s, n) => {
          const v = u.data[n + 1][i];
          return v == null ? [] : [`${s.label} ${Math.round(v * 1000) / 1000}`];
        });
        tip.textContent = [x ? x(at) : String(at), ...lines].join("\n");
        tip.style.display = "block";
        const left = u.cursor.left!;
        tip.style.left = `${left > u.over.clientWidth - 110 ? left - 100 : left + 10}px`;
      },
    },
  };
}
