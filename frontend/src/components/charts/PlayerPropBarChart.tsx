import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { PlayerPropMatchLog } from "../../types";
import { formatShortDate } from "../../utils/format";

interface PlayerPropBarChartProps {
  logs: PlayerPropMatchLog[];
  line: number;
  metricLabel: string;
}

interface ChartDatum {
  label: string;
  date: string;
  opponent: string;
  isHome: boolean;
  minutes: number;
  value: number;
  isHit: boolean;
}

interface TooltipPayloadItem {
  payload: ChartDatum;
}

function CustomPropTooltip({
  active,
  payload,
  metricLabel,
  line,
}: {
  active?: boolean;
  payload?: TooltipPayloadItem[];
  metricLabel: string;
  line: number;
}) {
  if (!active || !payload || payload.length === 0) return null;
  const item = payload[0].payload;
  return (
    <div className="rounded-lg border border-slate-700 bg-slate-950/95 px-3 py-2 text-xs shadow-xl">
      <div className="font-semibold text-slate-100">
        {item.isHome ? "vs" : "@"} {item.opponent}
      </div>
      <div className="text-slate-400 font-mono tabular-nums mt-0.5">
        {item.date} · {item.minutes}&apos; min
      </div>
      <div className="mt-1.5 flex items-center justify-between gap-4 font-mono tabular-nums">
        <span className="text-slate-300">{metricLabel}:</span>
        <span className={item.isHit ? "font-bold text-emerald-400" : "font-bold text-rose-400"}>
          {item.value} ({item.isHit ? `HIT > ${line}` : `MISS ≤ ${line}`})
        </span>
      </div>
    </div>
  );
}

export function PlayerPropBarChart({
  logs,
  line,
  metricLabel,
}: PlayerPropBarChartProps) {
  // Show chronological order left-to-right (oldest -> newest)
  const data: ChartDatum[] = [...logs]
    .reverse()
    .map((log) => {
      const dateStr = formatShortDate(log.kickoff_utc);
      return {
        label: `${log.is_home ? "vs" : "@"} ${log.opponent_name.slice(0, 3).toUpperCase()}`,
        date: dateStr,
        opponent: log.opponent_name,
        isHome: log.is_home,
        minutes: log.minutes_played,
        value: log.value,
        isHit: log.value > line,
      };
    });

  const maxVal = Math.max(line + 1, ...data.map((d) => d.value), 3);

  return (
    <div className="h-72 w-full">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 14, right: 16, left: -12, bottom: 4 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" vertical={false} />
          <XAxis
            dataKey="label"
            tick={{ fill: "#94a3b8", fontSize: 11 }}
            axisLine={{ stroke: "#334155" }}
            tickLine={false}
          />
          <YAxis
            domain={[0, Math.ceil(maxVal)]}
            allowDecimals={false}
            tick={{ fill: "#94a3b8", fontSize: 11 }}
            axisLine={{ stroke: "#334155" }}
            tickLine={false}
          />
          <Tooltip
            cursor={{ fill: "rgba(148, 163, 184, 0.08)" }}
            content={<CustomPropTooltip metricLabel={metricLabel} line={line} />}
          />
          <ReferenceLine
            y={line}
            stroke="#fbbf24"
            strokeDasharray="5 4"
            strokeWidth={2}
            label={{
              value: `Línea ${line}`,
              position: "insideTopRight",
              fill: "#fbbf24",
              fontSize: 11,
            }}
          />
          <Bar dataKey="value" radius={[5, 5, 0, 0]} maxBarSize={38}>
            {data.map((entry, idx) => (
              <Cell
                key={`bar-${idx}`}
                fill={entry.isHit ? "#10b981" : "#f43f5e"}
                fillOpacity={entry.isHit ? 0.9 : 0.72}
              />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}
