"""Supertrend with TradingView rules: direction +1/-1 and the active band."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from _helpers import (  # type: ignore[import-not-found]
    bars_to_df,
    max_series_diff,
    monotone_down_bars,
    monotone_up_bars,
    parity_bar_sets,
    post,
    ref_supertrend,
)


def test_supertrend_direction_uptrend() -> None:
    bars = monotone_up_bars(200, start=100.0, step=1.0)
    out = post(bars, {"supertrend": True})
    assert out["supertrend"]["direction"][-1] == 1
    assert out["supertrend"]["long"][-1] is not None
    assert out["supertrend"]["short"][-1] is None


def test_supertrend_direction_downtrend() -> None:
    bars = monotone_down_bars(200, start=200.0, step=1.0)
    out = post(bars, {"supertrend": True})
    assert out["supertrend"]["direction"][-1] == -1
    assert out["supertrend"]["short"][-1] is not None
    assert out["supertrend"]["long"][-1] is None


def test_supertrend_finite_on_real_data(eurusd_h1_fixture: dict[str, Any]) -> None:
    """Wiring smoke — exactly one of long/short is populated per bar where direction is set."""
    out = post(eurusd_h1_fixture["bars"], {"supertrend": True})
    direction = out["supertrend"]["direction"][-1]
    assert direction in (-1, 1)
    long_v = out["supertrend"]["long"][-1]
    short_v = out["supertrend"]["short"][-1]
    assert (long_v is None) != (short_v is None), "exactly one side must be populated"


# MQL parity: every bar, against the psyb0t MQL library's Python reference.
_MQL_ATOL = 1e-9


@pytest.mark.parametrize(
    "spec,args",
    [
        ({}, (10, 3.0)),
        ({"length": 7, "multiplier": 3.0}, (7, 3.0)),
        ({"length": 10, "multiplier": 2.0}, (10, 2.0)),
        ({"length": 1, "multiplier": 0.1}, (1, 0.1)),
    ],
)
def test_supertrend_matches_mql_reference(
    eurusd_h1_fixture: dict[str, Any], spec: dict[str, Any], args: tuple[int, float]
) -> None:
    for name, bars in parity_bar_sets(eurusd_h1_fixture["bars"]):
        df = bars_to_df(bars)
        expected = ref_supertrend(df["high"], df["low"], df["close"], *args)
        out = post(bars, {"st": {"type": "supertrend", **spec}})["st"]
        assert max_series_diff(out["long"], expected["up"]) <= _MQL_ATOL, name
        assert max_series_diff(out["short"], expected["down"]) <= _MQL_ATOL, name
        value = np.where(np.isnan(expected["up"]), expected["down"], expected["up"])
        assert max_series_diff(out["value"], value) <= _MQL_ATOL, name
        direction = np.where(
            ~np.isnan(expected["up"]), 1.0, np.where(~np.isnan(expected["down"]), -1.0, np.nan)
        )
        assert max_series_diff(out["direction"], direction) == 0.0, name
