"""Discrete count-distribution engine for football player props (Negative Binomial & Poisson only)."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Sequence

from backend.core.math_engine import (
    _check_finite,
    _check_non_neg_int,
    bayesian_shrinkage,
    poisson_pmf,
)


def negbin_pmf(k: int, mean: float, variance: float) -> float:
    """Compute Negative Binomial PMF P(X = k | mean, variance) in log-space."""
    k_i = _check_non_neg_int(k, "k")
    mu = _check_finite(mean, "mean")
    var = _check_finite(variance, "variance")

    if mu <= 0.0:
        raise ValueError(f"mean must be > 0.0, got {mu}")
    if var <= mu:
        raise ValueError(f"variance ({var}) must be strictly greater than mean ({mu})")

    r = (mu * mu) / (var - mu)
    p = mu / var
    q = (var - mu) / var

    if k_i <= 256 or r >= 1e5:
        log_rising_q = sum(math.log(mu * p + j * q) for j in range(k_i))
        log_pmf = log_rising_q - math.lgamma(k_i + 1) + r * math.log1p(-q)
    else:
        log_pmf = (
            math.lgamma(k_i + r)
            - math.lgamma(k_i + 1)
            - math.lgamma(r)
            + r * math.log1p(-q)
            + k_i * math.log(q)
        )
    return math.exp(log_pmf)


def _extract_stat_and_minutes(
    record: Mapping[str, Any],
    stat_key: str,
    idx: int,
) -> tuple[float, float]:
    """Extract and validate non-negative finite stat value and minutes_played."""
    if stat_key not in record or record[stat_key] is None:
        raise ValueError(f"match_records[{idx}] is missing stat_key {stat_key!r}")
    val = _check_finite(record[stat_key], f"match_records[{idx}][{stat_key!r}]")
    if val < 0.0:
        raise ValueError(f"match_records[{idx}][{stat_key!r}] must be >= 0.0, got {val}")

    raw_mins = record.get("minutes_played", 0)
    if raw_mins is None:
        raw_mins = 0
    mins = _check_finite(raw_mins, f"match_records[{idx}]['minutes_played']")
    if mins < 0.0:
        raise ValueError(f"match_records[{idx}]['minutes_played'] must be >= 0.0, got {mins}")
    return val, mins


def predict_player_prop(
    match_records: Sequence[Mapping[str, Any]],
    stat_key: str,
    lines: Sequence[float] = (0.5, 1.5, 2.5, 3.5),
    opponent_factor: float = 1.0,
    venue_factor: float = 1.0,
    league_avg_stat: float | None = None,
    min_minutes: int = 45,
    expected_minutes: float | None = None,
    prior_n0: float = 5.0,
    min_fallback_minutes: float = 10.0,
) -> dict[str, Any]:
    """Predict discrete count probabilities for a football player prop market.

    Records with at least ``min_minutes`` are scaled to ``expected_minutes`` (when given).
    Without any, shorter appearances are rescaled per minute, ignoring cameos under
    ``min_fallback_minutes`` (one shot in 3 minutes is not a 25-shot-per-90 player).
    """
    if not stat_key:
        raise ValueError("stat_key must be a non-empty string")
    if len(lines) == 0:
        raise ValueError("lines must contain at least one threshold")

    opp_f = _check_finite(opponent_factor, "opponent_factor")
    ven_f = _check_finite(venue_factor, "venue_factor")
    n0_f = _check_finite(prior_n0, "prior_n0")
    min_mins = _check_finite(min_minutes, "min_minutes")
    min_fb_mins = _check_finite(min_fallback_minutes, "min_fallback_minutes")

    if opp_f <= 0.0:
        raise ValueError(f"opponent_factor must be > 0.0, got {opp_f}")
    if ven_f <= 0.0:
        raise ValueError(f"venue_factor must be > 0.0, got {ven_f}")
    if n0_f < 0.0:
        raise ValueError(f"prior_n0 must be >= 0.0, got {n0_f}")
    if min_mins < 0.0:
        raise ValueError(f"min_minutes must be >= 0, got {min_mins}")
    if min_fb_mins < 0.0:
        raise ValueError(f"min_fallback_minutes must be >= 0, got {min_fb_mins}")

    exp_mins: float | None = None
    if expected_minutes is not None:
        exp_mins = _check_finite(expected_minutes, "expected_minutes")
        if exp_mins <= 0.0:
            raise ValueError(f"expected_minutes must be > 0.0, got {exp_mins}")

    lg_avg: float | None = None
    if league_avg_stat is not None:
        lg_avg = _check_finite(league_avg_stat, "league_avg_stat")
        if lg_avg < 0.0:
            raise ValueError(f"league_avg_stat must be >= 0.0, got {lg_avg}")

    validated_lines: list[float] = []
    for idx, line in enumerate(lines):
        l_f = _check_finite(line, f"lines[{idx}]")
        if l_f < 0.0:
            raise ValueError(f"lines[{idx}] must be >= 0.0, got {l_f}")
        validated_lines.append(l_f)

    qualifying: list[tuple[float, float]] = []
    positive_mins: list[tuple[float, float]] = []
    for idx, rec in enumerate(match_records):
        val, mins = _extract_stat_and_minutes(rec, stat_key, idx)
        if mins >= min_mins:
            qualifying.append((val, mins))
        if mins > 0.0 and mins >= min_fb_mins:
            positive_mins.append((val, mins))

    if qualifying:
        n = len(qualifying)
        raw_vals = [v for v, _ in qualifying]
        raw_mean = sum(raw_vals) / n
        raw_var = (
            (sum((v - raw_mean) ** 2 for v in raw_vals) / (n - 1))
            if n >= 2
            else raw_mean
        )
        if exp_mins is not None:
            avg_minutes = sum(m for _, m in qualifying) / n
            scale = (exp_mins / avg_minutes) if avg_minutes > 0.0 else 1.0
        else:
            scale = 1.0
        sample_mean = raw_mean * scale
        if raw_var > raw_mean:
            sample_variance = scale * raw_mean + (scale ** 2) * (raw_var - raw_mean)
        else:
            sample_variance = scale * raw_var
    elif positive_mins:
        n = len(positive_mins)
        target_mins = exp_mins if exp_mins is not None else 75.0
        total_m = sum(m for _, m in positive_mins)
        total_v = sum(v for v, _ in positive_mins)
        hat_lam = (total_v / total_m) if total_m > 0.0 else 0.0
        sample_mean = hat_lam * target_mins
        if n >= 2 and hat_lam > 0.0:
            exp_counts = [hat_lam * m for _, m in positive_mins]
            sq_resid = sum((v - mu_i) ** 2 for (v, _), mu_i in zip(positive_mins, exp_counts))
            sum_mu = sum(exp_counts)
            sum_mu2 = sum(mu_i * mu_i for mu_i in exp_counts)
            excess = (n / (n - 1)) * sq_resid - sum_mu
            if excess > 0.0 and sum_mu2 > 0.0:
                alpha = excess / sum_mu2
                sample_variance = sample_mean + alpha * (sample_mean ** 2)
            else:
                fano = ((n / (n - 1)) * sq_resid) / sum_mu
                sample_variance = sample_mean * fano
        else:
            sample_variance = sample_mean
    else:
        n = 0
        sample_mean = 0.0
        sample_variance = 0.0

    if n == 0:
        mu = lg_avg if lg_avg is not None else 0.0
        var = mu
    else:
        mu = sample_mean
        var = sample_variance

        if n < 5 and lg_avg is not None:
            mu_shrunk = bayesian_shrinkage(sample_mean, float(n), lg_avg, n0=n0_f)
            if sample_mean > 0.0:
                var = (sample_variance / sample_mean) * mu_shrunk
            else:
                var = mu_shrunk
            mu = mu_shrunk

    mu_adj = mu * opp_f * ven_f
    var_adj = ((var / mu) * mu_adj) if mu > 0.0 else 0.0

    pmf_fn: Callable[[int], float]
    if mu_adj > 0.0 and var_adj > mu_adj * 1.05:
        distribution_used = "negative_binomial"
        pmf_fn = lambda k: negbin_pmf(k, mu_adj, var_adj)
    else:
        distribution_used = "poisson"
        pmf_fn = lambda k: poisson_pmf(k, mu_adj)

    line_results: dict[str, dict[str, float]] = {}
    for line_val in validated_lines:
        k_max = int(math.floor(line_val))
        p_under = sum(pmf_fn(k) for k in range(k_max + 1))
        p_under = min(max(p_under, 0.0), 1.0)
        p_over = 1.0 - p_under
        fair_odd_over = (1.0 / p_over) if p_over > 0.0 else float("inf")
        fair_odd_under = (1.0 / p_under) if p_under > 0.0 else float("inf")
        line_results[str(line_val)] = {
            "line": line_val,
            "prob_over": p_over,
            "prob_under": p_under,
            "fair_odd_over": fair_odd_over,
            "fair_odd_under": fair_odd_under,
        }

    return {
        "stat_key": stat_key,
        "sample_size": n,
        "sample_mean": sample_mean,
        "sample_variance": sample_variance,
        "mean_adj": mu_adj,
        "variance_adj": var_adj,
        "distribution_used": distribution_used,
        "lines": line_results,
    }


def _parse_kickoff_utc(raw: Any) -> datetime:
    """Parse datetime or ISO-8601 string into timezone-aware UTC datetime."""
    if isinstance(raw, datetime):
        if raw.tzinfo is None:
            return raw.replace(tzinfo=timezone.utc)
        return raw.astimezone(timezone.utc)
    if isinstance(raw, str):
        normalized = raw.replace("Z", "+00:00")
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    raise ValueError(f"Unsupported kickoff_utc value: {raw!r}")


def _is_home_record(record: Mapping[str, Any]) -> bool | None:
    """Return True for home, False for away, or None if venue is unspecified."""
    if "is_home" in record and record["is_home"] is not None:
        return bool(record["is_home"])
    venue = record.get("venue")
    if isinstance(venue, str):
        v = venue.strip().lower()
        if v == "home":
            return True
        if v == "away":
            return False
    return None


def _window_hit_rate(
    records: Sequence[Mapping[str, Any]],
    stat_key: str,
    line: float,
    window: int,
) -> dict[str, Any]:
    """Compute hits, total, and hit rate over the first `window` records."""
    subset = records[:window]
    total = len(subset)
    if total == 0:
        return {"hits": 0, "total": 0, "rate": 0.0}
    hits = sum(1 for rec in subset if float(rec[stat_key]) > line)
    return {"hits": hits, "total": total, "rate": hits / total}


def compute_empirical_hit_rates(
    match_records: Sequence[Mapping[str, Any]],
    stat_key: str,
    line: float,
) -> dict[str, Any]:
    """Compute L5/L10/L20 empirical hit rates (All/Home/Away) and current hit streak."""
    if not stat_key:
        raise ValueError("stat_key must be a non-empty string")
    line_f = _check_finite(line, "line")
    if line_f < 0.0:
        raise ValueError(f"line must be >= 0.0, got {line_f}")

    for idx, rec in enumerate(match_records):
        if stat_key not in rec or rec[stat_key] is None:
            raise ValueError(f"match_records[{idx}] is missing stat_key {stat_key!r}")
        val = _check_finite(rec[stat_key], f"match_records[{idx}][{stat_key!r}]")
        if val < 0.0:
            raise ValueError(f"match_records[{idx}][{stat_key!r}] must be >= 0.0, got {val}")

    ordered: list[Mapping[str, Any]] = list(match_records)
    if ordered and all("kickoff_utc" in r and r["kickoff_utc"] is not None for r in ordered):
        ordered.sort(key=lambda r: _parse_kickoff_utc(r["kickoff_utc"]), reverse=True)

    home_records = [r for r in ordered if _is_home_record(r) is True]
    away_records = [r for r in ordered if _is_home_record(r) is False]

    def _split_summary(split_recs: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
        return {
            "l5": _window_hit_rate(split_recs, stat_key, line_f, 5),
            "l10": _window_hit_rate(split_recs, stat_key, line_f, 10),
            "l20": _window_hit_rate(split_recs, stat_key, line_f, 20),
        }

    current_streak = 0
    for rec in ordered:
        if float(rec[stat_key]) > line_f:
            current_streak += 1
        else:
            break

    return {
        "stat_key": stat_key,
        "line": line_f,
        "all": _split_summary(ordered),
        "home": _split_summary(home_records),
        "away": _split_summary(away_records),
        "current_streak": current_streak,
    }
