"""Quantitative backtesting and calibration metrics in IEEE-754 float64."""

from __future__ import annotations

import math
from collections.abc import Sequence as AbcSequence
from typing import Sequence

from backend.core.math_engine import _check_finite


def _is_seq(x: object) -> bool:
    """Return True if x is a non-string Sequence."""
    return isinstance(x, AbcSequence) and not isinstance(x, (str, bytes))


def compute_roi_yield(profits: Sequence[float], stakes: Sequence[float]) -> float:
    """Compute ROI / Yield percentage: (sum(profits) / sum(stakes)) * 100."""
    if len(profits) != len(stakes):
        raise ValueError("profits and stakes must have the same length")
    if len(profits) == 0:
        return 0.0

    total_profit = 0.0
    total_stake = 0.0
    for idx, (profit, stake) in enumerate(zip(profits, stakes)):
        p_f = _check_finite(profit, f"profits[{idx}]")
        s_f = _check_finite(stake, f"stakes[{idx}]")
        if s_f < 0.0:
            raise ValueError(f"stakes[{idx}] must be >= 0.0, got {s_f}")
        total_profit += p_f
        total_stake += s_f

    if total_stake == 0.0:
        return 0.0
    return (total_profit / total_stake) * 100.0


def compute_hit_rate(statuses: Sequence[str]) -> float:
    """Compute hit rate percentage over settled WON and LOST bets."""
    won = 0
    lost = 0
    for idx, status in enumerate(statuses):
        if not isinstance(status, str):
            raise ValueError(f"statuses[{idx}] must be a string, got {type(status).__name__}")
        norm = status.strip().upper()
        if norm == "WON":
            won += 1
        elif norm == "LOST":
            lost += 1

    settled = won + lost
    if settled == 0:
        return 0.0
    return (won / settled) * 100.0


def compute_max_drawdown(equity_series: Sequence[float]) -> float:
    """Compute maximum percentage peak-to-trough drawdown across an equity curve."""
    if len(equity_series) == 0:
        return 0.0

    peak = _check_finite(equity_series[0], "equity_series[0]")
    max_dd = 0.0
    for idx, val in enumerate(equity_series):
        eq = _check_finite(val, f"equity_series[{idx}]")
        if eq > peak:
            peak = eq
        elif peak > 0.0:
            dd = (peak - eq) / peak
            if dd > max_dd:
                max_dd = dd
    return max_dd * 100.0


def compute_avg_clv(odds_taken: Sequence[float], closing_odds: Sequence[float]) -> float:
    """Compute average Closing Line Value percentage: mean((odd_taken / closing_odd - 1) * 100)."""
    if len(odds_taken) != len(closing_odds):
        raise ValueError("odds_taken and closing_odds must have the same length")
    if len(odds_taken) == 0:
        return 0.0

    clv_sum = 0.0
    for idx, (taken, closing) in enumerate(zip(odds_taken, closing_odds)):
        ot = _check_finite(taken, f"odds_taken[{idx}]")
        oc = _check_finite(closing, f"closing_odds[{idx}]")
        if ot <= 1.0:
            raise ValueError(f"odds_taken[{idx}] must be > 1.0, got {ot}")
        if oc <= 1.0:
            raise ValueError(f"closing_odds[{idx}] must be > 1.0, got {oc}")
        clv_sum += ((ot / oc) - 1.0) * 100.0
    return clv_sum / len(odds_taken)


def _validate_binary_outcome(y: object, idx: int) -> int:
    """Validate binary outcome is 0 or 1 (excluding bool)."""
    if isinstance(y, bool) or not isinstance(y, int) or y not in (0, 1):
        raise ValueError(f"outcomes[{idx}] must be 0 or 1, got {y!r}")
    return y


def _validate_prob(p: object, name: str) -> float:
    """Validate probability is finite in [0.0, 1.0]."""
    p_f = _check_finite(p, name)  # type: ignore[arg-type]
    if not (0.0 <= p_f <= 1.0):
        raise ValueError(f"{name} must be in [0.0, 1.0], got {p_f}")
    return p_f


def _parse_multiclass_targets(
    outcomes: Sequence[int] | Sequence[Sequence[int]],
    n_samples: int,
    n_classes: int,
) -> list[list[int]]:
    """Normalize multiclass outcomes (class indices or one-hot vectors) into one-hot rows."""
    is_onehot = _is_seq(outcomes[0])
    targets: list[list[int]] = []

    for idx in range(n_samples):
        y = outcomes[idx]
        if is_onehot:
            if not _is_seq(y) or len(y) != n_classes:  # type: ignore[arg-type]
                raise ValueError(
                    f"outcomes[{idx}] must be a sequence of length {n_classes}"
                )
            row: list[int] = []
            for k, val in enumerate(y):  # type: ignore[union-attr]
                row.append(_validate_binary_outcome(val, idx))
            if sum(row) != 1:
                raise ValueError(f"outcomes[{idx}] one-hot vector must sum to 1")
            targets.append(row)
        else:
            if isinstance(y, bool) or not isinstance(y, int) or not (0 <= y < n_classes):
                raise ValueError(
                    f"outcomes[{idx}] class index must be in [0, {n_classes - 1}], got {y!r}"
                )
            row = [0] * n_classes
            row[y] = 1
            targets.append(row)
    return targets


def compute_brier_score(
    probs: Sequence[float] | Sequence[Sequence[float]],
    outcomes: Sequence[int] | Sequence[Sequence[int]],
) -> float:
    """Compute Brier score for binary or multiclass probability forecasts."""
    if len(probs) == 0:
        raise ValueError("probs and outcomes must not be empty")
    if len(probs) != len(outcomes):
        raise ValueError("probs and outcomes must have the same length")

    n = len(probs)
    if not _is_seq(probs[0]):
        total_sq = 0.0
        for idx, (p, y) in enumerate(zip(probs, outcomes)):
            if _is_seq(p):
                raise ValueError(f"Inconsistent element type at probs[{idx}]")
            p_f = _validate_prob(p, f"probs[{idx}]")
            y_i = _validate_binary_outcome(y, idx)
            diff = p_f - y_i
            total_sq += diff * diff
        return total_sq / n

    n_classes = len(probs[0])  # type: ignore[arg-type]
    if n_classes < 2:
        raise ValueError("Multiclass probabilities must have at least 2 classes")

    targets = _parse_multiclass_targets(outcomes, n, n_classes)
    total_sq = 0.0
    for idx, p_row in enumerate(probs):
        if not _is_seq(p_row) or len(p_row) != n_classes:  # type: ignore[arg-type]
            raise ValueError(f"probs[{idx}] must be a sequence of length {n_classes}")
        y_row = targets[idx]
        for k, (p_val, y_val) in enumerate(zip(p_row, y_row)):  # type: ignore[arg-type]
            p_f = _validate_prob(p_val, f"probs[{idx}][{k}]")
            diff = p_f - y_val
            total_sq += diff * diff
    return total_sq / n


def compute_log_loss(
    probs: Sequence[float] | Sequence[Sequence[float]],
    outcomes: Sequence[int] | Sequence[Sequence[int]],
    eps: float = 1e-15,
) -> float:
    """Compute binary or multiclass logarithmic loss with probability clipping."""
    eps_f = _check_finite(eps, "eps")
    if not (0.0 < eps_f < 0.5):
        raise ValueError(f"eps must be strictly in (0.0, 0.5), got {eps_f}")
    if len(probs) == 0:
        raise ValueError("probs and outcomes must not be empty")
    if len(probs) != len(outcomes):
        raise ValueError("probs and outcomes must have the same length")

    n = len(probs)
    if not _is_seq(probs[0]):
        total_loss = 0.0
        for idx, (p, y) in enumerate(zip(probs, outcomes)):
            if _is_seq(p):
                raise ValueError(f"Inconsistent element type at probs[{idx}]")
            p_f = _validate_prob(p, f"probs[{idx}]")
            y_i = _validate_binary_outcome(y, idx)
            p_clip = min(max(p_f, eps_f), 1.0 - eps_f)
            if y_i == 1:
                total_loss -= math.log(p_clip)
            else:
                total_loss -= math.log(1.0 - p_clip)
        return total_loss / n

    n_classes = len(probs[0])  # type: ignore[arg-type]
    if n_classes < 2:
        raise ValueError("Multiclass probabilities must have at least 2 classes")

    targets = _parse_multiclass_targets(outcomes, n, n_classes)
    total_loss = 0.0
    for idx, p_row in enumerate(probs):
        if not _is_seq(p_row) or len(p_row) != n_classes:  # type: ignore[arg-type]
            raise ValueError(f"probs[{idx}] must be a sequence of length {n_classes}")
        y_row = targets[idx]
        for k, (p_val, y_val) in enumerate(zip(p_row, y_row)):  # type: ignore[arg-type]
            p_f = _validate_prob(p_val, f"probs[{idx}][{k}]")
            if y_val == 1:
                p_clip = min(max(p_f, eps_f), 1.0 - eps_f)
                total_loss -= math.log(p_clip)
    return total_loss / n
