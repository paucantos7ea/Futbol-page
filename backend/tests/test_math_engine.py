"""Exhaustive IEEE-754 float64 invariant tests for math_engine and backtesting_metrics."""

from __future__ import annotations

import math

import pytest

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
    elo_expected_score,
    elo_goal_multiplier,
    elo_update,
    evaluate_value,
    expected_goals_lambdas,
    football_poisson_model,
    poisson_pmf,
    remove_vig,
    weighted_team_average,
)

TOL = 1e-12


class TestRemoveVig:
    @pytest.mark.parametrize("method", ["power", "multiplicative"])
    def test_fair_probs_sum_to_one_exact(self, method: str) -> None:
        res_2way = remove_vig([1.85, 2.05], method=method)
        assert abs(sum(res_2way["fair_probs"]) - 1.0) < TOL

        res_3way = remove_vig([1.65, 3.90, 5.40], method=method)
        assert abs(sum(res_3way["fair_probs"]) - 1.0) < TOL
        for p, o in zip(res_3way["fair_probs"], res_3way["fair_odds"]):
            assert abs(p * o - 1.0) < TOL

    def test_power_exceeds_multiplicative_on_favorite(self) -> None:
        odds = [1.45, 4.50, 7.50]
        p_pow = remove_vig(odds, method="power")
        p_mul = remove_vig(odds, method="multiplicative")

        assert p_pow["power_k"] > 1.0
        assert p_mul["power_k"] == 1.0
        # Favorite-longshot bias correction gives higher fair prob to the favorite
        assert p_pow["fair_probs"][0] > p_mul["fair_probs"][0]
        # And lower fair prob to the longshot
        assert p_pow["fair_probs"][2] < p_mul["fair_probs"][2]

    def test_zero_vig_and_negative_vig(self) -> None:
        fair = remove_vig([2.0, 2.0], method="power")
        assert abs(fair["overround"] - 1.0) < TOL
        assert abs(fair["margin"]) < TOL
        assert abs(fair["power_k"] - 1.0) < TOL
        assert abs(fair["fair_probs"][0] - 0.5) < TOL

        arb = remove_vig([2.10, 2.10], method="power")
        assert arb["overround"] < 1.0
        assert 0.0 < arb["power_k"] < 1.0
        assert abs(sum(arb["fair_probs"]) - 1.0) < TOL
        assert abs(arb["fair_probs"][0] - 0.5) < TOL

    def test_extreme_longshot_underflow_does_not_raise_zero_division(self) -> None:
        res = remove_vig([1.01, 1.01, 100000.0], method="power")
        assert abs(sum(res["fair_probs"]) - 1.0) < TOL
        assert all(math.isfinite(p) for p in res["fair_probs"])
        assert res["fair_odds"][2] == float("inf") or res["fair_odds"][2] > 1.0

    @pytest.mark.parametrize(
        "bad_odds",
        [
            [],
            [2.0],
            [1.0, 2.0],
            [0.95, 2.5],
            [-1.5, 2.5],
            [float("nan"), 2.0],
            [float("inf"), 2.0],
            [float("-inf"), 2.0],
            [True, 2.0],  # type: ignore[list-item]
        ],
    )
    def test_invalid_odds_raise(self, bad_odds: list[float]) -> None:
        with pytest.raises(ValueError):
            remove_vig(bad_odds)

    def test_unknown_method_raises(self) -> None:
        with pytest.raises(ValueError):
            remove_vig([1.9, 1.9], method="additive")


class TestTeamAveragesAndShrinkage:
    def test_weighted_average_behavior(self) -> None:
        assert weighted_team_average([], []) == (0.0, 0.0)

        mean_zero_xi, eff_n = weighted_team_average([1.0, 2.0, 3.0], [10.0, 20.0, 30.0], xi=0.0)
        assert abs(mean_zero_xi - 2.0) < TOL
        assert abs(eff_n - 3.0) < TOL

        mean_recency, eff_rec = weighted_team_average([3.0, 0.0], [0.0, 100.0], xi=0.02)
        assert mean_recency > 2.5
        assert 1.0 < eff_rec < 2.0

        with pytest.raises(ValueError):
            weighted_team_average([1.0, 2.0], [0.0])
        with pytest.raises(ValueError):
            weighted_team_average([1.0], [-1.0])
        with pytest.raises(ValueError):
            weighted_team_average([float("nan")], [0.0])

    def test_bayesian_shrinkage_and_lambdas(self) -> None:
        assert abs(bayesian_shrinkage(3.0, 0.0, 1.4, n0=5.0) - 1.4) < TOL
        assert abs(bayesian_shrinkage(2.4, 5.0, 1.4, n0=5.0) - 1.9) < TOL
        assert abs(bayesian_shrinkage(2.0, 0.0, 1.5, n0=0.0) - 1.5) < TOL

        lh, la = expected_goals_lambdas(1.8, 1.0, 1.2, 1.5, 1.5, 1.2)
        assert abs(lh - (1.8 / 1.5) * (1.5 / 1.5) * 1.5) < TOL
        assert abs(la - (1.2 / 1.2) * (1.0 / 1.2) * 1.2) < TOL

        with pytest.raises(ValueError):
            bayesian_shrinkage(-0.1, 5.0, 1.4)
        with pytest.raises(ValueError):
            expected_goals_lambdas(1.5, 1.0, 1.2, 1.0, 0.0, 1.2)


class TestFootballPoissonModel:
    @pytest.mark.parametrize(
        ("lh", "la", "rho"),
        [
            (1.65, 1.15, -0.10),
            (5.0, 5.0, -0.02),
            (0.0, 0.0, -0.10),
            (2.4, 0.0, -0.10),
            (0.0, 1.9, 0.05),
        ],
    )
    def test_probability_conservation_invariants(self, lh: float, la: float, rho: float) -> None:
        model = football_poisson_model(lh, la, rho=rho)

        # 1X2 sums to 1.0
        assert abs((model["prob_home"] + model["prob_draw"] + model["prob_away"]) - 1.0) < TOL

        # Under/Over pairs sum to 1.0
        for label in ("05", "15", "25", "35", "45"):
            p_sum = model[f"prob_under_{label}"] + model[f"prob_over_{label}"]
            assert abs(p_sum - 1.0) < TOL

        # BTTS sums to 1.0
        assert abs((model["prob_btts_yes"] + model["prob_btts_no"]) - 1.0) < TOL

        # Double chance complements
        assert abs((model["prob_1x"] + model["prob_away"]) - 1.0) < TOL
        assert abs((model["prob_x2"] + model["prob_home"]) - 1.0) < TOL
        assert abs((model["prob_12"] + model["prob_draw"]) - 1.0) < TOL

        # Score matrix 0-0 matches Under 0.5
        assert abs(model["score_matrix"][0][0] - model["prob_under_05"]) < TOL

    def test_dixon_coles_draw_increase_and_under25_preservation(self) -> None:
        lh, la = 1.45, 1.25
        indep = football_poisson_model(lh, la, rho=0.0)
        dc = football_poisson_model(lh, la, rho=-0.12)

        # Negative rho increases draw probability
        assert dc["prob_draw"] > indep["prob_draw"]
        # Dixon-Coles adjustments sum to 0 identically over {(0,0),(0,1),(1,0),(1,1)},
        # which all lie in Under 2.5, so prob_under_25 is invariant
        assert abs(dc["prob_under_25"] - indep["prob_under_25"]) < TOL

    @pytest.mark.parametrize(
        ("lh", "la", "rho"),
        [
            (1.6, 1.2, -0.10),
            (5.0, 5.0, -0.02),
            (0.0, 2.0, -0.05),
        ],
    )
    def test_closed_form_btts_matches_numerical_grid_sum(
        self, lh: float, la: float, rho: float
    ) -> None:
        model = football_poisson_model(lh, la, rho=rho)
        k_ref = max(model["max_goals"] + 15, 45)

        px = [poisson_pmf(h, lh) for h in range(k_ref + 1)]
        py = [poisson_pmf(a, la) for a in range(k_ref + 1)]
        btts_num = 0.0
        for h in range(1, k_ref + 1):
            for a in range(1, k_ref + 1):
                tau = (1.0 - rho) if (h == 1 and a == 1) else 1.0
                btts_num += px[h] * py[a] * tau

        assert abs(model["prob_btts_yes"] - btts_num) < TOL

    def test_high_lambda_ou_and_btts_precision_within_tol(self) -> None:
        lh, la, rho = 5.0, 5.0, -0.02
        model = football_poisson_model(lh, la, rho=rho)
        k_ref = model["max_goals"]
        px = [poisson_pmf(h, lh) for h in range(k_ref + 1)]
        py = [poisson_pmf(a, la) for a in range(k_ref + 1)]
        under_25_num = sum(
            px[h] * py[a] * (dixon_coles_tau(h, a, lh, la, rho) if (h <= 1 and a <= 1) else 1.0)
            for h in range(3)
            for a in range(3)
            if h + a <= 2
        )
        assert abs(model["prob_under_25"] - under_25_num) < TOL
        # Check exact tail mass < 1e-12
        total_mass = sum(px[h] * py[a] for h in range(k_ref + 1) for a in range(k_ref + 1))
        assert abs(1.0 - total_mass) < TOL

    def test_rho_bounds_raise_and_clamp(self) -> None:
        lh, la = 2.5, 2.0
        rho_min, rho_max = dixon_coles_rho_bounds(lh, la)
        assert rho_min == max(-1.0 / lh, -1.0 / la)
        assert rho_max == min(1.0 / (lh * la), 1.0)

        with pytest.raises(ValueError):
            football_poisson_model(lh, la, rho=rho_min - 0.1, clamp_rho=False)
        with pytest.raises(ValueError):
            football_poisson_model(lh, la, rho=rho_max + 0.1, clamp_rho=False)

        clamped_low = football_poisson_model(lh, la, rho=rho_min - 0.5, clamp_rho=True)
        assert abs(clamped_low["rho_used"] - 0.95 * rho_min) < TOL
        assert abs((clamped_low["prob_home"] + clamped_low["prob_draw"] + clamped_low["prob_away"]) - 1.0) < TOL

        clamped_high = football_poisson_model(lh, la, rho=rho_max + 0.5, clamp_rho=True)
        assert abs(clamped_high["rho_used"] - 0.95 * rho_max) < TOL

    @pytest.mark.parametrize(
        ("lh", "la", "rho"),
        [
            (-0.1, 1.0, 0.0),
            (1.0, -0.1, 0.0),
            (float("nan"), 1.0, 0.0),
            (1.0, float("inf"), 0.0),
            (1.0, 1.0, float("nan")),
        ],
    )
    def test_invalid_model_inputs_raise(self, lh: float, la: float, rho: float) -> None:
        with pytest.raises(ValueError):
            football_poisson_model(lh, la, rho=rho)


class TestEvaluateValue:
    def test_fair_odd_gives_zero_ev_and_zero_kelly(self) -> None:
        prob = 0.4
        fair_odd = 1.0 / prob
        res = evaluate_value(prob_bot=prob, bookie_odd=fair_odd)
        assert abs(res["ev"]) < TOL
        assert abs(res["kelly_full"]) < TOL
        assert abs(res["suggested_virtual_stake"]) < TOL

    def test_max_stake_cap_and_negative_ev_zero_stake(self) -> None:
        huge_edge = evaluate_value(prob_bot=0.80, bookie_odd=5.0, kelly_fraction=1.0, max_stake=0.05)
        assert huge_edge["kelly_full"] > 0.05
        assert abs(huge_edge["suggested_virtual_stake"] - 0.05) < TOL

        neg_ev = evaluate_value(prob_bot=0.30, bookie_odd=2.50)
        assert neg_ev["ev"] < 0.0
        assert neg_ev["suggested_virtual_stake"] == 0.0

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"prob_bot": 0.0, "bookie_odd": 2.0},
            {"prob_bot": 1.0, "bookie_odd": 2.0},
            {"prob_bot": float("nan"), "bookie_odd": 2.0},
            {"prob_bot": 0.5, "bookie_odd": 1.0},
            {"prob_bot": 0.5, "bookie_odd": float("inf")},
            {"prob_bot": 0.5, "bookie_odd": 2.0, "fair_prob_market": 1.0},
            {"prob_bot": 0.5, "bookie_odd": 2.0, "kelly_fraction": 0.0},
            {"prob_bot": 0.5, "bookie_odd": 2.0, "max_stake": 1.5},
        ],
    )
    def test_invalid_inputs_raise(self, kwargs: dict[str, float]) -> None:
        with pytest.raises(ValueError):
            evaluate_value(**kwargs)

    def test_confidence_penalises_large_model_market_disagreement(self) -> None:
        common = {"bookie_odd": 2.30, "fair_prob_market": 0.46, "sample_size": 15, "market_margin": 0.03}
        plausible = evaluate_value(prob_bot=0.47, model_prob=0.48, **common)
        suspicious = evaluate_value(prob_bot=0.47, model_prob=0.70, **common)
        assert plausible["ev"] > 0.0 and plausible["edge_vs_market"] > 0.0
        # Same EV, but a 24pp model-vs-market gap is treated as model error, not edge.
        assert abs(plausible["ev"] - suspicious["ev"]) < TOL
        assert plausible["confidence_score"] > suspicious["confidence_score"]
        assert abs(plausible["confidence_score"] - 100.0 * (1.0 - 0.03 / 0.12 * 0.25)) < TOL

    def test_confidence_bounds_and_no_agreement_when_negative_ev(self) -> None:
        neg = evaluate_value(prob_bot=0.30, bookie_odd=2.50, fair_prob_market=0.38, sample_size=15, market_margin=0.0)
        # Only sample (35) and efficiency (25) components remain without EV/market agreement.
        assert abs(neg["confidence_score"] - 60.0) < TOL
        for p_model in (0.05, 0.5, 0.95):
            res = evaluate_value(prob_bot=0.5, bookie_odd=2.2, fair_prob_market=0.45, model_prob=p_model)
            assert 0.0 <= res["confidence_score"] <= 100.0

    def test_invalid_model_prob_raises(self) -> None:
        with pytest.raises(ValueError):
            evaluate_value(prob_bot=0.5, bookie_odd=2.0, model_prob=1.0)


class TestBlendWithMarket:
    def test_extremes_and_linear_pool(self) -> None:
        assert blend_with_market(0.60, 0.50, model_weight=1.0) == 0.60
        assert blend_with_market(0.60, 0.50, model_weight=0.0) == 0.50
        assert abs(blend_with_market(0.60, 0.50, model_weight=0.35) - 0.535) < TOL

    def test_blend_preserves_total_probability_of_full_market(self) -> None:
        model = [0.52, 0.27, 0.21]
        market = remove_vig([2.10, 3.40, 3.90])["fair_probs"]
        blended = [blend_with_market(pm, pk, 0.35) for pm, pk in zip(model, market)]
        assert abs(sum(blended) - 1.0) < TOL

    @pytest.mark.parametrize(
        "args",
        [(0.0, 0.5, 0.3), (0.5, 1.0, 0.3), (0.5, 0.5, -0.1), (0.5, 0.5, 1.1), (float("nan"), 0.5, 0.3)],
    )
    def test_invalid_inputs_raise(self, args: tuple[float, float, float]) -> None:
        with pytest.raises(ValueError):
            blend_with_market(*args)


class TestBacktestingMetrics:
    def test_brier_and_log_loss_binary_and_multiclass(self) -> None:
        assert abs(compute_brier_score([1.0, 0.0, 1.0], [1, 0, 1])) < TOL
        assert compute_log_loss([1.0, 0.0, 1.0 - 1e-15], [1, 0, 1]) < TOL

        mc_probs = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
        assert abs(compute_brier_score(mc_probs, [0, 1, 2])) < TOL
        assert abs(compute_brier_score(mc_probs, [[1, 0, 0], [0, 1, 0], [0, 0, 1]])) < TOL
        assert compute_log_loss(mc_probs, [0, 1, 2]) < TOL
        assert compute_log_loss(mc_probs, [[1, 0, 0], [0, 1, 0], [0, 0, 1]]) < TOL

        # Known binary Brier score: ((0.8-1)^2 + (0.2-0)^2)/2 = 0.04
        assert abs(compute_brier_score([0.8, 0.2], [1, 0]) - 0.04) < TOL

    def test_roi_hit_rate_drawdown_clv(self) -> None:
        roi = compute_roi_yield([10.0, -5.0, 15.0], [10.0, 5.0, 5.0])
        assert abs(roi - 100.0) < TOL

        hr = compute_hit_rate(["WON", "LOST", "WON", "PENDING", "VOID"])
        assert abs(hr - (2.0 / 3.0) * 100.0) < TOL

        # Peak 120 -> trough 90 => 25.0% drawdown; later peak 150 -> 135 => 10%
        mdd = compute_max_drawdown([100.0, 120.0, 90.0, 110.0, 150.0, 135.0])
        assert abs(mdd - 25.0) < TOL

        clv = compute_avg_clv([2.20, 1.90], [2.00, 2.00])
        expected_clv = (((2.20 / 2.00 - 1.0) + (1.90 / 2.00 - 1.0)) / 2.0) * 100.0
        assert abs(clv - expected_clv) < TOL

    def test_backtesting_invalid_inputs_raise(self) -> None:
        with pytest.raises(ValueError):
            compute_brier_score([], [])
        with pytest.raises(ValueError):
            compute_log_loss([0.5], [0, 1])
        with pytest.raises(ValueError):
            compute_roi_yield([1.0], [-1.0])
        with pytest.raises(ValueError):
            compute_avg_clv([1.0], [2.0])
        with pytest.raises(ValueError):
            compute_max_drawdown([100.0, float("nan")])


class TestElo:
    def test_expected_scores_are_complementary(self) -> None:
        for r1, r2, adv in [(1500.0, 1500.0, 0.0), (1620.0, 1480.0, 65.0), (1400.0, 1700.0, 65.0)]:
            e_home = elo_expected_score(r1, r2, adv)
            e_away = elo_expected_score(r2, r1, -adv)
            assert abs(e_home + e_away - 1.0) < TOL
        assert abs(elo_expected_score(1500.0, 1500.0) - 0.5) < TOL
        # 400 points of difference = 10:1 odds.
        assert abs(elo_expected_score(1900.0, 1500.0) - 10.0 / 11.0) < TOL

    def test_goal_multiplier_world_football_elo(self) -> None:
        assert elo_goal_multiplier(0) == 1.0
        assert elo_goal_multiplier(1) == 1.0
        assert elo_goal_multiplier(-1) == 1.0
        assert elo_goal_multiplier(2) == 1.5
        assert abs(elo_goal_multiplier(3) - 14.0 / 8.0) < TOL
        assert abs(elo_goal_multiplier(-5) - 16.0 / 8.0) < TOL

    def test_update_is_zero_sum_and_directional(self) -> None:
        h, a = elo_update(1500.0, 1500.0, 2, 0)
        assert abs((h + a) - 3000.0) < TOL
        assert h > 1500.0 > a
        # A home draw between equals costs the home side (home advantage was expected to win).
        h_d, a_d = elo_update(1500.0, 1500.0, 1, 1)
        assert h_d < 1500.0 < a_d
        expected = elo_expected_score(1500.0, 1500.0, 65.0)
        assert abs(h_d - (1500.0 + 20.0 * (0.5 - expected))) < TOL
        # Bigger wins move ratings more.
        h3, _ = elo_update(1500.0, 1500.0, 3, 0)
        assert h3 - 1500.0 > h - 1500.0

    @pytest.mark.parametrize(
        "args",
        [
            (1500.0, 1500.0, -1, 0),
            (1500.0, 1500.0, 1.5, 0),
            (float("nan"), 1500.0, 1, 0),
            (1500.0, float("inf"), 1, 0),
        ],
    )
    def test_invalid_inputs_raise(self, args: tuple[float, float, int, int]) -> None:
        with pytest.raises(ValueError):
            elo_update(*args)

    def test_invalid_k_and_goal_difference_raise(self) -> None:
        with pytest.raises(ValueError):
            elo_update(1500.0, 1500.0, 1, 0, k_factor=0.0)
        with pytest.raises(ValueError):
            elo_goal_multiplier(1.0)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            elo_goal_multiplier(True)  # type: ignore[arg-type]
