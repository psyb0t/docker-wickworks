"""Ichimoku Kinko Hyo: tenkan/kijun/spanA/spanB/chikou."""

from __future__ import annotations

from typing import Any

from _helpers import monotone_up_bars, post  # type: ignore[import-not-found]


def test_ichimoku_ordering_uptrend() -> None:
    """Strong uptrend → tenkan > kijun > spanB (cloud below price)."""
    bars = monotone_up_bars(300, start=100.0, step=1.0)
    out = post(bars, {"ichimoku": True})
    tenkan = out["ichimoku"]["tenkan"][-1]
    kijun = out["ichimoku"]["kijun"][-1]
    span_b = out["ichimoku"]["spanB"][-1]
    assert tenkan > kijun > span_b


def test_ichimoku_subkeys_populated_on_real_data(
    eurusd_h1_fixture: dict[str, Any],
) -> None:
    out = post(eurusd_h1_fixture["bars"], {"ichimoku": True})
    # tenkan/kijun/spanA/spanB always present on a long enough series.
    for key in ("tenkan", "kijun", "spanA", "spanB"):
        assert out["ichimoku"][key][-1] is not None, f"{key} tail is None"


def test_ichimoku_chikou_holds_each_bar_own_close(
    eurusd_h1_fixture: dict[str, Any],
) -> None:
    """chikou[t] is close[t] (null for the first kijun - 1 bars), never a
    later close, so a run on fewer bars gives the same values."""
    bars = eurusd_h1_fixture["bars"]
    kijun = 26
    full = post(bars, {"ichimoku": True})["ichimoku"]["chikou"]
    assert full[: kijun - 1] == [None] * (kijun - 1)
    assert full[kijun - 1 :] == [bar["close"] for bar in bars[kijun - 1 :]]
    cut = len(bars) - 50
    truncated = post(bars[:cut], {"ichimoku": True})["ichimoku"]["chikou"]
    assert truncated == full[:cut]


def test_ichimoku_chikou_warmup_follows_kijun(eurusd_h1_fixture: dict[str, Any]) -> None:
    bars = eurusd_h1_fixture["bars"]
    out = post(bars, {"ichimoku": {"type": "ichimoku", "kijun": 30}})["ichimoku"]["chikou"]
    assert out[28] is None
    assert out[29] == bars[29]["close"]
