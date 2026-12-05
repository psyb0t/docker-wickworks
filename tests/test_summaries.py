"""Summary projections — momentum, volume, position, slope, levels, recentRange, price.

Per-field math/golden coverage lives in test_smc_analyze.py. This file verifies
the projections survive end-to-end against the real EURUSD fixture (no NaN
explosions, dict shape, scalar price).
"""

from __future__ import annotations

from typing import Any

import pytest
from _helpers import post  # type: ignore[import-not-found]

_SUMMARY_INDICATORS = [
    "momentum",
    "volume",
    "position",
    "slope",
    "levels",
    "recentRange",
]


@pytest.fixture(scope="module")
def summary_response(eurusd_h1_fixture: dict[str, Any]) -> dict[str, Any]:
    return post(
        eurusd_h1_fixture["bars"],
        {ind: True for ind in _SUMMARY_INDICATORS + ["price"]},
    )


@pytest.mark.parametrize("indicator", _SUMMARY_INDICATORS)
def test_summary_is_non_empty_dict(summary_response: dict[str, Any], indicator: str) -> None:
    val = summary_response[indicator]
    assert isinstance(val, dict)
    assert val, f"{indicator} returned empty dict on real data"


def test_price_is_scalar_float(summary_response: dict[str, Any]) -> None:
    assert isinstance(summary_response["price"], float)


def test_summary_vwap_defaults_to_utc_day(eurusd_h1_fixture: dict[str, Any]) -> None:
    bars = eurusd_h1_fixture["bars"]
    out = post(
        bars,
        {
            "levels": True,
            "explicit": {"type": "levels", "vwapAnchor": "D", "vwapSessionOffset": 0},
            "vwap": True,
        },
    )
    assert out["levels"]["vwap"] == out["explicit"]["vwap"]
    assert out["levels"]["vwap"] == pytest.approx(out["vwap"][-1], abs=1e-6)


@pytest.mark.parametrize("anchor,offset", [("D", "-5h"), ("W", 0), ("D", 7200)])
def test_summary_vwap_honors_anchor_and_session_offset(
    eurusd_h1_fixture: dict[str, Any], anchor: str, offset: Any
) -> None:
    bars = eurusd_h1_fixture["bars"]
    params = {"vwapAnchor": anchor, "vwapSessionOffset": offset}
    out = post(
        bars,
        {
            "vwap": {"type": "vwap", "anchor": anchor, "sessionOffset": offset},
            "levels": {"type": "levels", **params},
            "position": {"type": "position", **params},
            "slope": {"type": "slope", **params},
            "price": True,
        },
    )
    series = out["vwap"]
    assert out["levels"]["vwap"] == pytest.approx(series[-1], abs=1e-6)
    assert out["position"]["vwap"] == ("above" if out["price"] > series[-1] else "below")
    expected_slope = "up" if series[-1] > series[-11] else "down"
    assert out["slope"]["vwap"] == expected_slope


def test_summary_vwap_offset_changes_value(eurusd_h1_fixture: dict[str, Any]) -> None:
    bars = eurusd_h1_fixture["bars"]
    out = post(bars, {"levels": True, "ny": {"type": "levels", "vwapSessionOffset": "-5h"}})
    assert out["ny"]["vwap"] != out["levels"]["vwap"]
