import React from "react";

interface Props {
  data: number[];
  color?: string;
  max?: number;
  min?: number;
  height?: number;
}

export const Sparkline: React.FC<Props> = ({
  data,
  color = "#22d3ee",
  max,
  min = 0,
  height = 48,
}) => {
  const width = 220;
  if (!data.length) {
    return <div style={{ height }} className="w-full rounded bg-slate-200/70 dark:bg-slate-900/50" />;
  }

  const hi = max !== undefined ? max : Math.max(...data, min + 1);
  const lo = min;
  const span = Math.max(hi - lo, 0.001);

  const points = data.map((val, idx) => {
    const x = data.length === 1 ? width : (idx / (data.length - 1)) * width;
    const clamped = Math.max(lo, Math.min(hi, val));
    const y = height - ((clamped - lo) / span) * (height - 6) - 3;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });

  const polyline = points.join(" ");
  const area = `0,${height} ${polyline} ${width},${height}`;

  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      preserveAspectRatio="none"
      className="w-full overflow-visible"
      style={{ height }}
    >
      <defs>
        <linearGradient id={`grad-${color.replace("#", "")}`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity="0.28" />
          <stop offset="100%" stopColor={color} stopOpacity="0.0" />
        </linearGradient>
      </defs>
      <polygon points={area} fill={`url(#grad-${color.replace("#", "")})`} />
      <polyline
        fill="none"
        stroke={color}
        strokeWidth="2"
        strokeLinejoin="round"
        strokeLinecap="round"
        points={polyline}
      />
    </svg>
  );
};
