"""ATR / NATR — Wilder-smoothed average true range."""

from __future__ import annotations

from typing import Any

import pytest
from _helpers import (  # type: ignore[import-not-found]
    assert_last_bar_matches,
    bars_to_df,
    flat_bars,
    post,
    ref_atr,
)


def test_atr_flat_is_zero() -> None:
    out = post(flat_bars(200), {"atr": True})
    assert out["atr"][-1] == pytest.approx(0.0, abs=1e-9)


def test_natr_flat_is_zero() -> None:
    out = post(flat_bars(200), {"natr": True})
    assert out["natr"][-1] == pytest.approx(0.0, abs=1e-9)


@pytest.mark.parametrize("length", [7, 14, 28])
def test_atr_matches_closed_form_on_real_data(
    eurusd_h1_fixture: dict[str, Any], length: int
) -> None:
    bars = eurusd_h1_fixture["bars"]
    df = bars_to_df(bars)
    expected = ref_atr(df["high"], df["low"], df["close"], length=length)

    out = post(bars, {"atr": {"type": "atr", "length": length}})
    assert_last_bar_matches(out["atr"], expected)


@pytest.mark.parametrize("length", [7, 14, 28])
def test_natr_equals_wilder_atr_over_close_pct(
    eurusd_h1_fixture: dict[str, Any], length: int
) -> None:
    """NATR = 100 * ATR / close, with the same Wilder smoothing as atr.

    pandas_ta natr smooths with an EMA; wickworks computes it from its own
    atr so the two outputs agree.
    """
    bars = eurusd_h1_fixture["bars"]
    df = bars_to_df(bars)
    expected = 100 * ref_atr(df["high"], df["low"], df["close"], length=length) / df["close"]

    spec = {"type": "natr", "length": length}
    out = post(bars, {"natr": spec, "atr": {"type": "atr", "length": length}})
    assert_last_bar_matches(out["natr"], expected)
    for natr, atr, close in zip(out["natr"], out["atr"], df["close"]):
        assert (natr is None) == (atr is None)
        if natr is not None:
            assert natr == pytest.approx(100 * atr / close, rel=1e-12)
