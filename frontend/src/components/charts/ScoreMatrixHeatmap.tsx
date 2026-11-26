import { useMemo, useState } from "react";
import { formatOdd, formatPct } from "../../utils/format";

interface ScoreMatrixHeatmapProps {
  matrix: number[][] | null | undefined;
  homeName: string;
  awayName: string;
}

interface HoveredCell {
  homeGoals: number;
  awayGoals: number;
  prob: number;
}

function cellBackground(prob: number, maxProb: number, isMode: boolean): string {
  if (isMode) {
    return "bg-emerald-500/45 border-emerald-400 text-emerald-100 shadow-inner";
  }
  const ratio = maxProb > 0 ? prob / maxProb : 0;
  if (ratio >= 0.72) {
    return "bg-emerald-500/30 border-emerald-500/40 text-emerald-200";
  }
  if (ratio >= 0.45) {
    return "bg-cyan-600/30 border-cyan-500/35 text-cyan-100";
  }
  if (ratio >= 0.22) {
    return "bg-cyan-950/60 border-cyan-800/40 text-slate-200";
  }
  return "bg-slate-900/80 border-slate-800 text-slate-400";
}

export function ScoreMatrixHeatmap({
  matrix,
  homeName,
  awayName,
}: ScoreMatrixHeatmapProps) {
  const [hovered, setHovered] = useState<HoveredCell | null>(null);

  const { grid, maxProb, modeCell } = useMemo(() => {
    const size = 6;
    const normalized: number[][] = Array.from({ length: size }, (_, h) =>
      Array.from({ length: size }, (_, a) => matrix?.[h]?.[a] ?? 0)
    );

    let bestProb = -1;
    let bestH = 0;
    let bestA = 0;
    for (let h = 0; h < size; h += 1) {
      for (let a = 0; a < size; a += 1) {
        if (normalized[h][a] > bestProb) {
          bestProb = normalized[h][a];
          bestH = h;
          bestA = a;
        }
      }
    }

    return {
      grid: normalized,
      maxProb: bestProb > 0 ? bestProb : 0.01,
      modeCell: { homeGoals: bestH, awayGoals: bestA, prob: bestProb },
    };
  }, [matrix]);

  if (!matrix || matrix.length === 0) {
    return (
      <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-5 text-sm text-slate-400">
        Matriz de marcadores exactos no disponible para este partido.
      </div>
    );
  }

  const activeCell = hovered ?? modeCell;

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/90 p-5">
      <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
        <div>
          <h3 className="text-sm font-semibold text-slate-100">
            Matriz de Marcadores Exactos (Dixon-Coles 0–5)
          </h3>
          <p className="text-xs text-slate-400">
            Filas: goles <span className="text-cyan-400">{homeName}</span> · Columnas: goles{" "}
            <span className="text-amber-400">{awayName}</span>
          </p>
        </div>

        {/* Active / Hovered Cell Inspector */}
        <div className="flex items-center gap-3 rounded-lg border border-slate-800 bg-slate-950/90 px-3 py-1.5 text-xs font-mono tabular-nums">
          <span className="text-slate-400">
            {hovered ? "Celda:" : "Moda (Más probable):"}
          </span>
          <span className="font-bold text-emerald-400">
            {activeCell.homeGoals} - {activeCell.awayGoals}
          </span>
          <span className="text-slate-200">{formatPct(activeCell.prob, 2)}</span>
          <span className="text-cyan-400">
            Cuota Justa {activeCell.prob > 0 ? formatOdd(1 / activeCell.prob) : "—"}
          </span>
        </div>
      </div>

      <div className="overflow-x-auto">
        <div className="min-w-[440px]">
          {/* Column headers (Away goals) */}
          <div className="grid grid-cols-7 gap-1.5 mb-1.5">
            <div className="flex items-center justify-center text-[11px] font-mono text-slate-500">
              L \ V
            </div>
            {[0, 1, 2, 3, 4, 5].map((a) => (
              <div
                key={`col-${a}`}
                className="text-center text-xs font-mono font-semibold text-amber-400 py-1"
              >
                {a}
              </div>
            ))}
          </div>

          {/* Grid rows */}
          <div className="space-y-1.5">
            {grid.map((row, h) => (
              <div key={`row-${h}`} className="grid grid-cols-7 gap-1.5">
                <div className="flex items-center justify-center text-xs font-mono font-semibold text-cyan-400">
                  {h}
                </div>
                {row.map((prob, a) => {
                  const isMode = h === modeCell.homeGoals && a === modeCell.awayGoals;
                  return (
                    <button
                      key={`cell-${h}-${a}`}
                      type="button"
                      onMouseEnter={() =>
                        setHovered({ homeGoals: h, awayGoals: a, prob })
                      }
                      onMouseLeave={() => setHovered(null)}
                      className={`group relative flex flex-col items-center justify-center rounded-lg border py-2 px-1 transition-all cursor-default tabular-nums ${cellBackground(
                        prob,
                        maxProb,
                        isMode
                      )}`}
                      title={`${h}-${a}: ${formatPct(prob, 2)} (Cuota justa ${
                        prob > 0 ? formatOdd(1 / prob) : "—"
                      })`}
                    >
                      <span className="text-xs font-mono font-bold">
                        {formatPct(prob, 1)}
                      </span>
                      <span className="text-[10px] font-mono text-slate-400/90 group-hover:text-slate-100">
                        @{prob > 0 ? formatOdd(1 / prob, 1) : "—"}
                      </span>
                      {isMode && (
                        <span className="absolute -top-1.5 right-1 rounded bg-emerald-500 px-1 text-[9px] font-bold text-slate-950">
                          MODA
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
