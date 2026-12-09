"""Pure IEEE-754 float64 quantitative football math engine."""

from __future__ import annotations

import math
from typing import Any, Sequence


def _check_finite(x: float | int, name: str) -> float:
    """Validate that a numeric input is not boolean and is finite in float64."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        raise ValueError(f"{name} must be a finite real number, got {type(x).__name__}")
    val = float(x)
    if not math.isfinite(val):
        raise ValueError(f"{name} must be finite, got {val!r}")
    return val


def _check_non_neg_int(k: int, name: str) -> int:
    """Validate that an input is a non-negative integer (excluding bool)."""
    if isinstance(k, bool) or not isinstance(k, int) or k < 0:
        raise ValueError(f"{name} must be a non-negative integer, got {k!r}")
    return k


def remove_vig(odds: Sequence[float], method: str = "power") -> dict[str, Any]:
    """Remove bookmaker overround from decimal odds using Power or Multiplicative method."""
    if len(odds) < 2:
        raise ValueError("odds must contain at least 2 outcomes")

    odds_f: list[float] = []
    for idx, odd in enumerate(odds):
        o = _check_finite(odd, f"odds[{idx}]")
        if o <= 1.0:
            raise ValueError(f"odds[{idx}] must be > 1.0, got {o}")
        odds_f.append(o)

    inv_odds = [1.0 / o for o in odds_f]
    overround = sum(inv_odds)
    margin = overround - 1.0

    if method == "power":
        if overround == 1.0:
            k = 1.0
        else:
            def _excess(exp: float) -> float:
                return sum(p ** exp for p in inv_odds) - 1.0

            if overround > 1.0:
                lo = 1.0
                hi = 2.0
                while _excess(hi) > 0.0:
                    hi *= 2.0
                    if hi > 1e6:
                        raise ValueError("Failed to bracket power vig exponent")
            else:
                hi = 1.0
                lo = 0.5
                while _excess(lo) < 0.0:
                    lo *= 0.5
                    if lo < 1e-9:
                        raise ValueError("Failed to bracket power vig exponent")

            for _ in range(100):
                mid = 0.5 * (lo + hi)
                f_mid = _excess(mid)
                if f_mid > 0.0:
                    lo = mid
                else:
                    hi = mid
                if abs(f_mid) <= 1e-15 or (hi - lo) <= 1e-15:
                    break
            k = 0.5 * (lo + hi)

        raw_probs = [p ** k for p in inv_odds]
        total = sum(raw_probs)
        if total <= 0.0:
            raise ValueError("Degenerate odds caused zero total probability")
        fair_probs = [p / total for p in raw_probs]
    elif method == "multiplicative":
        k = 1.0
        raw_probs = [p / overround for p in inv_odds]
        total = sum(raw_probs)
        fair_probs = [p / total for p in raw_probs]
    else:
        raise ValueError(f"Unknown vig removal method: {method!r}")

    fair_odds = [(1.0 / p) if p > 0.0 else float("inf") for p in fair_probs]
    return {
        "overround": overround,
        "margin": margin,
        "power_k": k,
        "fair_probs": fair_probs,
        "fair_odds": fair_odds,
    }


def weighted_team_average(
    values: Sequence[float],
    days_ago: Sequence[float],
    xi: float = 0.005,
) -> tuple[float, float]:
    """Compute exponential recency-weighted average and effective sample size."""
    if len(values) != len(days_ago):
        raise ValueError("values and days_ago must have the same length")
    xi_f = _check_finite(xi, "xi")
    if xi_f < 0.0:
        raise ValueError(f"xi must be >= 0.0, got {xi_f}")

    if len(values) == 0:
        return (0.0, 0.0)

    weighted_sum = 0.0
    weight_total = 0.0
    for idx, (val, dt) in enumerate(zip(values, days_ago)):
        v_f = _check_finite(val, f"values[{idx}]")
        dt_f = _check_finite(dt, f"days_ago[{idx}]")
        if dt_f < 0.0:
            raise ValueError(f"days_ago[{idx}] must be >= 0.0, got {dt_f}")
        w = math.exp(-xi_f * dt_f)
        weighted_sum += w * v_f
        weight_total += w

    if weight_total == 0.0:
        return (0.0, 0.0)

    return (weighted_sum / weight_total, weight_total)


def bayesian_shrinkage(
    team_mean: float,
    n: float,
    league_mean: float,
    n0: float = 5.0,
) -> float:
    """Apply conjugate Bayesian shrinkage toward the league prior mean."""
    tm = _check_finite(team_mean, "team_mean")
    n_f = _check_finite(n, "n")
    lm = _check_finite(league_mean, "league_mean")
    n0_f = _check_finite(n0, "n0")

    if tm < 0.0:
        raise ValueError(f"team_mean must be >= 0.0, got {tm}")
    if n_f < 0.0:
        raise ValueError(f"n must be >= 0.0, got {n_f}")
    if lm < 0.0:
        raise ValueError(f"league_mean must be >= 0.0, got {lm}")
    if n0_f < 0.0:
        raise ValueError(f"n0 must be >= 0.0, got {n0_f}")

    denom = n_f + n0_f
    if denom == 0.0:
        return lm
    return (n_f * tm + n0_f * lm) / denom


def expected_goals_lambdas(
    gf_home_hat: float,
    ga_home_hat: float,
    gf_away_hat: float,
    ga_away_hat: float,
    league_home_avg: float,
    league_away_avg: float,
) -> tuple[float, float]:
    """Compute attack/defense adjusted Poisson expected goals (lambda_home, lambda_away)."""
    gf_h = _check_finite(gf_home_hat, "gf_home_hat")
    ga_h = _check_finite(ga_home_hat, "ga_home_hat")
    gf_a = _check_finite(gf_away_hat, "gf_away_hat")
    ga_a = _check_finite(ga_away_hat, "ga_away_hat")
    lh_avg = _check_finite(league_home_avg, "league_home_avg")
    la_avg = _check_finite(league_away_avg, "league_away_avg")

    if lh_avg <= 0.0 or la_avg <= 0.0:
        raise ValueError("league_home_avg and league_away_avg must be > 0.0")
    if gf_h < 0.0 or ga_h < 0.0 or gf_a < 0.0 or ga_a < 0.0:
        raise ValueError("Goal rates must be >= 0.0")

    lambda_h = (gf_h / lh_avg) * (ga_a / lh_avg) * lh_avg
    lambda_a = (gf_a / la_avg) * (ga_h / la_avg) * la_avg
    return (lambda_h, lambda_a)


def poisson_pmf(k: int, lam: float) -> float:
    """Compute exact Poisson PMF P(X = k | lam) in log-space."""
    k_i = _check_non_neg_int(k, "k")
    lam_f = _check_finite(lam, "lam")
    if lam_f < 0.0:
        raise ValueError(f"lam must be >= 0.0, got {lam_f}")
    if lam_f == 0.0:
        return 1.0 if k_i == 0 else 0.0
    return math.exp(k_i * math.log(lam_f) - lam_f - math.lgamma(k_i + 1))


def dixon_coles_rho_bounds(lambda_home: float, lambda_away: float) -> tuple[float, float]:
    """Compute valid [rho_min, rho_max] ensuring non-negative Dixon-Coles tau factors."""
    lh = _check_finite(lambda_home, "lambda_home")
    la = _check_finite(lambda_away, "lambda_away")
    if lh < 0.0 or la < 0.0:
        raise ValueError("lambda_home and lambda_away must be >= 0.0")

    rho_min = max(
        -1.0 / lh if lh > 0.0 else -1.0,
        -1.0 / la if la > 0.0 else -1.0,
    )
    rho_max = min(
        1.0 / (lh * la) if (lh > 0.0 and la > 0.0) else 1.0,
        1.0,
    )
    return (rho_min, rho_max)


def dixon_coles_tau(
    h: int,
    a: int,
    lambda_home: float,
    lambda_away: float,
    rho: float,
) -> float:
    """Compute Dixon-Coles low-score dependency adjustment factor tau(h, a)."""
    h_i = _check_non_neg_int(h, "h")
    a_i = _check_non_neg_int(a, "a")
    lh = _check_finite(lambda_home, "lambda_home")
    la = _check_finite(lambda_away, "lambda_away")
    rho_f = _check_finite(rho, "rho")
    if lh < 0.0 or la < 0.0:
        raise ValueError("lambda_home and lambda_away must be >= 0.0")

    if h_i == 0 and a_i == 0:
        return 1.0 - lh * la * rho_f
    if h_i == 0 and a_i == 1:
        return 1.0 + lh * rho_f
    if h_i == 1 and a_i == 0:
        return 1.0 + la * rho_f
    if h_i == 1 and a_i == 1:
        return 1.0 - rho_f
    return 1.0


def football_poisson_model(
    lambda_home: float,
    lambda_away: float,
    rho: float = -0.10,
    clamp_rho: bool = False,
) -> dict[str, Any]:
    """Build full bivariate Dixon-Coles Poisson football match probability distribution."""
    lh = _check_finite(lambda_home, "lambda_home")
    la = _check_finite(lambda_away, "lambda_away")
    rho_f = _check_finite(rho, "rho")
    if lh < 0.0 or la < 0.0:
        raise ValueError("lambda_home and lambda_away must be >= 0.0")

    rho_min, rho_max = dixon_coles_rho_bounds(lh, la)
    if rho_f < rho_min or rho_f > rho_max:
        if not clamp_rho:
            raise ValueError(
                f"rho={rho_f} outside valid Dixon-Coles bounds [{rho_min}, {rho_max}] "
                f"for lambda_home={lh}, lambda_away={la}"
            )
        rho_used = 0.95 * rho_min if rho_f < rho_min else 0.95 * rho_max
    else:
        rho_used = rho_f

    max_lam = max(lh, la, 0.0)
    max_goals = max(20, int(max_lam + 10.0 * math.sqrt(max_lam)) + 10)

    px = [poisson_pmf(h, lh) for h in range(max_goals + 1)]
    py = [poisson_pmf(a, la) for a in range(max_goals + 1)]

    p_home_raw = 0.0
    p_draw_raw = 0.0
    p_away_raw = 0.0
    under_raw = {0: 0.0, 1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0}
    raw_matrix_6x6 = [[0.0] * 6 for _ in range(6)]

    for h in range(max_goals + 1):
        px_h = px[h]
        for a in range(max_goals + 1):
            prob = px_h * py[a]
            if h <= 1 and a <= 1:
                prob *= dixon_coles_tau(h, a, lh, la, rho_used)
            if h > a:
                p_home_raw += prob
            elif h == a:
                p_draw_raw += prob
            else:
                p_away_raw += prob

            total_goals = h + a
            if total_goals <= 4:
                for cap in range(total_goals, 5):
                    under_raw[cap] += prob

            if h < 6 and a < 6:
                raw_matrix_6x6[h][a] = prob

    total_mass = p_home_raw + p_draw_raw + p_away_raw
    if total_mass <= 0.0:
        raise ValueError("Total probability mass must be positive")

    prob_home = p_home_raw / total_mass
    prob_draw = p_draw_raw / total_mass
    prob_away = p_away_raw / total_mass

    score_matrix = [
        [raw_matrix_6x6[h][a] / total_mass for a in range(6)]
        for h in range(6)
    ]

    ou_probs: dict[str, float] = {}
    for label, cap in (("05", 0), ("15", 1), ("25", 2), ("35", 3), ("45", 4)):
        p_under = under_raw[cap] / total_mass
        p_over = 1.0 - p_under
        ou_probs[f"prob_under_{label}"] = p_under
        ou_probs[f"prob_over_{label}"] = p_over

    p_btts_yes = (
        (1.0 - math.exp(-lh)) * (1.0 - math.exp(-la))
        - rho_used * lh * la * math.exp(-(lh + la))
    )
    p_btts_no = 1.0 - p_btts_yes

    return {
        "lambda_home": lh,
        "lambda_away": la,
        "rho_used": rho_used,
        "max_goals": max_goals,
        "prob_home": prob_home,
        "prob_draw": prob_draw,
        "prob_away": prob_away,
        **ou_probs,
        "prob_btts_yes": p_btts_yes,
        "prob_btts_no": p_btts_no,
        "prob_1x": prob_home + prob_draw,
        "prob_x2": prob_draw + prob_away,
        "prob_12": prob_home + prob_away,
        "score_matrix": score_matrix,
    }


def blend_with_market(
    prob_model: float,
    prob_market: float,
    model_weight: float = 0.35,
) -> float:
    """Linear opinion pool shrinking the model probability toward the no-vig market probability.

    p_blend = w * p_model + (1 - w) * p_market. With w = 1 the market is ignored and with
    w = 0 the bot simply copies the market. Applied selection by selection to a complete
    market (both inputs summing to 1), the blended probabilities also sum to 1.
    """
    p_mod = _check_finite(prob_model, "prob_model")
    p_mkt = _check_finite(prob_market, "prob_market")
    w = _check_finite(model_weight, "model_weight")
    if not (0.0 < p_mod < 1.0):
        raise ValueError(f"prob_model must be strictly in (0, 1), got {p_mod}")
    if not (0.0 < p_mkt < 1.0):
        raise ValueError(f"prob_market must be strictly in (0, 1), got {p_mkt}")
    if not (0.0 <= w <= 1.0):
        raise ValueError(f"model_weight must be in [0, 1], got {w}")
    return w * p_mod + (1.0 - w) * p_mkt


def evaluate_value(
    prob_bot: float,
    bookie_odd: float,
    fair_prob_market: float | None = None,
    kelly_fraction: float = 0.25,
    max_stake: float = 0.05,
    sample_size: int = 15,
    market_margin: float = 0.05,
    model_prob: float | None = None,
) -> dict[str, float]:
    """Evaluate Expected Value (EV+), fractional Kelly stake, and confidence score.

    ``model_prob`` is the raw model probability before any market blending. When given
    together with ``fair_prob_market`` it measures how far the model is from the no-vig
    market for the confidence score: large disagreements lower confidence, because they
    usually come from model error rather than from a real edge.
    """
    p_bot = _check_finite(prob_bot, "prob_bot")
    odd = _check_finite(bookie_odd, "bookie_odd")
    k_frac = _check_finite(kelly_fraction, "kelly_fraction")
    m_stake = _check_finite(max_stake, "max_stake")
    n_sample = _check_non_neg_int(sample_size, "sample_size")
    m_margin = _check_finite(market_margin, "market_margin")

    if not (0.0 < p_bot < 1.0):
        raise ValueError(f"prob_bot must be strictly in (0, 1), got {p_bot}")
    if odd <= 1.0:
        raise ValueError(f"bookie_odd must be > 1.0, got {odd}")
    if not (0.0 < k_frac <= 1.0):
        raise ValueError(f"kelly_fraction must be in (0, 1], got {k_frac}")
    if not (0.0 < m_stake <= 1.0):
        raise ValueError(f"max_stake must be in (0, 1], got {m_stake}")

    fair_mkt: float | None = None
    if fair_prob_market is not None:
        fair_mkt = _check_finite(fair_prob_market, "fair_prob_market")
        if not (0.0 < fair_mkt < 1.0):
            raise ValueError(f"fair_prob_market must be strictly in (0, 1), got {fair_mkt}")

    p_model: float | None = None
    if model_prob is not None:
        p_model = _check_finite(model_prob, "model_prob")
        if not (0.0 < p_model < 1.0):
            raise ValueError(f"model_prob must be strictly in (0, 1), got {p_model}")

    ev = (p_bot * odd) - 1.0
    fair_odd_bot = 1.0 / p_bot
    edge_vs_bookie = p_bot - (1.0 / odd)
    edge_vs_market = (p_bot - fair_mkt) if fair_mkt is not None else edge_vs_bookie
    kelly_full = ev / (odd - 1.0)
    suggested_virtual_stake = min(max(0.0, kelly_full * k_frac), m_stake)

    # Confidence score (0-100) = sample size (35) + EV/market agreement (40) + market efficiency (25).
    sample_score = min(n_sample / 15.0, 1.0) * 35.0
    if ev > 0.0 and edge_vs_market > 0.0:
        # EV and Edge vs Market agree. Real edges against a no-vig market are small, so the
        # score is full up to 4 percentage points of model-vs-market disagreement and falls
        # linearly to zero at 20 points, where the "edge" is most likely model error.
        if p_model is not None and fair_mkt is not None:
            disagreement = abs(p_model - fair_mkt)
        else:
            disagreement = abs(edge_vs_market)
        plausibility = 1.0 - min(max(disagreement - 0.04, 0.0) / 0.16, 1.0)
        agreement_score = 40.0 * plausibility
    else:
        agreement_score = 0.0
    efficiency_score = max(0.0, 25.0 * (1.0 - max(m_margin, 0.0) / 0.12))
    confidence_score = min(max(sample_score + agreement_score + efficiency_score, 0.0), 100.0)

    return {
        "prob_bot": p_bot,
        "bookie_odd": odd,
        "fair_odd_bot": fair_odd_bot,
        "ev": ev,
        "edge_vs_bookie": edge_vs_bookie,
        "edge_vs_market": edge_vs_market,
        "kelly_full": kelly_full,
        "suggested_virtual_stake": suggested_virtual_stake,
        "confidence_score": confidence_score,
    }


def elo_expected_score(
    rating: float,
    opponent_rating: float,
    home_advantage: float = 0.0,
) -> float:
    """Expected score (win = 1, draw = 0.5, loss = 0) of ``rating`` against ``opponent_rating``.

    ``home_advantage`` Elo points are added to ``rating`` (0 on neutral ground).
    """
    r = _check_finite(rating, "rating")
    r_opp = _check_finite(opponent_rating, "opponent_rating")
    adv = _check_finite(home_advantage, "home_advantage")
    return 1.0 / (1.0 + 10.0 ** ((r_opp - r - adv) / 400.0))


def elo_goal_multiplier(goal_difference: int) -> float:
    """World Football Elo margin multiplier: 1 for 0-1 goals, 1.5 for 2, (11 + n) / 8 for n >= 3."""
    if isinstance(goal_difference, bool) or not isinstance(goal_difference, int):
        raise ValueError(f"goal_difference must be an integer, got {goal_difference!r}")
    n = abs(goal_difference)
    if n <= 1:
        return 1.0
    if n == 2:
        return 1.5
    return (11.0 + n) / 8.0


def elo_update(
    rating_home: float,
    rating_away: float,
    home_goals: int,
    away_goals: int,
    k_factor: float = 20.0,
    home_advantage: float = 65.0,
) -> tuple[float, float]:
    """Both clubs' Elo after one match (zero-sum: what one gains the other loses)."""
    r_h = _check_finite(rating_home, "rating_home")
    r_a = _check_finite(rating_away, "rating_away")
    hg = _check_non_neg_int(home_goals, "home_goals")
    ag = _check_non_neg_int(away_goals, "away_goals")
    k = _check_finite(k_factor, "k_factor")
    if k <= 0.0:
        raise ValueError(f"k_factor must be > 0.0, got {k}")
    expected_home = elo_expected_score(r_h, r_a, home_advantage)
    actual_home = 1.0 if hg > ag else (0.5 if hg == ag else 0.0)
    delta = k * elo_goal_multiplier(hg - ag) * (actual_home - expected_home)
    return r_h + delta, r_a - delta
