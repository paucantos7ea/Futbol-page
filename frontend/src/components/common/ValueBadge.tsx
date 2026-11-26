import type { ReactNode } from "react";

type BadgeVariant = "ev" | "edge" | "won" | "lost" | "pending" | "void" | "model" | "warn";

interface ValueBadgeProps {
  variant?: BadgeVariant;
  children: ReactNode;
  className?: string;
}

const VARIANT_CLASSES: Record<BadgeVariant, string> = {
  ev: "bg-emerald-500/15 text-emerald-400 border-emerald-500/30",
  edge: "bg-cyan-500/15 text-cyan-400 border-cyan-500/30",
  won: "bg-emerald-500/15 text-emerald-400 border-emerald-500/30",
  lost: "bg-rose-500/15 text-rose-400 border-rose-500/30",
  pending: "bg-amber-500/15 text-amber-400 border-amber-500/30",
  void: "bg-slate-700/40 text-slate-300 border-slate-600/50",
  model: "bg-cyan-500/10 text-cyan-400 border-cyan-500/25",
  warn: "bg-amber-500/15 text-amber-400 border-amber-500/30",
};

export function ValueBadge({ variant = "ev", children, className = "" }: ValueBadgeProps) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs font-mono font-semibold tabular-nums ${VARIANT_CLASSES[variant]} ${className}`}
    >
      {children}
    </span>
  );
}

export function statusToVariant(status: string): BadgeVariant {
  const upper = status.toUpperCase();
  if (upper === "WON") return "won";
  if (upper === "LOST") return "lost";
  if (upper === "PENDING") return "pending";
  return "void";
}
