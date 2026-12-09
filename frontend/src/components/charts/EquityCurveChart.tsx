import {
  Area,
  AreaChart,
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
import type { EquityPointOut, MarketPerformanceOut } from "../../types";
import { formatShortDate, formatUnits } from "../../utils/format";

interface EquityCurveChartProps {
  points: EquityPointOut[];
  initialBankroll: number;
}

interface EquityTooltipPayload {
  payload: EquityPointOut & { label: string };
}

function EquityTooltip({
  active,
  payload,
}: {
  active?: boolean;
  payload?: EquityTooltipPayload[];
}) {
  if (!active || !payload || payload.length === 0) return null;
  const pt = payload[0].payload;
  return (
    <div className="rounded-lg border border-slate-700 bg-slate-950/95 px-3 py-2 text-xs shadow-xl">
      <div className="font-semibold text-slate-100">{pt.match_label}</div>
      <div className="text-slate-400 font-mono tabular-nums mt-0.5">
        Pick #{pt.index} · {formatShortDate(pt.timestamp)}
      </div>
      <div className="mt-1.5 space-y-0.5 font-mono tabular-nums">
        <div className="flex justify-between gap-4">
          <span className="text-slate-400">PnL Pick:</span>
          <span className={pt.profit_units >= 0 ? "text-emerald-400" : "text-rose-400"}>
            {formatUnits(pt.profit_units, 2, true)}
          </span>
        </div>
        <div className="flex justify-between gap-4">
          <span className="text-slate-400">Bankroll:</span>
          <span className="font-bold text-cyan-400">{formatUnits(pt.bankroll, 2)}</span>
        </div>
      </div>
    </div>
  );
}

export function EquityCurveChart({ points, initialBankroll }: EquityCurveChartProps) {
  const chartData = points.map((p) => ({
    ...p,
    label: `#${p.index}`,
  }));

  return (
    <div className="h-72 w-full">
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={chartData} margin={{ top: 12, right: 16, left: 0, bottom: 4 }}>
          <defs>
            <linearGradient id="bankrollGradient" x1="0" y1="0" x2="0" y2="1">
              <stop offset="5%" stopColor="#10b981" stopOpacity={0.35} />
              <stop offset="95%" stopColor="#10b981" stopOpacity={0.02} />
            </linearGradient>
          </defs>
          <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" vertical={false} />
          <XAxis
            dataKey="label"
            tick={{ fill: "#94a3b8", fontSize: 11 }}
            axisLine={{ stroke: "#334155" }}
            tickLine={false}
          />
          <YAxis
            domain={["auto", "auto"]}
            tick={{ fill: "#94a3b8", fontSize: 11 }}
            axisLine={{ stroke: "#334155" }}
            tickLine={false}
          />
          <Tooltip content={<EquityTooltip />} />
          <ReferenceLine
            y={initialBankroll}
            stroke="#fbbf24"
            strokeDasharray="4 4"
            label={{
              value: `Inicial ${initialBankroll}u`,
              position: "insideTopLeft",
              fill: "#fbbf24",
              fontSize: 11,
            }}
          />
          <Area
            type="monotone"
            dataKey="bankroll"
            stroke="#10b981"
            strokeWidth={2}
            fill="url(#bankrollGradient)"
          />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}

interface MarketBreakdownChartProps {
  breakdown: MarketPerformanceOut[];
}

interface MarketTooltipPayload {
  payload: MarketPerformanceOut;
}

function MarketTooltip({
  active,
  payload,
}: {
  active?: boolean;
  payload?: MarketTooltipPayload[];
}) {
  if (!active || !payload || payload.length === 0) return null;
  const item = payload[0].payload;
  return (
    <div className="rounded-lg border border-slate-700 bg-slate-950/95 px-3 py-2 text-xs shadow-xl font-mono tabular-nums">
      <div className="font-semibold text-slate-100 font-sans mb-1">{item.category}</div>
      <div className="flex justify-between gap-4">
        <span className="text-slate-400">Apuestas:</span>
        <span className="text-slate-200">
          {item.bets_count} ({item.wins} ganadas)
        </span>
      </div>
      <div className="flex justify-between gap-4">
        <span className="text-slate-400">Beneficio:</span>
        <span className={item.profit >= 0 ? "text-emerald-400" : "text-rose-400"}>
          {formatUnits(item.profit, 2, true)}
        </span>
      </div>
      <div className="flex justify-between gap-4">
        <span className="text-slate-400">ROI / Yield:</span>
        <span className={item.roi_pct >= 0 ? "text-emerald-400" : "text-rose-400"}>
          {item.roi_pct >= 0 ? "+" : ""}
          {item.roi_pct.toFixed(2)}%
        </span>
      </div>
      <div className="flex justify-between gap-4">
        <span className="text-slate-400">Hit Rate:</span>
        <span className="text-cyan-400">{item.hit_rate_pct.toFixed(1)}%</span>
      </div>
    </div>
  );
}

// The API's category codes, in Spanish.
const CATEGORY_LABELS: Record<string, string> = {
  "1X2": "1X2",
  Totals: "Goles Más/Menos",
  BTTS: "Ambos marcan",
  "Player Props": "Player props",
};

export function MarketBreakdownChart({ breakdown }: MarketBreakdownChartProps) {
  const data = breakdown.map((row) => ({
    ...row,
    category: CATEGORY_LABELS[row.category] ?? row.category,
  }));
  return (
    <div className="h-64 w-full">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 12, right: 16, left: -8, bottom: 4 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" vertical={false} />
          <XAxis
            dataKey="category"
            tick={{ fill: "#94a3b8", fontSize: 11 }}
            axisLine={{ stroke: "#334155" }}
            tickLine={false}
          />
          <YAxis
            tick={{ fill: "#94a3b8", fontSize: 11 }}
            axisLine={{ stroke: "#334155" }}
            tickLine={false}
            unit="%"
          />
          <Tooltip
            cursor={{ fill: "rgba(148, 163, 184, 0.08)" }}
            content={<MarketTooltip />}
          />
          <ReferenceLine y={0} stroke="#475569" />
          <Bar dataKey="roi_pct" radius={[5, 5, 0, 0]} maxBarSize={44}>
            {data.map((entry, idx) => (
              <Cell
                key={`mkt-${idx}`}
                fill={entry.roi_pct >= 0 ? "#10b981" : "#f43f5e"}
                fillOpacity={0.85}
              />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}
