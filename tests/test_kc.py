"""Keltner Channels: EMA centerline with Wilder ATR rails."""

from __future__ import annotations

from typing import Any

import pytest
from _helpers import (  # type: ignore[import-not-found]
    bars_to_df,
    max_series_diff,
    monotone_up_bars,
    parity_bar_sets,
    post,
    ref_keltner,
)


def test_kc_symmetric_around_middle() -> None:
    bars = monotone_up_bars(200, start=100.0, step=0.5)
    out = post(bars, {"kc": True})
    upper = out["kc"]["upper"][-1]
    middle = out["kc"]["middle"][-1]
    lower = out["kc"]["lower"][-1]
    assert upper - middle == pytest.approx(middle - lower, rel=1e-6, abs=1e-6)
    assert upper > middle > lower


def test_kc_finite_on_real_data(eurusd_h1_fixture: dict[str, Any]) -> None:
    """Wiring smoke — all three rails populated, ordered, on real FX data."""
    out = post(eurusd_h1_fixture["bars"], {"kc": True})
    upper = out["kc"]["upper"][-1]
    middle = out["kc"]["middle"][-1]
    lower = out["kc"]["lower"][-1]
    assert upper is not None and middle is not None and lower is not None
    assert upper > middle > lower


# MQL parity: every bar, against the psyb0t MQL library's Python reference.
_MQL_ATOL = 1e-9


@pytest.mark.parametrize(
    "spec,args",
    [
        ({}, (20, 2.0, 10)),
        ({"length": 20, "scalar": 2.0, "atrLength": 10}, (20, 2.0, 10)),
        ({"length": 10, "scalar": 1.5, "atr_length": 5}, (10, 1.5, 5)),
        ({"length": 20, "scalar": 1.0, "atrLength": 20}, (20, 1.0, 20)),
        ({"length": 1, "scalar": 0.1, "atrLength": 1}, (1, 0.1, 1)),
    ],
)
def test_kc_matches_mql_reference(
    eurusd_h1_fixture: dict[str, Any], spec: dict[str, Any], args: tuple[int, float, int]
) -> None:
    for name, bars in parity_bar_sets(eurusd_h1_fixture["bars"]):
        df = bars_to_df(bars)
        expected = ref_keltner(df["high"], df["low"], df["close"], *args)
        out = post(bars, {"kc": {"type": "kc", **spec}})["kc"]
        for key in ("upper", "middle", "lower"):
            diff = max_series_diff(out[key], expected[key])
            assert diff <= _MQL_ATOL, f"{name} {key}: {diff}"


def test_kc_atr_length_changes_bands(eurusd_h1_fixture: dict[str, Any]) -> None:
    bars = eurusd_h1_fixture["bars"]
    out = post(
        bars,
        {"a": {"type": "kc", "atrLength": 5}, "b": {"type": "kc", "atrLength": 30}},
    )
    assert out["a"]["middle"] == out["b"]["middle"]
    assert out["a"]["upper"][-1] != out["b"]["upper"][-1]
