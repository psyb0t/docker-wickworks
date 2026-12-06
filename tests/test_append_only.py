"""Append-only stability — for causal indicators, bar i's value must not change
when more bars are appended after it.

Catches accidental future-leaks (e.g. accidentally using bars[i+1] in i's
calculation) and recompute-on-windowed-input bugs.
"""

from __future__ import annotations

from typing import Any

import pytest
from _helpers import post, random_walk_bars  # type: ignore[import-not-found]

# Causal series indicators that should be append-stable.
_CAUSAL_SERIES = ["rsi", "atr", "ema21", "sma20", "willr", "cci", "roc", "mom"]


@pytest.mark.parametrize("indicator", _CAUSAL_SERIES)
def test_series_is_append_stable(eurusd_h1_fixture: dict[str, Any], indicator: str) -> None:
    """Value at bar i computed on bars[:N] must equal value at bar i on bars[:N+k]."""
    bars = eurusd_h1_fixture["bars"]
    n = len(bars)
    cut = n - 50

    indicators: dict[str, Any] = {
        "rsi": True,
        "atr": True,
        "ema21": {"type": "ema", "length": 21},
        "sma20": {"type": "sma", "length": 20},
        "willr": True,
        "cci": True,
        "roc": True,
        "mom": True,
    }

    full = post(bars, {indicator: indicators[indicator]})[indicator]
    truncated = post(bars[:cut], {indicator: indicators[indicator]})[indicator]

    # Compare last bar of the truncated run against the corresponding bar in full.
    assert truncated[-1] is not None, f"{indicator} tail of truncated run is None"
    assert full[cut - 1] is not None, f"{indicator} bar {cut - 1} of full run is None"

    a, b = truncated[-1], full[cut - 1]
    assert abs(a - b) <= 1e-6 + 1e-5 * abs(
        b
    ), f"{indicator} append-leak: truncated={a} full[{cut - 1}]={b} diff={a - b}"


def test_macd_line_is_append_stable(eurusd_h1_fixture: dict[str, Any]) -> None:
    """MACD line is causal — bar N-50 must match between full and truncated runs."""
    bars = eurusd_h1_fixture["bars"]
    cut = len(bars) - 50

    full = post(bars, {"macd": True})["macd"]["macd"]
    truncated = post(bars[:cut], {"macd": True})["macd"]["macd"]

    a, b = truncated[-1], full[cut - 1]
    assert a is not None and b is not None
    assert abs(a - b) <= 1e-6 + 1e-5 * abs(b)


# -----------------------------------------------------------------------------
# Point-in-time structure contract. A backtest may run once on the full
# history and keep, at each bar t, the objects with confirmedAt <= time[t].
# That is only lookahead-free when a run on bars[0..t] reports exactly those
# objects, identically, and later runs only fill in state fields with the bar
# where the state changed.
# -----------------------------------------------------------------------------

_LIQUIDITY_SWING_LENGTH = 10
_STRUCTURE_REQUEST: dict[str, Any] = {
    "orderBlocks": {"history": True},
    "fvg": {"history": True},
    "bosChoch": {"history": True},
    "swingLevels": {"history": True},
    "liquidity": {"swingLength": _LIQUIDITY_SWING_LENGTH},
    "retracements": True,
}
# Identity per output: these never change once the object is reported.
_IDENTITY = {
    "orderBlocks": ("originAt", "confirmedAt", "type", "top", "bottom", "candleIdx"),
    "fvg": ("originAt", "confirmedAt", "type", "top", "bottom", "candleIdx"),
    "bosChoch": ("originAt", "confirmedAt", "brokenAt", "event", "direction", "level"),
    "swingLevels": ("originAt", "confirmedAt", "type", "level"),
    "liquidity": ("originAt", "confirmedAt", "idx", "Liquidity", "Level"),
}
# State fields holding the time at which the state changed (null until then).
_STATE_TIMES = {
    "orderBlocks": ("mitigatedWickAt", "mitigatedCloseAt"),
    "fvg": ("mitigatedAt",),
    "bosChoch": (),
    "swingLevels": (),
    "liquidity": (),
}


def _identity(output: str, item: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(item[field] for field in _IDENTITY[output])


def _index(output: str, items: list[dict[str, Any]]) -> dict[tuple[Any, ...], dict[str, Any]]:
    index = {_identity(output, item): item for item in items}
    assert len(index) == len(items), f"{output}: duplicate objects"
    return index


def _check_later_run(
    output: str,
    earlier: dict[tuple[Any, ...], dict[str, Any]],
    later: dict[tuple[Any, ...], dict[str, Any]],
    earlier_time: int,
    earlier_last_idx: int,
    times: list[int],
) -> None:
    """Every object of the earlier run survives with its identity, and any
    state that appears later carries a bar after the earlier run's end."""
    for key, old in earlier.items():
        assert key in later, f"{output}: {old} reported at {earlier_time} then removed"
        new = later[key]
        for field in _STATE_TIMES[output]:
            if old[field] is not None:
                assert new[field] == old[field], f"{output}: {field} rewritten {old} -> {new}"
            elif new[field] is not None:
                assert new[field] > earlier_time, f"{output}: {field} back-dated {old} -> {new}"
        if output == "orderBlocks":
            assert new["touchEvents"][: len(old["touchEvents"])] == old["touchEvents"]
            fresh = new["touchEvents"][len(old["touchEvents"]) :]
            assert all(old["candleIdx"] + off > earlier_last_idx for off in fresh)
        if output == "liquidity":
            if old["Swept"] is not None:
                assert new["Swept"] == old["Swept"], f"liquidity Swept rewritten {old} -> {new}"
            elif new["Swept"] is not None:
                assert new["Swept"] > earlier_last_idx, f"liquidity Swept back-dated {new}"
            assert new["End"] >= old["End"]
            if new["End"] != old["End"]:
                joined_at = new["End"] + _LIQUIDITY_SWING_LENGTH
                assert joined_at > earlier_last_idx, f"liquidity End back-dated {old} -> {new}"


def _assert_point_in_time(bars: list[dict[str, Any]], step: int) -> None:
    times = [bar["time"] for bar in bars]
    full = post(bars, _STRUCTURE_REQUEST)
    full_index = {output: _index(output, full[output]) for output in _IDENTITY}
    for output, items in full_index.items():
        for item in items.values():
            assert item["originAt"] <= item["confirmedAt"] <= item["observedAsOf"]
            for field in _STATE_TIMES[output]:
                assert item[field] is None or item[field] > item["confirmedAt"]

    previous: tuple[int, int, dict[str, Any]] | None = None
    for end in range(60, len(bars), step):
        prefix = post(bars[:end], _STRUCTURE_REQUEST)
        last_idx, last_time = end - 1, times[end - 1]
        prefix_index = {output: _index(output, prefix[output]) for output in _IDENTITY}
        for output, full_items in full_index.items():
            known = {key for key, item in full_items.items() if item["confirmedAt"] <= last_time}
            missing = known - set(prefix_index[output])
            assert not missing, f"{output}: confirmed by {last_time} but absent: {missing}"
            _check_later_run(output, prefix_index[output], full_items, last_time, last_idx, times)
            if previous is not None:
                prev_idx, prev_time, prev_index = previous
                _check_later_run(
                    output, prev_index[output], prefix_index[output], prev_time, prev_idx, times
                )
        assert prefix["retracements"] == full["retracements"][:end]
        previous = (last_idx, last_time, prefix_index)


@pytest.mark.parametrize("seed", [3, 7, 11])
def test_structure_outputs_are_point_in_time_on_synthetic_bars(seed: int) -> None:
    _assert_point_in_time(random_walk_bars(320, seed), step=3)


def test_structure_outputs_are_point_in_time_on_real_data(
    eurusd_h1_fixture: dict[str, Any],
) -> None:
    _assert_point_in_time(eurusd_h1_fixture["bars"], step=2)


def test_structure_replay_sees_objects_of_every_kind() -> None:
    """Guard against the contract passing vacuously on empty outputs."""
    out = post(random_walk_bars(320, 7), _STRUCTURE_REQUEST)
    for output in _IDENTITY:
        assert out[output], f"{output} is empty on the replay fixture"


def test_vwap_bands_are_append_stable(eurusd_h1_fixture: dict[str, Any]) -> None:
    """Every bar of a run on bars[0..t] equals the same bar of the full run."""
    bars = eurusd_h1_fixture["bars"]
    spec = {"vw": {"type": "vwap", "anchor": "W", "sessionOffset": "-5h", "bands": [1, 2.5]}}
    full = post(bars, spec)["vw"]
    for end in range(60, len(bars), 37):
        prefix = post(bars[:end], spec)["vw"]
        assert prefix["vwap"] == full["vwap"][:end]
        assert prefix["stdDev"] == full["stdDev"][:end]
        for got, want in zip(prefix["bands"], full["bands"]):
            assert got["upper"] == want["upper"][:end]
            assert got["lower"] == want["lower"][:end]
