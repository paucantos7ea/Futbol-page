import { useEffect, useRef, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  CloudDownload,
  Database,
  Info,
  Play,
  RotateCcw,
  Save,
  ShieldCheck,
} from "lucide-react";
import {
  fetchBotSettings,
  fetchBotStatus,
  resetMockData,
  runBotNow,
  updateBotSettings,
} from "../api/client";
import { KpiCard } from "../components/common/KpiCard";
import type { ApiQuotaOut, BotSettingsUpdate, BotStatusOut, MockDatasetOut } from "../types";
import {
  formatCalendarDate,
  formatDateTime,
  formatSeason,
  formatStatsProvider,
} from "../utils/format";

const PROVIDER_LABELS: Record<string, { title: string; windowLabel: string }> = {
  espn: { title: "ESPN (pública, sin clave)", windowLabel: "Tope de cortesía (2000 req/día)" },
  api_football: { title: "API-Football v3", windowLabel: "Límite diario (95 req/día)" },
  goal_api: { title: "GOAL API", windowLabel: "Límite diario (950 req/día)" },
  the_odds_api: {
    title: "The Odds API v4",
    windowLabel: "Límite mensual (480 créditos/mes, repartidos por días)",
  },
};

const MESSAGE_TONE_CLASSES: Record<"error" | "warning" | "note", string> = {
  error: "border-rose-500/40 bg-rose-500/10 text-rose-300",
  warning: "border-amber-500/40 bg-amber-500/10 text-amber-200",
  note: "border-slate-700 bg-slate-950/70 text-slate-300",
};

function MessageList({ items, tone }: { items: string[]; tone: "error" | "warning" | "note" }) {
  if (items.length === 0) return null;
  return (
    <ul className="space-y-1.5">
      {items.map((text, idx) => (
        <li
          key={`${idx}-${text}`}
          className={`flex items-start gap-2 rounded-lg border px-3 py-2 text-xs ${MESSAGE_TONE_CLASSES[tone]}`}
        >
          {tone === "note" ? (
            <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-cyan-400" />
          ) : (
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          )}
          <span>{text}</span>
        </li>
      ))}
    </ul>
  );
}

function SyncStat({ label, value }: { label: string; value: string | number }) {
  return (
    <div className="rounded-lg border border-slate-800 bg-slate-950/70 px-3 py-2">
      <div className="text-[11px] uppercase tracking-wider text-slate-400">{label}</div>
      <div className="font-mono text-sm font-bold text-slate-100 tabular-nums">{value}</div>
    </div>
  );
}

function LiveSyncPanel({ status }: { status: BotStatusOut }) {
  const sync = status.live_sync;
  const providerName = formatStatsProvider(status.stats_provider);
  return (
    <div className="rounded-xl border border-amber-500/30 bg-slate-900/90 p-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="flex items-center gap-2 text-base font-bold text-slate-100">
            <CloudDownload className="h-4 w-4 text-amber-300" />
            Ingesta live · temporada {formatSeason(status.season)}
          </h2>
          <p className="text-xs text-slate-400">
            Partidos y estadísticas: {providerName}. Cuotas: The Odds API
            {status.odds_api_key_configured ? "" : " (falta THE_ODDS_API_KEY en .env)"}
            {status.player_props_enabled ? " · player props de casas de EE. UU" : ""}.
          </p>
        </div>
        <span className="text-xs text-slate-400 tabular-nums">
          {sync ? `Última ingesta: ${formatDateTime(sync.finished_at)}` : "Aún no se ha ejecutado"}
        </span>
      </div>

      {sync ? (
        <>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <SyncStat label="Partidos nuevos" value={sync.stats.matches_created} />
            <SyncStat label="Partidos actualizados" value={sync.stats.matches_updated} />
            <SyncStat label="Fichas con stats" value={sync.stats.match_details_fetched} />
            <SyncStat label="Pendientes de stats" value={sync.stats.pending_match_details} />
            <SyncStat label="Plantillas sincronizadas" value={sync.stats.rosters_synced} />
            <SyncStat label="Cuotas guardadas" value={sync.odds.snapshots_inserted} />
            <SyncStat label="Cuotas de props" value={sync.odds.prop_snapshots_inserted} />
            <SyncStat label="Créditos gastados" value={sync.odds.credits_spent} />
            <SyncStat
              label="Créditos restantes"
              value={sync.odds.remaining_reported ?? "—"}
            />
          </div>
          <MessageList items={[...sync.stats.errors, ...sync.odds.errors]} tone="error" />
          <MessageList items={[...sync.stats.notes, ...sync.odds.notes]} tone="note" />
        </>
      ) : (
        <MessageList
          items={[
            "La primera ingesta arranca unos segundos después de iniciar el backend. También puedes pulsar «Ejecutar Bot y Recalcular Ahora».",
          ]}
          tone="note"
        />
      )}
    </div>
  );
}

function DemoPanel({ dataset, liveHint }: { dataset: MockDatasetOut | null; liveHint: string }) {
  return (
    <div className="rounded-xl border border-cyan-500/30 bg-slate-900/90 p-5 space-y-3">
      <div>
        <h2 className="flex items-center gap-2 text-base font-bold text-slate-100">
          <Database className="h-4 w-4 text-cyan-300" />
          Modo demo · datos simulados
        </h2>
        <p className="mt-1 text-xs text-slate-400">
          Clubes, plantillas, dorsales, edades y lesiones reales de ESPN
          {dataset
            ? ` (temporada ${formatSeason(dataset.season)}, plantillas a ${formatCalendarDate(dataset.squads_as_of)})`
            : ""}
          . Los resultados, las estadísticas de cada partido y las cuotas son simulados (seed=42):
          un jugador sin minutos reales, como un lesionado de larga duración, no tiene partidos.
        </p>
      </div>
      {dataset && (
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
          <SyncStat label="Versión de la demo" value={dataset.version} />
          <SyncStat label="Temporada" value={formatSeason(dataset.season)} />
          <SyncStat label="Generada" value={formatDateTime(dataset.seeded_at)} />
        </div>
      )}
      {dataset?.backup_path && (
        <MessageList
          items={[
            `Esta base tenía datos que no eran de la demo (por ejemplo, de un modo live antiguo). Antes de regenerarla se guardó una copia en ${dataset.backup_path}.`,
          ]}
          tone="warning"
        />
      )}
      <MessageList
        items={[
          "La demo se regenera sola cuando empieza su primer partido programado o cambia la versión; las paper bets manuales de la demo se pierden al regenerarla (tus parámetros se mantienen).",
          liveHint,
        ]}
        tone="note"
      />
    </div>
  );
}

function QuotaBar({ quota }: { quota: ApiQuotaOut }) {
  const ratio = quota.limit > 0 ? Math.min(1, quota.used / quota.limit) : 0;
  const pct = ratio * 100;
  const isDanger = quota.blocked || pct >= 90;
  const isWarn = !isDanger && pct >= 70;
  const meta = PROVIDER_LABELS[quota.provider] ?? {
    title: quota.provider,
    windowLabel: quota.period,
  };

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-950/80 p-4 space-y-2">
      <div className="flex items-center justify-between gap-2">
        <div>
          <div className="text-sm font-semibold text-slate-100">{meta.title}</div>
          <div className="text-xs text-slate-400">{meta.windowLabel}</div>
        </div>
        <div className="text-right font-mono tabular-nums">
          <div
            className={`text-sm font-bold ${
              isDanger
                ? "text-rose-400"
                : isWarn
                ? "text-amber-400"
                : "text-emerald-400"
            }`}
          >
            {quota.used} / {quota.limit} {quota.period}
          </div>
          <div className="text-[11px] text-slate-400">
            Restantes: {quota.remaining}
          </div>
        </div>
      </div>

      <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-900 border border-slate-800">
        <div
          style={{ width: `${pct}%` }}
          className={`h-full transition-all ${
            isDanger ? "bg-rose-500" : isWarn ? "bg-amber-400" : "bg-emerald-500"
          }`}
        />
      </div>

      {(isDanger || isWarn) && (
        <div
          className={`flex items-center gap-1.5 text-xs ${
            isDanger ? "text-rose-400" : "text-amber-400"
          }`}
        >
          <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
          {quota.blocked
            ? "Cuota alcanzada: llamadas externas bloqueadas, sirviendo SQLite local."
            : "Cerca del límite gratuito: el caché guardará las respuestas para proteger $0 coste."}
        </div>
      )}
    </div>
  );
}

export function BotControlPage() {
  const queryClient = useQueryClient();
  const [feedback, setFeedback] = useState<{ type: "ok" | "err"; text: string } | null>(
    null
  );

  const { data: status, isLoading: loadingStatus, isError: statusFailed } = useQuery({
    queryKey: ["bot-status"],
    queryFn: fetchBotStatus,
    refetchInterval: 15_000,
  });

  const { data: settings } = useQuery({
    queryKey: ["bot-settings"],
    queryFn: fetchBotSettings,
  });

  const [form, setForm] = useState<BotSettingsUpdate>({
    dixon_coles_rho: -0.1,
    bayesian_prior_n0: 10,
    kelly_fraction: 0.25,
    max_stake_pct: 0.05,
    min_ev_threshold: 0.03,
    max_ev_cap: 0.25,
    model_weight: 0.35,
    require_market_edge: true,
    virtual_bankroll_initial: 100,
    auto_paper_bet_enabled: false,
  });

  useEffect(() => {
    if (settings) {
      setForm({
        dixon_coles_rho: settings.dixon_coles_rho,
        bayesian_prior_n0: settings.bayesian_prior_n0,
        kelly_fraction: settings.kelly_fraction,
        max_stake_pct: settings.max_stake_pct,
        min_ev_threshold: settings.min_ev_threshold,
        max_ev_cap: settings.max_ev_cap,
        model_weight: settings.model_weight,
        require_market_edge: settings.require_market_edge,
        virtual_bankroll_initial: settings.virtual_bankroll_initial,
        auto_paper_bet_enabled: settings.auto_paper_bet_enabled,
      });
    }
  }, [settings]);

  // One timer for the feedback banner: a new message restarts it instead of being hidden early
  // by the previous message's timer, and nothing fires after the page unmounts.
  const feedbackTimer = useRef<number | null>(null);
  useEffect(
    () => () => {
      if (feedbackTimer.current !== null) window.clearTimeout(feedbackTimer.current);
    },
    []
  );

  const showMessage = (type: "ok" | "err", text: string) => {
    setFeedback({ type, text });
    if (feedbackTimer.current !== null) window.clearTimeout(feedbackTimer.current);
    feedbackTimer.current = window.setTimeout(() => {
      feedbackTimer.current = null;
      setFeedback(null);
    }, 5000);
  };

  // Every cached page (players, match details, teams...) may change after a run or a reset.
  const invalidateAllQuant = () => {
    queryClient.invalidateQueries();
  };

  const runNowMutation = useMutation({
    mutationFn: runBotNow,
    onSuccess: (res) => {
      invalidateAllQuant();
      showMessage(
        "ok",
        `Bot ejecutado y recalculado: ${res.active_value_bets} Value Bets activos.`
      );
    },
    onError: (err: Error) => showMessage("err", err.message),
  });

  const resetMockMutation = useMutation({
    mutationFn: resetMockData,
    onSuccess: (res) => {
      invalidateAllQuant();
      showMessage(
        "ok",
        `Demo regenerada (seed=42) con parámetros por defecto: plantillas reales y partidos simulados. ${res.active_value_bets} value bets activos.`
      );
    },
    onError: (err: Error) => showMessage("err", err.message),
  });

  const saveSettingsMutation = useMutation({
    mutationFn: (payload: BotSettingsUpdate) => updateBotSettings(payload),
    onSuccess: () => {
      invalidateAllQuant();
      showMessage(
        "ok",
        "Parámetros cuantitativos guardados y modelos recalculados correctamente."
      );
    },
    onError: (err: Error) => showMessage("err", err.message),
  });

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    saveSettingsMutation.mutate(form);
  };

  const isLive = status?.data_mode === "live";
  const liveHint =
    "Para usar datos reales: pon DATA_MODE=live en .env y reinicia el backend. " +
    "Los datos live se guardan en otra base de datos (football_quant_live.db), así que no se mezclan con los de la demo.";

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-100 flex items-center gap-2.5">
            <Bot className="h-6 w-6 text-cyan-400" />
            Control del Bot Cuantitativo & APIs ($0 Coste)
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            Control del motor Dixon-Coles, cuotas gratuitas protegidas por caché SQLite y calibración de Kelly.
          </p>
        </div>

        <span
          className={`rounded-full px-3.5 py-1.5 text-xs font-mono font-bold border ${
            !status
              ? "border-slate-700 bg-slate-900 text-slate-400"
              : isLive
              ? "border-amber-500/40 bg-amber-500/15 text-amber-300"
              : "border-cyan-500/40 bg-cyan-500/15 text-cyan-300"
          }`}
        >
          {!status
            ? statusFailed
              ? "SIN CONEXIÓN"
              : "CONECTANDO…"
            : `MODO: ${isLive ? "LIVE · DATOS REALES" : "DEMO · DATOS SIMULADOS"}`}
        </span>
      </div>

      {feedback && (
        <div
          className={`flex items-center gap-2 rounded-xl border px-4 py-3 text-sm ${
            feedback.type === "ok"
              ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
              : "border-rose-500/40 bg-rose-500/10 text-rose-300"
          }`}
        >
          {feedback.type === "ok" ? (
            <CheckCircle2 className="h-4 w-4 shrink-0" />
          ) : (
            <AlertTriangle className="h-4 w-4 shrink-0" />
          )}
          {feedback.text}
        </div>
      )}

      {/* Telemetry & Action Buttons */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <KpiCard
          label="Scheduler Automático"
          value={status?.scheduler_running ? "ACTIVO" : "EN ESPERA"}
          sublabel={
            status ? `Intervalo cada ${status.scan_interval_minutes} min` : undefined
          }
          tone={status?.scheduler_running ? "emerald" : "cyan"}
        />
        <KpiCard
          label="Última Ejecución"
          value={formatDateTime(status?.last_run_at)}
          sublabel={`Próxima: ${formatDateTime(status?.next_run_at)}`}
        />
        <KpiCard
          label="Base de Datos Local"
          value={status ? `${status.leagues_count} Ligas · ${status.teams_count} Eq.` : "—"}
          sublabel={
            status
              ? `${status.players_count} jugadores · ${status.matches_finished} fin / ${status.matches_scheduled} prog`
              : undefined
          }
          icon={<Database className="h-4 w-4 text-cyan-400" />}
        />
        <KpiCard
          label="Señales EV+ Activas"
          value={status?.active_value_bets ?? 0}
          sublabel="Coste operativo garantizado: $0.00"
          tone="emerald"
          icon={<ShieldCheck className="h-4 w-4 text-emerald-400" />}
        />
      </div>

      <div className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-800 bg-slate-900/90 p-4">
        <button
          type="button"
          disabled={runNowMutation.isPending || loadingStatus}
          onClick={() => runNowMutation.mutate()}
          className="inline-flex items-center gap-2 rounded-lg border border-emerald-500/40 bg-emerald-500/20 px-4 py-2.5 text-sm font-semibold text-emerald-300 hover:bg-emerald-500/30 disabled:opacity-50 transition-colors"
        >
          <Play className="h-4 w-4 fill-current" />
          {runNowMutation.isPending
            ? "Ejecutando motor..."
            : "Ejecutar Bot y Recalcular Ahora"}
        </button>

        <button
          type="button"
          disabled={resetMockMutation.isPending || !status || isLive}
          title={
            !status
              ? "Esperando conexión con el backend"
              : isLive
              ? "Solo disponible con DATA_MODE=mock"
              : "Borra la demo (paper bets incluidas) y la vuelve a generar con los parámetros por defecto"
          }
          onClick={() => resetMockMutation.mutate()}
          className="inline-flex items-center gap-2 rounded-lg border border-amber-500/40 bg-amber-500/15 px-4 py-2.5 text-sm font-semibold text-amber-300 hover:bg-amber-500/25 disabled:opacity-50 transition-colors"
        >
          <RotateCcw className="h-4 w-4" />
          {resetMockMutation.isPending ? "Regenerando demo..." : "Regenerar demo"}
        </button>
      </div>

      {status && isLive ? (
        <LiveSyncPanel status={status} />
      ) : status ? (
        <DemoPanel dataset={status.mock_dataset ?? null} liveHint={liveHint} />
      ) : statusFailed ? (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-4 text-xs text-rose-300">
          No se pudo conectar con el backend. Comprueba que FastAPI está escuchando en el puerto 8000.
        </div>
      ) : null}

      {/* Quotas + Settings Form */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
        {/* Free Tier Quotas */}
        <div className="xl:col-span-5 rounded-xl border border-slate-800 bg-slate-900/90 p-5 space-y-4">
          <div>
            <h2 className="text-base font-bold text-slate-100">
              Cuotas API Gratuitas ($0 Coste)
            </h2>
            <p className="text-xs text-slate-400 mt-0.5">
              Todas las peticiones pasan por <code className="text-cyan-400">cache_guard.py</code> (SQLite TTL). Si se alcanza el tope, las llamadas externas se bloquean automáticamente.
            </p>
          </div>
          <div className="space-y-3">
            {(status?.quotas ?? []).map((q) => (
              <QuotaBar key={q.provider} quota={q} />
            ))}
          </div>
        </div>

        {/* Quantitative Settings Form */}
        <form
          onSubmit={handleSubmit}
          className="xl:col-span-7 rounded-xl border border-slate-800 bg-slate-900/90 p-5 space-y-5"
        >
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-base font-bold text-slate-100">
                Parámetros del Motor Cuantitativo
              </h2>
              <p className="text-xs text-slate-400">
                Guardar recalcula predicciones y Value Bets al instante sobre SQLite.
              </p>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div>
              <label className="block text-xs font-semibold text-slate-200">
                Dixon-Coles ρ (Correlación bajos marcadores)
              </label>
              <input
                type="number"
                step="0.01"
                min={-0.5}
                max={0.5}
                value={form.dixon_coles_rho ?? -0.1}
                onChange={(e) =>
                  setForm((f) => ({ ...f, dixon_coles_rho: Number(e.target.value) }))
                }
                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-sm text-cyan-300 tabular-nums focus:border-cyan-500 focus:outline-none"
              />
              <p className="mt-1 text-[11px] text-slate-400">
                Ajusta la dependencia en 0-0, 1-0, 0-1 y 1-1. Valores típicos en fútbol: -0.13 a -0.05.
              </p>
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-200">
                Prior Bayesiano N₀ (Shrinkage)
              </label>
              <input
                type="number"
                step="0.5"
                min={0}
                max={50}
                value={form.bayesian_prior_n0 ?? 10}
                onChange={(e) =>
                  setForm((f) => ({ ...f, bayesian_prior_n0: Number(e.target.value) }))
                }
                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-sm text-cyan-300 tabular-nums focus:border-cyan-500 focus:outline-none"
              />
              <p className="mt-1 text-[11px] text-slate-400">
                Peso de la media de liga para suavizar muestras pequeñas al inicio de temporada.
              </p>
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-200">
                Fracción de Kelly (0.01 – 1.0)
              </label>
              <input
                type="number"
                step="0.05"
                min={0.01}
                max={1}
                value={form.kelly_fraction ?? 0.25}
                onChange={(e) =>
                  setForm((f) => ({ ...f, kelly_fraction: Number(e.target.value) }))
                }
                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-sm text-emerald-300 tabular-nums focus:border-cyan-500 focus:outline-none"
              />
              <p className="mt-1 text-[11px] text-slate-400">
                Multiplicador conservador sobre Kelly completo (0.25 = Quarter Kelly) para reducir volatilidad.
              </p>
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-200">
                Stake Máximo (% Bankroll, ratio 0–1)
              </label>
              <input
                type="number"
                step="0.005"
                min={0.005}
                max={1}
                value={form.max_stake_pct ?? 0.05}
                onChange={(e) =>
                  setForm((f) => ({ ...f, max_stake_pct: Number(e.target.value) }))
                }
                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-sm text-emerald-300 tabular-nums focus:border-cyan-500 focus:outline-none"
              />
              <p className="mt-1 text-[11px] text-slate-400">
                Techo de riesgo por apuesta individual (ej. 0.05 = máximo 5% del bankroll virtual).
              </p>
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-200">
                Umbral Mínimo EV (ratio, ej. 0.03 = 3%)
              </label>
              <input
                type="number"
                step="0.01"
                min={-1}
                max={5}
                value={form.min_ev_threshold ?? 0.03}
                onChange={(e) =>
                  setForm((f) => ({ ...f, min_ev_threshold: Number(e.target.value) }))
                }
                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-sm text-amber-300 tabular-nums focus:border-cyan-500 focus:outline-none"
              />
              <p className="mt-1 text-[11px] text-slate-400">
                Valor esperado mínimo exigido para publicar una oportunidad en el Radar EV+.
              </p>
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-200">
                Tope Máximo EV (ratio, ej. 0.25 = 25%)
              </label>
              <input
                type="number"
                step="0.01"
                min={0.01}
                max={5}
                value={form.max_ev_cap ?? 0.25}
                onChange={(e) =>
                  setForm((f) => ({ ...f, max_ev_cap: Number(e.target.value) }))
                }
                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-sm text-amber-300 tabular-nums focus:border-cyan-500 focus:outline-none"
              />
              <p className="mt-1 text-[11px] text-slate-400">
                Descarta EV demasiado altos: casi siempre son error del modelo o una cuota desactualizada.
              </p>
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-200">
                Peso del Modelo vs Mercado (0 – 1)
              </label>
              <input
                type="number"
                step="0.05"
                min={0}
                max={1}
                value={form.model_weight ?? 0.35}
                onChange={(e) =>
                  setForm((f) => ({ ...f, model_weight: Number(e.target.value) }))
                }
                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-sm text-cyan-300 tabular-nums focus:border-cyan-500 focus:outline-none"
              />
              <p className="mt-1 text-[11px] text-slate-400">
                Prob. Bot = peso × modelo + (1 − peso) × No-Vig de Pinnacle. 1 = solo modelo, 0 = solo mercado.
              </p>
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-200">
                Bankroll Virtual Inicial (unidades)
              </label>
              <input
                type="number"
                step="10"
                min={1}
                value={form.virtual_bankroll_initial ?? 100}
                onChange={(e) =>
                  setForm((f) => ({
                    ...f,
                    virtual_bankroll_initial: Number(e.target.value),
                  }))
                }
                className="mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-sm text-slate-100 tabular-nums focus:border-cyan-500 focus:outline-none"
              />
              <p className="mt-1 text-[11px] text-slate-400">
                Capital base utilizado para el cálculo de la curva de equity y tamaño de stake Kelly.
              </p>
            </div>
          </div>

          <div className="flex items-center justify-between rounded-lg border border-slate-800 bg-slate-950/70 px-4 py-3">
            <div>
              <div className="text-sm font-semibold text-slate-200">
                Exigir confirmación del mercado
              </div>
              <div className="text-xs text-slate-400">
                Solo publica picks cuya cuota supera la cuota justa No-Vig de referencia (Pinnacle).
              </div>
            </div>
            <input
              type="checkbox"
              checked={Boolean(form.require_market_edge)}
              onChange={(e) =>
                setForm((f) => ({ ...f, require_market_edge: e.target.checked }))
              }
              className="h-5 w-5 accent-emerald-400 cursor-pointer"
            />
          </div>

          <div className="flex items-center justify-between rounded-lg border border-slate-800 bg-slate-950/70 px-4 py-3">
            <div>
              <div className="text-sm font-semibold text-slate-200">
                Auto Paper Betting en cada escaneo
              </div>
              <div className="text-xs text-slate-400">
                Registra automáticamente los picks que superen el umbral EV en Paper Betting.
              </div>
            </div>
            <input
              type="checkbox"
              checked={Boolean(form.auto_paper_bet_enabled)}
              onChange={(e) =>
                setForm((f) => ({ ...f, auto_paper_bet_enabled: e.target.checked }))
              }
              className="h-5 w-5 accent-emerald-400 cursor-pointer"
            />
          </div>

          <div className="flex justify-end">
            <button
              type="submit"
              disabled={saveSettingsMutation.isPending}
              className="inline-flex items-center gap-2 rounded-lg border border-cyan-500/40 bg-cyan-500/20 px-5 py-2.5 text-sm font-semibold text-cyan-300 hover:bg-cyan-500/30 disabled:opacity-50 transition-colors"
            >
              <Save className="h-4 w-4" />
              {saveSettingsMutation.isPending
                ? "Guardando y recalculando..."
                : "Guardar Parámetros y Recalcular"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
