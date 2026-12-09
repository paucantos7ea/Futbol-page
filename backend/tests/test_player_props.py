"""Exhaustive IEEE-754 float64 tests for the discrete player props engine."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backend.core.math_engine import poisson_pmf
from backend.core.player_props_engine import (
    compute_empirical_hit_rates,
    negbin_pmf,
    predict_player_prop,
)

TOL = 1e-12


class TestDiscreteDistributions:
    def test_poisson_and_negbin_tail_mass_converge_to_one(self) -> None:
        p_mass = sum(poisson_pmf(k, 2.8) for k in range(60))
        assert abs(p_mass - 1.0) < TOL

        nb_mass = sum(negbin_pmf(k, mean=2.8, variance=6.5) for k in range(150))
        assert abs(nb_mass - 1.0) < TOL

    def test_negbin_converges_to_poisson_as_overdispersion_vanishes(self) -> None:
        mean = 2.4
        eps = 1e-13
        for k in range(12):
            p_pois = poisson_pmf(k, mean)
            p_nb = negbin_pmf(k, mean, mean + eps)
            assert abs(p_nb - p_pois) < TOL

    @pytest.mark.parametrize(
        ("k", "mean", "variance"),
        [
            (-1, 2.0, 3.0),
            (True, 2.0, 3.0),  # type: ignore[arg-type]
            (0, 0.0, 1.0),
            (0, -1.0, 1.0),
            (0, 2.0, 2.0),
            (0, 2.0, 1.5),
            (0, float("nan"), 3.0),
            (0, 2.0, float("inf")),
        ],
    )
    def test_negbin_invalid_inputs_raise(self, k: int, mean: float, variance: float) -> None:
        with pytest.raises(ValueError):
            negbin_pmf(k, mean, variance)


class TestPredictPlayerProp:
    def test_selects_negative_binomial_for_overdispersed_counts(self) -> None:
        # Mean = 2.0, Variance > 1.05 * 2.0
        records = [
            {"shots": 0, "minutes_played": 90},
            {"shots": 0, "minutes_played": 90},
            {"shots": 1, "minutes_played": 90},
            {"shots": 3, "minutes_played": 90},
            {"shots": 4, "minutes_played": 90},
            {"shots": 4, "minutes_played": 90},
        ]
        res = predict_player_prop(records, stat_key="shots", lines=(0.5, 1.5, 2.5, 3.5))
        assert res["distribution_used"] == "negative_binomial"
        assert res["variance_adj"] > res["mean_adj"] * 1.05
        for line_info in res["lines"].values():
            assert abs((line_info["prob_over"] + line_info["prob_under"]) - 1.0) < TOL
            assert abs(line_info["prob_over"] * line_info["fair_odd_over"] - 1.0) < TOL
            assert abs(line_info["prob_under"] * line_info["fair_odd_under"] - 1.0) < TOL

    def test_selects_poisson_for_equidispersed_or_underdispersed_counts(self) -> None:
        # Constant or tightly clustered shots -> variance <= 1.05 * mean
        records = [
            {"shots": 2, "minutes_played": 90},
            {"shots": 2, "minutes_played": 90},
            {"shots": 2, "minutes_played": 90},
            {"shots": 2, "minutes_played": 90},
            {"shots": 2, "minutes_played": 90},
        ]
        res = predict_player_prop(records, stat_key="shots")
        assert res["distribution_used"] == "poisson"
        assert abs(res["mean_adj"] - 2.0) < TOL
        for line_info in res["lines"].values():
            assert abs((line_info["prob_over"] + line_info["prob_under"]) - 1.0) < TOL

    def test_fallback_scaling_and_bayesian_shrinkage(self) -> None:
        # No match meets min_minutes=45 -> falls back to positive minutes scaled to 75.0
        sub_records = [
            {"shots": 1, "minutes_played": 25},
            {"shots": 1, "minutes_played": 25},
        ]
        res = predict_player_prop(
            sub_records,
            stat_key="shots",
            league_avg_stat=1.5,
            min_minutes=45,
            prior_n0=4.0,
        )
        # Each scaled to 75 mins => 3.0; n=2 < 5 => shrunk (2*3.0 + 4*1.5)/(2+4) = 2.0
        assert res["sample_size"] == 2
        assert abs(res["sample_mean"] - 3.0) < TOL
        assert abs(res["mean_adj"] - 2.0) < TOL

    def test_cameo_guard_ignores_appearances_of_a_few_minutes(self) -> None:
        # One shot in a 3-minute cameo is not a 30-shots-per-90 player.
        cameo = [{"shots": 1, "minutes_played": 3}, {"shots": 1, "minutes_played": 25}]
        res = predict_player_prop(cameo, stat_key="shots", lines=[0.5])
        assert res["sample_size"] == 1
        assert abs(res["sample_mean"] - 1.0 * 75.0 / 25.0) < TOL
        # Only cameos: no projection at all instead of an absurd one.
        only_cameos = [{"shots": 1, "minutes_played": 3}, {"shots": 2, "minutes_played": 5}]
        none = predict_player_prop(only_cameos, stat_key="shots", lines=[0.5])
        assert none["sample_size"] == 0
        assert none["lines"]["0.5"]["prob_over"] == 0.0
        # The guard can be switched off.
        raw = predict_player_prop(only_cameos, stat_key="shots", min_fallback_minutes=0.0)
        assert raw["sample_size"] == 2
        with pytest.raises(ValueError):
            predict_player_prop(cameo, stat_key="shots", min_fallback_minutes=-1.0)
        with pytest.raises(ValueError):
            predict_player_prop(cameo, stat_key="shots", min_fallback_minutes=float("nan"))

    def test_expected_minutes_and_context_factors(self) -> None:
        records = [
            {"shots": 2, "minutes_played": 60},
            {"shots": 2, "minutes_played": 60},
            {"shots": 2, "minutes_played": 60},
            {"shots": 2, "minutes_played": 60},
            {"shots": 2, "minutes_played": 60},
        ]
        res = predict_player_prop(
            records,
            stat_key="shots",
            opponent_factor=1.2,
            venue_factor=1.1,
            expected_minutes=90.0,
        )
        # 2 * (90/60) = 3.0, then * 1.2 * 1.1 = 3.96
        assert abs(res["sample_mean"] - 3.0) < TOL
        assert abs(res["mean_adj"] - (3.0 * 1.2 * 1.1)) < TOL

    def test_poisson_count_variance_scales_linearly_not_quadratically(self) -> None:
        # Sub averaging 15 min with raw_mean == raw_var == 1.0 (equidispersed Poisson).
        # Scaling to 75 min (scale = 5.0) must give sample_mean == sample_variance == 5.0 (Poisson),
        # NOT 25.0 (quadratic scaling bug).
        records = [
            {"shots": 0, "minutes_played": 15},
            {"shots": 0, "minutes_played": 15},
            {"shots": 2, "minutes_played": 15},
            {"shots": 2, "minutes_played": 15},
        ]
        # Construct exact equidispersed sample: mean=1.0, var=(1+1+1+1)/3? Wait: [0,0,1,1,1,1,2,2] -> mean=1, var=4/7;
        # For exact mean=1.0, var=1.0: [0, 0, 0, 2, 2, 2]? var = 6/5=1.2. With [0, 1, 1, 2]: mean=1, var=2/3.
        # Use [0, 0, 2, 2] -> raw_mean=1.0, raw_var=4/3=1.333333..., excess=1/3.
        # Under true Poisson-Gamma law: scaled_var = 5*1.0 + 25*(4/3 - 1.0) = 5 + 25/3 = 13.3333... (NOT 25*4/3 = 33.3333!)
        res_od = predict_player_prop(records, stat_key="shots", expected_minutes=75.0, min_minutes=45)
        assert abs(res_od["sample_mean"] - 5.0) < TOL
        assert abs(res_od["sample_variance"] - (5.0 + 25.0 * (4.0 / 3.0 - 1.0))) < TOL

        # Exact equidispersed sample on 15-min starts (min_minutes=10): mean=1.0, var=1.0 via [0, 0, 1, 1, 3]? sum=5, mean=1, sq=1+1+0+0+4=6, var=6/4=1.5
        # Use 5-match sample [0, 0, 1, 2, 2] -> sum=5, mean=1.0, sq=1+1+0+1+1=4, var=4/4=1.0!
        eq_records = [
            {"shots": 0, "minutes_played": 15},
            {"shots": 0, "minutes_played": 15},
            {"shots": 1, "minutes_played": 15},
            {"shots": 2, "minutes_played": 15},
            {"shots": 2, "minutes_played": 15},
        ]
        res_eq = predict_player_prop(eq_records, stat_key="shots", expected_minutes=75.0, min_minutes=10)
        assert abs(res_eq["sample_mean"] - 5.0) < TOL
        assert abs(res_eq["sample_variance"] - 5.0) < TOL
        assert res_eq["distribution_used"] == "poisson"

    def test_invalid_prop_inputs_raise(self) -> None:
        with pytest.raises(ValueError):
            predict_player_prop([], stat_key="")
        with pytest.raises(ValueError):
            predict_player_prop([{"shots": 1, "minutes_played": 90}], stat_key="shots", opponent_factor=0.0)
        with pytest.raises(ValueError):
            predict_player_prop([{"shots": 1, "minutes_played": 90}], stat_key="shots", venue_factor=-1.0)
        with pytest.raises(ValueError):
            predict_player_prop([{"shots": float("nan"), "minutes_played": 90}], stat_key="shots")


class TestEmpiricalHitRates:
    def test_l5_l10_l20_home_away_and_streak(self) -> None:
        base = datetime(2026, 1, 1, 15, 0, tzinfo=timezone.utc)
        # Create 22 matches in chronological order (oldest first) so sorting is tested
        records = []
        for idx in range(22):
            # Most recent 4 (idx=18..21) will be hits (> 1.5); idx=17 is miss (<= 1.5)
            shots = 3 if idx >= 18 else (2 if idx % 2 == 0 and idx < 17 else 1)
            records.append(
                {
                    "kickoff_utc": (base + timedelta(days=idx * 7)).isoformat(),
                    "is_home": (idx % 2 == 0),
                    "shots": shots,
                }
            )

        summary = compute_empirical_hit_rates(records, stat_key="shots", line=1.5)
        assert summary["current_streak"] == 4
        # Most recent 5: idx 21(3), 20(3), 19(3), 18(3), 17(1) -> 4/5 = 0.8
        assert summary["all"]["l5"] == {"hits": 4, "total": 5, "rate": 0.8}
        assert summary["all"]["l10"]["total"] == 10
        assert summary["all"]["l20"]["total"] == 20
        # 11 home and 11 away total -> L20 total is capped at 11
        assert summary["home"]["l20"]["total"] == 11
        assert summary["away"]["l20"]["total"] == 11
        # Recent home matches (even idx): 20(3), 18(3), 16(2), 14(2), 12(2) -> 5/5 = 1.0
        assert summary["home"]["l5"] == {"hits": 5, "total": 5, "rate": 1.0}
        # Recent away matches (odd idx): 21(3), 19(3), 17(1), 15(1), 13(1) -> 2/5 = 0.4
        assert summary["away"]["l5"] == {"hits": 2, "total": 5, "rate": 0.4}

    def test_invalid_empirical_inputs_raise(self) -> None:
        with pytest.raises(ValueError):
            compute_empirical_hit_rates([], stat_key="shots", line=-0.5)
        with pytest.raises(ValueError):
            compute_empirical_hit_rates([{"minutes_played": 90}], stat_key="shots", line=0.5)
