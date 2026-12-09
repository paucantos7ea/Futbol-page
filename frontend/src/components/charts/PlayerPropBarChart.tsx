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
  key: string;
  label: string;
  date: string;
  opponent: string;
  isHome: boolean;
  minutes: number;
  value: number;
  isHit: boolean;
  result: string | null;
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
        {item.isHome ? "Local vs" : "Visitante en"} {item.opponent}
        {item.result ? <span className="ml-1.5 font-mono text-slate-400">({item.result})</span> : null}
      </div>
      <div className="text-slate-400 font-mono tabular-nums mt-0.5">
        {item.date} · {item.minutes} min jugados
      </div>
      <div className="mt-1.5 flex items-center justify-between gap-4 font-mono tabular-nums">
        <span className="text-slate-300">{metricLabel}:</span>
        <span className={item.isHit ? "font-bold text-emerald-400" : "font-bold text-rose-400"}>
          {item.value} ({item.isHit ? `supera ${line}` : `no supera ${line}`})
        </span>
      </div>
    </div>
  );
}

function shortOpponent(log: PlayerPropMatchLog): string {
  const short = (log.opponent_short_name || "").trim();
  if (short) return short.toUpperCase().slice(0, 4);
  return log.opponent_name.slice(0, 3).toUpperCase();
}

export function PlayerPropBarChart({ logs, line, metricLabel }: PlayerPropBarChartProps) {
  if (logs.length === 0) {
    return (
      <div className="flex h-72 w-full items-center justify-center rounded-lg border border-dashed border-slate-800 text-sm text-slate-500">
        Sin partidos jugados esta temporada.
      </div>
    );
  }

  // Chronological order left-to-right (oldest -> newest). The API sends newest first.
  const data: ChartDatum[] = [...logs].reverse().map((log) => ({
    key: String(log.match_id),
    label: `${shortOpponent(log)} ${log.is_home ? "(L)" : "(V)"}`,
    date: formatShortDate(log.kickoff_utc),
    opponent: log.opponent_name,
    isHome: log.is_home,
    minutes: log.minutes_played,
    value: log.value,
    isHit: log.value > line,
    result:
      log.team_goals !== null && log.opponent_goals !== null
        ? `${log.team_goals}-${log.opponent_goals}`
        : null,
  }));

  const maxVal = Math.max(line + 1, ...data.map((d) => d.value), 3);
  // Opponent + venue labels only fit side by side for a handful of matches.
  const crowded = data.length > 6;

  return (
    <div className="h-72 w-full">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart
          data={data}
          margin={{ top: 14, right: 16, left: -12, bottom: crowded ? 22 : 4 }}
        >
          <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" vertical={false} />
          <XAxis
            dataKey="key"
            tickFormatter={(_value: string, index: number) => data[index]?.label ?? ""}
            interval={0}
            angle={crowded ? -40 : 0}
            textAnchor={crowded ? "end" : "middle"}
            height={crowded ? 46 : 30}
            tick={{ fill: "#94a3b8", fontSize: crowded ? 10 : 11 }}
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
          <Bar dataKey="value" radius={[5, 5, 0, 0]} maxBarSize={38} minPointSize={3}>
            {data.map((entry) => (
              <Cell
                key={`bar-${entry.key}`}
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
