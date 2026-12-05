"""Parabolic SAR with TradingView rules: long band on uptrend, short on downtrend."""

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
    ref_psar,
)


def test_psar_uptrend_long_populated() -> None:
    out = post(monotone_up_bars(200), {"psar": True})
    assert out["psar"]["long"][-1] is not None
    assert out["psar"]["short"][-1] is None


def test_psar_downtrend_short_populated() -> None:
    out = post(monotone_down_bars(200), {"psar": True})
    assert out["psar"]["short"][-1] is not None
    assert out["psar"]["long"][-1] is None


def test_psar_exclusive_sides_on_real_data(
    eurusd_h1_fixture: dict[str, Any],
) -> None:
    """At any bar, at most one of long/short carries a value (mutually exclusive sides)."""
    out = post(eurusd_h1_fixture["bars"], {"psar": True})
    longs = out["psar"]["long"]
    shorts = out["psar"]["short"]
    for lo, sh in zip(longs, shorts):
        assert not (
            lo is not None and sh is not None
        ), "PSAR long/short must not both be populated on same bar"


# MQL parity: every bar, against the psyb0t MQL library's Python reference.
_MQL_ATOL = 1e-9


@pytest.mark.parametrize(
    "spec,args",
    [
        ({}, (0.02, 0.2)),
        ({"af": 0.01, "max": 0.1}, (0.01, 0.1)),
        ({"step": 0.2, "maxAf": 0.2}, (0.2, 0.2)),
        ({"af": 0.001, "max": 0.001}, (0.001, 0.001)),
    ],
)
def test_psar_matches_mql_reference(
    eurusd_h1_fixture: dict[str, Any], spec: dict[str, Any], args: tuple[float, float]
) -> None:
    for name, bars in parity_bar_sets(eurusd_h1_fixture["bars"]):
        df = bars_to_df(bars)
        expected = ref_psar(df["high"], df["low"], df["close"], *args)
        out = post(bars, {"sar": {"type": "psar", **spec}})["sar"]
        assert max_series_diff(out["long"], expected["long"]) <= _MQL_ATOL, name
        assert max_series_diff(out["short"], expected["short"]) <= _MQL_ATOL, name
        side = np.where(~np.isnan(expected["long"]), 1, -1)
        # Bar 1 starts on the close direction and can reverse on the same bar.
        start = 1 if df["close"].iloc[1] - df["close"].iloc[0] > 1e-10 else -1
        flips = [0.0, float(side[1] != start)]
        flips += [float(side[i] != side[i - 1]) for i in range(2, len(side))]
        assert out["reversal"] == flips, name
        step, maximum = args
        assert all(step - 1e-15 <= af <= maximum + 1e-15 for af in out["af"]), name
