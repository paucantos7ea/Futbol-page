"""Quantitative football mathematics, player props, and backtesting core."""

from backend.core.backtesting_metrics import (
    compute_avg_clv,
    compute_brier_score,
    compute_hit_rate,
    compute_log_loss,
    compute_max_drawdown,
    compute_roi_yield,
)
from backend.core.math_engine import (
    bayesian_shrinkage,
    blend_with_market,
    dixon_coles_rho_bounds,
    dixon_coles_tau,
    evaluate_value,
    expected_goals_lambdas,
    football_poisson_model,
    poisson_pmf,
    remove_vig,
    weighted_team_average,
)
from backend.core.player_props_engine import (
    compute_empirical_hit_rates,
    negbin_pmf,
    predict_player_prop,
)

__all__ = [
    "bayesian_shrinkage",
    "blend_with_market",
    "compute_avg_clv",
    "compute_brier_score",
    "compute_empirical_hit_rates",
    "compute_hit_rate",
    "compute_log_loss",
    "compute_max_drawdown",
    "compute_roi_yield",
    "dixon_coles_rho_bounds",
    "dixon_coles_tau",
    "evaluate_value",
    "expected_goals_lambdas",
    "football_poisson_model",
    "negbin_pmf",
    "poisson_pmf",
    "predict_player_prop",
    "remove_vig",
    "weighted_team_average",
]
