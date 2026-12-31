import { useState } from "react";

import { formatQuantity } from "../lib/format";
import type { ConsumptionTrendSeries } from "../types/api";

interface ConsumptionTrendChartProps {
  series: ConsumptionTrendSeries[];
}

export function ConsumptionTrendChart({ series }: ConsumptionTrendChartProps) {
  const [selectedIndex, setSelectedIndex] = useState(0);

  if (series.length === 0) {
    return (
      <p className="rounded-xl bg-stone-50 px-4 py-6 text-center text-xs text-stone-500">
        No trend data yet. Record consumption across multiple days to visualize historical vs
        predicted usage.
      </p>
    );
  }

  const safeIdx = selectedIndex < series.length ? selectedIndex : 0;
  const active = series[safeIdx];
  const buckets = active.buckets;

  const maxActual = Math.max(0, ...buckets.map((b) => Number(b.actual_quantity)));
  const maxPred = Math.max(
    0,
    ...buckets.map((b) => (b.predicted_quantity ? Number(b.predicted_quantity) : 0)),
  );
  const maxVal = Math.max(1, maxActual, maxPred) * 1.15;

  const width = 640;
  const height = 210;
  const padLeft = 40;
  const padRight = 16;
  const padTop = 18;
  const padBottom = 34;
  const innerW = width - padLeft - padRight;
  const innerH = height - padTop - padBottom;
  const stepX = buckets.length > 0 ? innerW / buckets.length : innerW;
  const barW = Math.max(10, Math.min(36, stepX * 0.6));

  const yFor = (val: number) => padTop + innerH - (val / maxVal) * innerH;
  const predValue = buckets.find((b) => b.predicted_quantity !== null)?.predicted_quantity;
  const hasForecastLine =
    predValue !== undefined &&
    predValue !== null &&
    active.confidence !== "INSUFFICIENT_DATA" &&
    !active.inactive_detected;
  const predY = hasForecastLine ? yFor(Number(predValue)) : null;

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap gap-1.5">
          {series.map((item, idx) => (
            <button
              key={`${item.inventory_item_id ?? item.item_name}-${item.unit}`}
              type="button"
              onClick={() => setSelectedIndex(idx)}
              className={`rounded-lg px-2.5 py-1 text-xs font-medium transition ${
                idx === safeIdx
                  ? "bg-emerald-700 text-white shadow-xs"
                  : "bg-stone-100 text-stone-700 hover:bg-stone-200"
              }`}
            >
              {item.item_name}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-3 text-[11px] text-stone-500">
          <span className="inline-flex items-center gap-1">
            <span className="h-2.5 w-2.5 rounded-sm bg-emerald-600" aria-hidden="true" />
            Actual ({active.unit})
          </span>
          {hasForecastLine && (
            <span className="inline-flex items-center gap-1">
              <span
                className="inline-block h-0.5 w-4 border-t-2 border-dashed border-amber-500"
                aria-hidden="true"
              />
              Predicted ({formatQuantity(predValue)} {active.unit})
            </span>
          )}
        </div>
      </div>

      <div className="w-full overflow-x-auto rounded-xl border border-stone-100 bg-stone-50/60 p-2">
        <svg
          viewBox={`0 0 ${width} ${height}`}
          role="img"
          aria-label={`Consumption trend chart for ${active.item_name}`}
          className="h-52 w-full min-w-[380px]"
        >
          {[0, 0.5, 1].map((fraction) => {
            const val = maxVal * fraction;
            const y = yFor(val);
            return (
              <g key={fraction}>
                <line
                  x1={padLeft}
                  y1={y}
                  x2={width - padRight}
                  y2={y}
                  stroke="#e7e5e4"
                  strokeWidth="1"
                />
                <text
                  x={padLeft - 6}
                  y={y + 3}
                  textAnchor="end"
                  fontSize="10"
                  fill="#78716c"
                >
                  {val >= 10 ? Math.round(val) : val.toFixed(1)}
                </text>
              </g>
            );
          })}

          {buckets.map((bucket, idx) => {
            const val = Number(bucket.actual_quantity);
            const barH = Math.max(0, (val / maxVal) * innerH);
            const x = padLeft + idx * stepX + (stepX - barW) / 2;
            const y = padTop + innerH - barH;
            return (
              <g key={`${bucket.label}-${idx}`}>
                <rect
                  x={x}
                  y={y}
                  width={barW}
                  height={barH}
                  rx="4"
                  fill={val > 0 ? "#059669" : "#e7e5e4"}
                >
                  <title>{`${bucket.label}: ${formatQuantity(bucket.actual_quantity)} ${active.unit}`}</title>
                </rect>
                {(buckets.length <= 8 || idx % 2 === 0 || idx === buckets.length - 1) && (
                  <text
                    x={padLeft + idx * stepX + stepX / 2}
                    y={height - 12}
                    textAnchor="middle"
                    fontSize="10"
                    fill="#78716c"
                  >
                    {bucket.label}
                  </text>
                )}
              </g>
            );
          })}

          {predY !== null && (
            <line
              x1={padLeft}
              y1={predY}
              x2={width - padRight}
              y2={predY}
              stroke="#f59e0b"
              strokeWidth="2"
              strokeDasharray="6 4"
            />
          )}
        </svg>
      </div>

      {!hasForecastLine && (
        <p className="text-[11px] text-stone-500">
          {active.inactive_detected
            ? "Predicted line hidden because recent activity is inactive."
            : "Predicted baseline hidden until sufficient consistent history is logged."}
        </p>
      )}
    </div>
  );
}
