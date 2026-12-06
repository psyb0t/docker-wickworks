"""VWAP: typical price weighted by volume, reset at each anchor period, with optional
standard-deviation bands."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import pandas_ta as ta
import pytest
from _helpers import (  # type: ignore[import-not-found]
    calendar_bars,
    client,
    flat_bars,
    max_series_diff,
    post,
    ref_vwap_bands,
)

from wickworks.common import parse_duration

# Hourly bars from Wednesday 2021-01-27 00:00 UTC across two month ends and nine weeks.
_CALENDAR_START = 1_611_705_600
_MQL_ATOL = 1e-9


def test_vwap_flat_equals_price() -> None:
    out = post(flat_bars(200, price=123.45), {"vwap": True})
    tail = [v for v in out["vwap"][-20:] if v is not None]
    assert tail, "VWAP tail is all None"
    for v in tail:
        assert v == pytest.approx(123.45, abs=1e-6)


def test_vwap_finite_on_real_data(eurusd_h1_fixture: dict[str, Any]) -> None:
    """Smoke check — non-None tail, within plausible FX price band."""
    out = post(eurusd_h1_fixture["bars"], {"vwap": True})
    tail = out["vwap"][-1]
    assert tail is not None
    assert 0.5 < tail < 2.0, f"VWAP {tail} outside plausible EURUSD range"


def test_vwap_without_bands_stays_a_plain_series(eurusd_h1_fixture: dict[str, Any]) -> None:
    out = post(eurusd_h1_fixture["bars"], {"vwap": True})["vwap"]
    assert isinstance(out, list)


def _assert_bands_match(out: dict[str, Any], expected: dict[str, Any], ks: list[float]) -> float:
    worst = max_series_diff(out["vwap"], expected["vwap"])
    worst = max(worst, max_series_diff(out["stdDev"], expected["stdDev"]))
    assert [band["multiplier"] for band in out["bands"]] == ks
    for band in out["bands"]:
        upper, lower = expected["bands"][band["multiplier"]]
        worst = max(worst, max_series_diff(band["upper"], upper))
        worst = max(worst, max_series_diff(band["lower"], lower))
    return worst


@pytest.mark.parametrize("anchor", ["D", "W", "M"])
@pytest.mark.parametrize("offset", [0, "-5h", 7200])
@pytest.mark.parametrize("seed", [3, 7])
def test_vwap_bands_match_closed_form_across_calendar_boundaries(
    anchor: str, offset: Any, seed: int
) -> None:
    bars = calendar_bars(1500, seed, _CALENDAR_START)
    ks = [1.0, 2.0, 0.5]
    spec = {"type": "vwap", "anchor": anchor, "sessionOffset": offset, "bands": ks}
    out = post(bars, {"vw": spec})["vw"]
    expected = ref_vwap_bands(bars, anchor, parse_duration(offset), tuple(ks))
    assert _assert_bands_match(out, expected, ks) <= _MQL_ATOL
    # Zero-volume period openings stay null on every output.
    zero = [i for i, b in enumerate(bars) if np.isnan(expected["vwap"][i])]
    assert zero
    for i in zero:
        assert out["vwap"][i] is None and out["stdDev"][i] is None
        assert all(band["upper"][i] is None for band in out["bands"])


@pytest.mark.parametrize("anchor", ["D", "W", "M"])
def test_vwap_bands_match_mql_generator(anchor: str, eurusd_h1_fixture: dict[str, Any]) -> None:
    """Bar for bar against pandas-ta's vwap(bands=[1.0, 2.0]), which the psyb0t MQL
    fixture generator (generate_ta.py vwap_lower / vwap_upper) uses as ground truth."""
    for bars in (calendar_bars(1500, 11, _CALENDAR_START), eurusd_h1_fixture["bars"]):
        index = pd.to_datetime([b["time"] for b in bars], unit="s")
        frame = pd.DataFrame(bars).set_index(index)
        reference = ta.vwap(
            frame["high"],
            frame["low"],
            frame["close"],
            frame["volume"],
            anchor=anchor,
            bands=[1.0, 2.0],
        )
        out = post(bars, {"vw": {"type": "vwap", "anchor": anchor, "bands": [1, 2]}})["vw"]
        assert max_series_diff(out["vwap"], reference.iloc[:, 0]) <= _MQL_ATOL
        for band, k in zip(out["bands"], (1.0, 2.0)):
            assert max_series_diff(band["lower"], reference[f"VWAP_{anchor}_L_{k}"]) <= _MQL_ATOL
            assert max_series_diff(band["upper"], reference[f"VWAP_{anchor}_U_{k}"]) <= _MQL_ATOL


def test_vwap_bands_line_equals_plain_vwap(eurusd_h1_fixture: dict[str, Any]) -> None:
    bars = eurusd_h1_fixture["bars"]
    out = post(
        bars,
        {
            "plain": {"type": "vwap", "sessionOffset": "-5h"},
            "banded": {"type": "vwap", "sessionOffset": "-5h", "bands": [2]},
        },
    )
    assert out["banded"]["vwap"] == out["plain"]
    assert out["banded"]["bands"][0]["multiplier"] == 2.0


@pytest.mark.parametrize(
    "bands",
    [[], [0], [-1], [11], [1, 2, 3, 4, 5, 6], ["1"], [True], 2, None, "true"],
)
def test_vwap_bands_are_validated(bars_500: list[dict[str, Any]], bands: Any) -> None:
    response = client.post(
        "/", json={"bars": bars_500, "indicators": {"vw": {"type": "vwap", "bands": bands}}}
    )
    assert response.status_code in (400, 422), response.text
    if response.status_code == 400:
        assert "vw" in response.json()["detail"] and "bands" in response.json()["detail"]


def test_vwap_bands_true_uses_mql_default_widths(eurusd_h1_fixture: dict[str, Any]) -> None:
    """`true` is the MQL catalog's two default widths, 1.0 and 2.0; `false` is off."""
    bars = eurusd_h1_fixture["bars"]
    out = post(
        bars,
        {
            "on": {"type": "vwap", "bands": True},
            "listed": {"type": "vwap", "bands": [1, 2]},
            "off": {"type": "vwap", "bands": False},
            "plain": {"type": "vwap"},
        },
    )
    assert out["on"] == out["listed"]
    assert [band["multiplier"] for band in out["on"]["bands"]] == [1.0, 2.0]
    assert out["off"] == out["plain"]
    assert isinstance(out["off"], list)
