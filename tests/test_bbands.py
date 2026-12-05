"""Bollinger Bands — SMA centerline + N*stdev rails."""

from __future__ import annotations

from typing import Any

import pytest
from _helpers import (  # type: ignore[import-not-found]
    assert_last_bar_matches,
    bars_to_df,
    flat_bars,
    max_series_diff,
    monotone_up_bars,
    parity_bar_sets,
    post,
    ref_bbands,
    ref_sma,
    ref_true_range,
)


def test_bbands_middle_equals_sma() -> None:
    bars = monotone_up_bars(200, start=100.0, step=0.7)
    out = post(bars, {"bbands": True, "sma20": {"type": "sma", "length": 20}})
    assert out["bbands"]["middle"][-1] == pytest.approx(out["sma20"][-1], rel=1e-9, abs=1e-9)


def test_bbands_symmetric_around_middle() -> None:
    bars = monotone_up_bars(200, start=100.0, step=0.7)
    out = post(bars, {"bbands": True})
    upper = out["bbands"]["upper"][-1]
    middle = out["bbands"]["middle"][-1]
    lower = out["bbands"]["lower"][-1]
    assert upper - middle == pytest.approx(middle - lower, rel=1e-6, abs=1e-6)
    assert upper > middle > lower


def test_bbands_flat_collapses_to_price() -> None:
    out = post(flat_bars(200, price=50.0), {"bbands": True})
    for key in ("upper", "middle", "lower"):
        assert out["bbands"][key][-1] == pytest.approx(50.0, abs=1e-6)


@pytest.mark.parametrize("length", [10, 20, 50])
def test_bbands_matches_closed_form_on_real_data(
    eurusd_h1_fixture: dict[str, Any], length: int
) -> None:
    """Population standard deviation (ddof=0), as Bollinger defines it."""
    bars = eurusd_h1_fixture["bars"]
    df = bars_to_df(bars)
    expected = ref_bbands(df["close"], length=length, std=2.0)
    out = post(bars, {"bbands": {"type": "bbands", "length": length, "std": 2.0}})
    assert_last_bar_matches(out["bbands"]["middle"], expected["middle"])
    assert_last_bar_matches(out["bbands"]["upper"], expected["upper"])
    assert_last_bar_matches(out["bbands"]["lower"], expected["lower"])


def test_bbands_middle_equals_rolling_sma_on_real_data(
    eurusd_h1_fixture: dict[str, Any],
) -> None:
    bars = eurusd_h1_fixture["bars"]
    df = bars_to_df(bars)
    expected = ref_sma(df["close"], length=20)
    out = post(bars, {"bbands": True})
    assert_last_bar_matches(out["bbands"]["middle"], expected)


def test_bbands_std_changes_band_width(eurusd_h1_fixture: dict[str, Any]) -> None:
    """std=1 and std=2 give different bands, each equal to the closed form.

    pandas_ta 0.4.71b0 ignores a `std` keyword; this pins that wickworks
    passes the width through."""
    bars = eurusd_h1_fixture["bars"]
    close = bars_to_df(bars)["close"]
    out = post(
        bars,
        {
            "one": {"type": "bbands", "length": 20, "std": 1.0},
            "two": {"type": "bbands", "length": 20, "std": 2.0},
        },
    )
    for name, std in (("one", 1.0), ("two", 2.0)):
        expected = ref_bbands(close, length=20, std=std)
        for key in ("upper", "middle", "lower"):
            assert_last_bar_matches(out[name][key], expected[key])
    width_one = out["one"]["upper"][-1] - out["one"]["lower"][-1]
    width_two = out["two"]["upper"][-1] - out["two"]["lower"][-1]
    assert width_two == pytest.approx(2 * width_one, rel=1e-9)


def _ref_squeeze_on(df: Any, bb_std: float, length: int = 20, scalar: float = 1.5) -> Any:
    """TTM squeeze 'on': Bollinger (SMA, sample std) inside Keltner (SMA of
    close plus and minus scalar * SMA of true range)."""
    bb = ref_bbands(df["close"], length=length, std=bb_std)
    middle = df["close"].rolling(length).mean()
    band = ref_true_range(df["high"], df["low"], df["close"]).rolling(length).mean() * scalar
    return (bb["lower"] > middle - band) & (bb["upper"] < middle + band)


def test_squeeze_bb_std_changes_flags(eurusd_h1_fixture: dict[str, Any]) -> None:
    """pandas_ta 0.4.71b0 squeeze ignores bb_std; wickworks must not."""
    bars = eurusd_h1_fixture["bars"]
    df = bars_to_df(bars)
    out = post(
        bars,
        {
            "one": {"type": "squeeze", "bbStd": 1.0},
            "two": {"type": "squeeze", "bbStd": 2.0},
        },
    )
    warm = 25
    for name, std in (("one", 1.0), ("two", 2.0)):
        expected = [int(v) for v in _ref_squeeze_on(df, std)]
        assert out[name]["on"][warm:] == expected[warm:]
        for i in range(len(bars)):
            assert out[name]["on"][i] + out[name]["off"][i] + out[name]["no"][i] == 1
    assert out["one"]["on"] != out["two"]["on"]
    assert out["one"]["value"] == out["two"]["value"]


# MQL parity: every bar, against the psyb0t MQL library's Python reference.
_MQL_ATOL = 1e-9


@pytest.mark.parametrize("length,std", [(20, 2.0), (50, 1.5), (2, 0.1)])
def test_bbands_matches_mql_reference(
    eurusd_h1_fixture: dict[str, Any], length: int, std: float
) -> None:
    for name, bars in parity_bar_sets(eurusd_h1_fixture["bars"]):
        expected = ref_bbands(bars_to_df(bars)["close"], length=length, std=std, ddof=0)
        out = post(bars, {"bb": {"type": "bbands", "length": length, "std": std}})["bb"]
        for key in ("upper", "middle", "lower"):
            diff = max_series_diff(out[key], expected[key])
            assert diff <= _MQL_ATOL, f"{name} {key}: {diff}"


def test_bbands_uses_population_deviation() -> None:
    bars = monotone_up_bars(40, start=100.0, step=1.0)
    out = post(bars, {"bb": {"type": "bbands", "length": 4, "std": 1.0}})["bb"]
    # closes 136..139: population std = sqrt(1.25)
    assert out["upper"][-1] - out["middle"][-1] == pytest.approx(1.25**0.5, abs=1e-12)
