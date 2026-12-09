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

/**
 * Parse an API timestamp. The backend always sends UTC with an offset; a timestamp without
 * one is still read as UTC (never as local time, which would shift kick-offs by 1-2 hours).
 */
export function parseApiDate(iso: string | null | undefined): Date | null {
  if (!iso) return null;
  const hasZone = /([zZ]|[+-]\d{2}:?\d{2})$/.test(iso);
  const date = new Date(hasZone ? iso : `${iso.replace(" ", "T")}Z`);
  return Number.isNaN(date.getTime()) ? null : date;
}

export function formatDateTime(iso: string | null | undefined): string {
  const date = parseApiDate(iso);
  if (!date) return "—";
  return new Intl.DateTimeFormat("es-ES", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

/** Kick-off with weekday, in the browser's time zone: "sáb 13 dic, 21:00". */
export function formatKickoff(iso: string | null | undefined): string {
  const date = parseApiDate(iso);
  if (!date) return "—";
  return new Intl.DateTimeFormat("es-ES", {
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

export function formatShortDate(iso: string | null | undefined): string {
  const date = parseApiDate(iso);
  if (!date) return "—";
  return new Intl.DateTimeFormat("es-ES", {
    day: "2-digit",
    month: "2-digit",
  }).format(date);
}

/** "2026-12-08" → "8 dic 2026": a calendar date, shown without any time-zone shift. */
export function formatCalendarDate(value: string | null | undefined): string {
  if (!value) return "—";
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(value);
  if (!match) return value;
  const date = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  return new Intl.DateTimeFormat("es-ES", {
    day: "numeric",
    month: "short",
    year: "numeric",
  }).format(date);
}

/** "2026/2027" → "2026/27". */
export function formatSeason(season: string | null | undefined): string {
  if (!season) return "—";
  const match = /^(\d{4})\/(\d{2})(\d{2})$/.exec(season.trim());
  return match ? `${match[1]}/${match[3]}` : season;
}

const POSITION_LABELS: Record<string, string> = {
  GK: "POR",
  DEF: "DEF",
  MID: "MED",
  FWD: "DEL",
};

export function formatPosition(position: string): string {
  return POSITION_LABELS[position] ?? position;
}

const AVAILABILITY_LABELS: Record<string, string> = {
  available: "Disponible",
  injured: "Lesionado",
  doubtful: "Duda",
  suspended: "Sancionado",
};

export function formatAvailability(availability: string | null | undefined): string {
  if (!availability) return "—";
  return AVAILABILITY_LABELS[availability] ?? availability;
}

const STATUS_LABELS: Record<string, string> = {
  SCHEDULED: "Programado",
  LIVE: "En juego",
  FINISHED: "Finalizado",
  CANCELLED: "Aplazado",
  PENDING: "Pendiente",
  WON: "Ganada",
  LOST: "Perdida",
  VOID: "Nula",
};

export function formatStatus(status: string): string {
  return STATUS_LABELS[status] ?? status;
}

const MARKET_LABELS: Record<string, string> = {
  "1X2": "1X2",
  h2h: "1X2",
  "OU_1.5": "Goles Más/Menos 1.5",
  "OU_2.5": "Goles Más/Menos 2.5",
  "OU_3.5": "Goles Más/Menos 3.5",
  totals: "Goles Más/Menos",
  BTTS: "Ambos Marcan (BTTS)",
  DOUBLE_CHANCE: "Doble Oportunidad",
  PLAYER_SHOTS: "Tiros del jugador",
  PLAYER_SOT: "Tiros a puerta del jugador",
  PLAYER_CARDS: "Tarjeta al jugador",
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
  fouls_committed: "Faltas cometidas",
  passes_completed: "Pases completados",
  tackles: "Entradas",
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
      : selection === "OVER"
      ? "Más de"
      : selection === "UNDER"
      ? "Menos de"
      : selection;
  if (line !== null && line !== undefined) {
    return `${base} ${line}`;
  }
  return base;
}

const STATS_PROVIDER_NAMES: Record<string, string> = {
  espn: "ESPN",
  api_football: "API-Football",
  goal_api: "GOAL API",
};

/** Display name of the live stats provider (FOOTBALL_STATS_PROVIDER). */
export function formatStatsProvider(provider: string | null | undefined): string {
  if (!provider) return "—";
  return STATS_PROVIDER_NAMES[provider] ?? provider;
}
