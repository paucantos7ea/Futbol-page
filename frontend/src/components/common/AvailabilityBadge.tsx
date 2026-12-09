import { formatAvailability } from "../../utils/format";

const AVAILABILITY_CLASSES: Record<string, string> = {
  injured: "bg-rose-500/15 text-rose-300 border-rose-500/30",
  suspended: "bg-rose-500/15 text-rose-300 border-rose-500/30",
  doubtful: "bg-amber-500/15 text-amber-300 border-amber-500/30",
};

interface AvailabilityBadgeProps {
  availability: string | null | undefined;
  /** Player no longer in his club's squad (left, released or loaned out). */
  inSquad?: boolean;
  /** Also show a badge for available players. */
  showAvailable?: boolean;
  title?: string | null;
  className?: string;
}

/** Injury / suspension / doubt badge. Renders nothing for an available player by default. */
export function AvailabilityBadge({
  availability,
  inSquad = true,
  showAvailable = false,
  title,
  className = "",
}: AvailabilityBadgeProps) {
  const base =
    "inline-flex items-center rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide";
  if (!inSquad) {
    return (
      <span
        className={`${base} border-slate-600/50 bg-slate-700/40 text-slate-300 ${className}`}
        title={title ?? undefined}
      >
        Fuera de la plantilla
      </span>
    );
  }
  const key = availability ?? "available";
  const classes = AVAILABILITY_CLASSES[key];
  if (!classes) {
    if (!showAvailable) return null;
    return (
      <span
        className={`${base} border-emerald-500/30 bg-emerald-500/10 text-emerald-300 ${className}`}
        title={title ?? undefined}
      >
        {formatAvailability(key)}
      </span>
    );
  }
  return (
    <span className={`${base} ${classes} ${className}`} title={title ?? undefined}>
      {formatAvailability(key)}
    </span>
  );
}
