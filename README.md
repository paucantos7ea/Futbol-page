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

## Configuración `DATA_MODE=live` y Control de Cuotas

Por defecto `.env.example` establece `DATA_MODE=mock`. Para activar la ingesta real en segundo plano sin cambiar código:

1. Copia `.env.example` a `.env`.
2. Cambia `DATA_MODE=live` y añade tus claves gratuitas (`API_FOOTBALL_KEY` o `GOAL_API_KEY`, y `THE_ODDS_API_KEY`).
3. El módulo `backend/services/cache_guard.py` protege tus cuotas gratuitas mediante TTL en `api_cache_log`:
   - Ligas y plantillas: `7 días`
   - Partidos y estadísticas: `12 horas`
   - Cuotas de mercado: `6 horas`
   - Topes duros: **95 req/día** (`api_football`), **950 req/día** (`goal_api`), **480 créditos/mes** (`the_odds_api`).

---

## Verificación y Tests

```bash
# Tests matemáticos (invariantes 1e-12), player props y API REST
.venv/bin/pytest backend/tests/test_math_engine.py backend/tests/test_player_props.py backend/tests/test_api.py -v

# Verificación estricta TypeScript y build de producción Frontend
cd frontend && PATH="../.tools/node/bin:$PATH" npx tsc --noEmit && PATH="../.tools/node/bin:$PATH" npm run build
```
