import type { ReactNode } from "react";

interface KpiCardProps {
  label: string;
  value: string | number;
  sublabel?: string;
  tone?: "default" | "emerald" | "rose" | "amber" | "cyan";
  icon?: ReactNode;
}

const TONE_TEXT: Record<NonNullable<KpiCardProps["tone"]>, string> = {
  default: "text-slate-100",
  emerald: "text-emerald-400",
  rose: "text-rose-400",
  amber: "text-amber-400",
  cyan: "text-cyan-400",
};

export function KpiCard({
  label,
  value,
  sublabel,
  tone = "default",
  icon,
}: KpiCardProps) {
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-4 shadow-sm">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-medium uppercase tracking-wider text-slate-400">
          {label}
        </span>
        {icon && <span className="text-slate-500">{icon}</span>}
      </div>
      <div className={`mt-2 text-2xl font-bold font-mono tabular-nums ${TONE_TEXT[tone]}`}>
        {value}
      </div>
      {sublabel && (
        <div className="mt-1 text-xs text-slate-400 tabular-nums">{sublabel}</div>
      )}
    </div>
  );
}
