/** Formatting utilities for the quantitative football terminal. */

export function formatPct(value: number | null | undefined, decimals = 1, isRatio = true): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "—";
  }
  const pct = isRatio ? value * 100 : value;
  return `${pct.toFixed(decimals)}%`;
}

export function formatSignedPct(value: number | null | undefined, decimals = 2, isRatio = true): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "—";
  }
  const pct = isRatio ? value * 100 : value;
  const sign = pct > 0 ? "+" : "";
  return `${sign}${pct.toFixed(decimals)}%`;
}

export function formatOdd(value: number | null | undefined, decimals = 2): string {
  if (value === null || value === undefined || Number.isNaN(value) || !Number.isFinite(value)) {
    return "—";
  }
  return value.toFixed(decimals);
}

export function formatUnits(value: number | null | undefined, decimals = 2, signed = false): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "—";
  }
  const sign = signed && value > 0 ? "+" : "";
  return `${sign}${value.toFixed(decimals)} u`;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat("es-ES", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

export function formatShortDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat("es-ES", {
    day: "2-digit",
    month: "2-digit",
  }).format(date);
}

const MARKET_LABELS: Record<string, string> = {
  "1X2": "1X2",
  h2h: "1X2",
  OVER_UNDER_25: "Over/Under 2.5",
  OVER_UNDER_15: "Over/Under 1.5",
  OVER_UNDER_35: "Over/Under 3.5",
  totals: "Totales Goles",
  BTTS: "Ambos Marcan (BTTS)",
  DOUBLE_CHANCE: "Doble Oportunidad",
  player_shots: "Tiros Totales",
  shots: "Tiros Totales",
  player_shots_on_target: "Tiros a Puerta",
  shots_on_target: "Tiros a Puerta",
  player_goals: "Goles Jugador",
  goals: "Goles Jugador",
  player_assists: "Asistencias",
  assists: "Asistencias",
  player_yellow_cards: "Tarjetas Amarillas",
  yellow_cards: "Tarjetas Amarillas",
};

export function formatMarketLabel(market: string): string {
  return MARKET_LABELS[market] ?? market.replace(/_/g, " ");
}

export function formatSelectionLabel(selection: string, line?: number | null): string {
  const base =
    selection === "HOME"
      ? "Local (1)"
      : selection === "DRAW"
      ? "Empate (X)"
      : selection === "AWAY"
      ? "Visitante (2)"
      : selection === "YES"
      ? "Sí"
      : selection === "NO"
      ? "No"
      : selection;
  if (line !== null && line !== undefined) {
    return `${base} ${line}`;
  }
  return base;
}
