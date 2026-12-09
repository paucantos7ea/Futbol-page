# FootballQuant — Plataforma Local Cuantitativa de Fútbol & Bot de Valor ($\text{EV+}$)

Plataforma 100% local, de coste \$0 y dominio **exclusivo de fútbol (soccer)** para evaluación probabilística de mercados de partidos, *player props* discretos, detección matemática de valor esperado ($\text{EV+}$), *Paper Betting* y *Backtesting* calibrado.

---

## Arquitectura y Reglas Innegociables

- **100% Fútbol:** Modelos, base de datos, endpoints y terminal diseñados exclusivamente para fútbol.
- **100% Local y Coste \$0:** `SQLite` (modo `WAL` + `foreign_keys=ON`) + `FastAPI` + `React/Vite`. Sin infraestructura cloud ni servicios de pago.
- **Separación estricta Frontend ↔ APIs externas:** El frontend en React **nunca** realiza peticiones a APIs externas; únicamente consume el backend local (`/api/*`), que lee exclusivamente de SQLite.
- **Precisión `float64` sin redondeo intermedio:** Todo el núcleo matemático (`backend/core/`) opera en `float64` puro validando dominios y pasando invariantes con tolerancia `1e-12`.
- **Operativa inmediata (`DATA_MODE=mock`):** Con semilla determinista (`seed=42`), el sistema arranca con **LaLiga** y **Premier League** (20 equipos cada una, 15 jornadas finalizadas, 2 próximas jornadas, 560 jugadores, cuotas de 4 casas y ~60 *paper bets* liquidados).

---

## Núcleo Matemático (`backend/core/`)

1. **Eliminación de Vig (`remove_vig`):**
   - Método `power` (por defecto, corrige el *favorite-longshot bias* resolviendo $\sum (1/O_i)^k = 1$ por bisección a `1e-15`) y método `multiplicative`.
2. **Suavizado Bayesiano & Decaimiento Temporal:**
   - Promedios separados de ataque y defensa **Local vs Visitante** con ponderación exponencial $w_t = e^{-0.005 \cdot \Delta \text{días}}$ y contracción bayesiana hacia la media de la liga ($n_0$ configurable).
3. **Modelo Bivariado Poisson + Dixon-Coles (1997):**
   - PMF en espacio logarítmico (`lgamma`), corrección $\tau(h, a; \lambda_H, \lambda_A, \rho)$ en marcadores bajos (`0-0`, `0-1`, `1-0`, `1-1`), límite dinámico sin truncamiento para `1X2` y `Over/Under` (`0.5..4.5`), BTTS en forma cerrada exacta, Doble Oportunidad y matriz de marcadores `0-0` a `5-5`.
4. **Motor de Player Props Discretos (`player_props_engine.py`):**
   - Cero distribución Normal. Selección automática entre **Binomial Negativa** (cuando $\sigma^2 > 1.05 \cdot \mu$) y **Poisson**, más *Hit Rates* empíricos `L5/L10/L20` (Total / Local / Visitante) y racha consecutiva.
5. **Criterio de Valor & Backtesting (`evaluate_value`, `backtesting_metrics.py`):**
   - $\text{EV}$, Edge vs Bookie, Edge vs Mercado No-Vig, Kelly fraccional acotado por `max_stake`, Score de Confianza `0–100`, ROI/Yield, Max Drawdown, CLV medio, Brier Score (1X2 y binario) y Log-Loss.

---

## Calibración del Radar EV+

El modelo (Poisson + Dixon-Coles y props NB/Poisson) se estima con pocas jornadas, así que por sí solo
discrepa mucho del mercado. El Radar aplica tres filtros, ajustables desde **Control del Bot**:

- **Peso del modelo (`model_weight`, 0.35):** `Prob. Bot = w · modelo + (1 − w) · No-Vig de Pinnacle`
  (si Pinnacle no cotiza el mercado completo se usa el consenso No-Vig de todas las casas).
- **Confirmación de mercado (`require_market_edge`, activado):** solo se publican cuotas que superan la cuota
  justa No-Vig de referencia. Solo se muestra la **mejor cuota** por selección.
- **Banda de EV:** entre `min_ev_threshold` (3%) y `max_ev_cap` (25%). Un EV mayor casi siempre es error del
  modelo o una cuota desactualizada.

El Confidence Score (0–100) suma tamaño de muestra (35), concordancia EV / Edge vs Mercado (40, penaliza
discrepancias modelo-mercado de más de 4 puntos y llega a 0 con 20) y eficiencia del mercado (25).

---

## Arranque Rápido en Local

### Linux / macOS
```bash
./start_local.sh
```

### Windows
```bat
start_local.bat
```

Una vez iniciado:
- **Terminal Cuantitativa (Frontend):** http://localhost:5173
- **Documentación OpenAPI (Backend):** http://localhost:8000/docs

---

## Modo `DATA_MODE=live` (datos reales, coste $0)

Para pasar a datos reales sin cambiar código:

1. Copia `.env.example` a `.env` (si no lo tienes ya).
2. Pon `DATA_MODE=live`. Con eso ya funcionan partidos, resultados y estadísticas de la temporada
   actual (se detecta sola; `FOOTBALL_SEASON` la fija a mano).
3. Añade `THE_ODDS_API_KEY` (gratis en the-odds-api.com) para tener cuotas y Radar EV+.
4. Reinicia el backend. El primer ciclo del bot arranca a los ~5 segundos y el resultado aparece en
   **Control del Bot → Ingesta live** (partidos nuevos, fichas con stats, créditos gastados y errores).

**Fuentes de datos en live**

| Dato | Proveedor por defecto | Notas |
|---|---|---|
| Partidos, resultados, tiros, córners, tarjetas y stats de jugadores | **ESPN** (API pública, sin clave) | No oficial: si cambia su formato verás el error en Ingesta live. No da xG por equipo. Los minutos se calculan con titulares y cambios. |
| Alternativa de partidos y stats (con xG) | API-Football (`FOOTBALL_STATS_PROVIDER=api_football`) | El **plan gratis solo cubre temporadas 2022-2024**: para 2026/27 hace falta plan de pago. Usa `fixtures?ids=` (20 partidos por petición). |
| Cuotas 1X2 y Over/Under | The Odds API, región `eu` (incluye Pinnacle) | 2 créditos por liga y refresco (`ODDS_REFRESH_HOURS=12`). |
| Player props (tiros, tiros a puerta) | The Odds API, región `us` | Solo casas de EE. UU. y por partido, en las 36 h previas. Presupuesto propio: 200 créditos/mes. |

**Separación mock / live:** cada modo tiene su propia base de datos (`football_quant.db` y
`football_quant_live.db`), así que al pasar a live no queda ningún dato de prueba y al volver a mock
recuperas el seed intacto. "Resetear Datos Mock" está desactivado en live.

**Control de cuotas (`backend/services/cache_guard.py`)**
- TTL en `api_cache_log`: meses pasados de calendario 7 días, partidos y stats 12 h (ventana reciente
  de ESPN 2 h), cuotas 12 h, player props 48 h.
- Topes duros: **95 req/día** (`api_football`), **950 req/día** (`goal_api`), **480 créditos/mes**
  (`the_odds_api`, repartidos por días del mes para no agotarlos en una semana) y 2000 req/día de cortesía
  con ESPN. El coste real de cada llamada a The Odds API se lee de su cabecera `x-requests-last`.
- Si se alcanza un tope, la llamada se salta, se avisa en Ingesta live y se siguen sirviendo los datos de
  SQLite.

**Calidad del modelo en live:** las predicciones de partidos ya jugados se calculan solo con datos
anteriores a su inicio (sin look-ahead), a partir de la 6.ª jornada de cada equipo, para que el Brier
Score y el Log-Loss sean honestos. Las apuestas de props se liquidan cuando llegan las stats del jugador
(si no jugó, VOID) y el CLV usa la última cuota capturada antes del partido.

**Primera carga:** las stats de jugadores se descargan por partido (60 por ciclo, los más recientes primero).
Con la temporada avanzada la carga completa tarda unos 5 ciclos; puedes acelerar pulsando "Ejecutar Bot"
o subiendo `STATS_MAX_DETAIL_REQUESTS_PER_CYCLE`.

---

## Verificación y Tests

```bash
# Tests matemáticos (invariantes 1e-12), player props, API REST y modo live (sin red)
.venv/bin/pytest backend/tests -v

# Verificación estricta TypeScript y build de producción Frontend
cd frontend && PATH="../.tools/node/bin:$PATH" npx tsc --noEmit && PATH="../.tools/node/bin:$PATH" npm run build
```
