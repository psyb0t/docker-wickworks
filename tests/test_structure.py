"""Causal SMC structure (src/wickworks/structure.py).

The point-in-time contract over whole requests lives in test_append_only.py.
These tests pin the individual rules and the deliberate differences from the
upstream library, which test_smc_fast_parity.py keeps pinned for smc_fast.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import pytest
from _helpers import random_walk_bars  # type: ignore[import-not-found]

from wickworks import smc_fast, structure


def _frame(bars: list[dict[str, Any]]) -> pd.DataFrame:
    return pd.DataFrame(bars)


def _arrays(df: pd.DataFrame) -> tuple[np.ndarray, ...]:
    return tuple(df[c].to_numpy(dtype=float) for c in ("open", "high", "low", "close"))


@pytest.mark.parametrize("seed", [3, 7, 11])
def test_swings_keep_upstream_swings_and_never_delete(seed: int) -> None:
    """Every upstream swing (minus its forced first and last bar) is reported.
    The extra swings are ones upstream deleted after a stronger swing of the
    same type appeared; here they stay, and each is beaten by the next one."""
    df = _frame(random_walk_bars(400, seed))
    _open, high, low, _close = _arrays(df)
    length = 10
    swings, _changes = structure.detect_swings(high, low, length)
    upstream = smc_fast.fast_swing_highs_lows(df, swing_length=length)["HighLow"].to_numpy()
    upstream_idx = {i for i in np.flatnonzero(~np.isnan(upstream)) if 0 < i < len(df) - 1}

    ours = {swing.idx for swing in swings}
    assert upstream_idx <= ours
    assert 0 not in ours and len(df) - 1 not in ours
    for swing in swings:
        assert swing.confirmed == swing.idx + length
    for before, after in zip(swings, swings[1:]):
        if before.kind == after.kind:
            if after.kind == 1:
                assert after.level > before.level
            else:
                assert after.level < before.level


def _ob_scenario() -> pd.DataFrame:
    """Swing high at bar 3 (length 2), broken by the close of bar 7; the
    block is bar 5. Bar 9 trades below it, bar 11 reclaims its top."""
    rows = [
        (10, 9, 9.5),
        (10, 9, 9.5),
        (10, 9, 9.5),
        (12, 11, 11.5),
        (11, 9.8, 10),
        (10.5, 8, 8.5),
        (11, 9, 10.8),
        (12.5, 10.5, 12.4),
        (12, 10, 11),
        (9, 7.5, 7.8),
        (12, 7.6, 11.9),
        (13, 11, 12.9),
    ] + [(13, 12, 12.5)] * 6
    close = [r[2] for r in rows]
    open_ = [close[0]] + close[:-1]
    return pd.DataFrame(
        {
            "open": open_,
            "high": [max(r[0], o) for r, o in zip(rows, open_)],
            "low": [min(r[1], o) for r, o in zip(rows, open_)],
            "close": close,
            "volume": 100.0,
        }
    )


def _bullish_block(df: pd.DataFrame) -> structure.OrderBlock:
    open_, high, low, close = _arrays(df)
    _swings, changes = structure.detect_swings(high, low, 2)
    blocks = structure.detect_order_blocks(open_, high, low, close, changes)
    return next(block for block in blocks if block.kind == 1)


def test_order_block_survives_reclaim_and_mitigates_on_breaking_bar() -> None:
    df = _ob_scenario()
    block = _bullish_block(df)
    assert (block.idx, block.confirmed) == (5, 7)
    assert block.mitigated_wick == 9
    assert block.mitigated_close == 9

    # Upstream deletes the reclaimed block and stamps bullish mitigation one
    # bar early; both are the bugs this module removes.
    upstream = smc_fast.fast_ob(df, smc_fast.fast_swing_highs_lows(df, swing_length=2))
    assert upstream["OB"].iloc[5] != 1


def test_bearish_order_block_mitigates_on_breaking_bar() -> None:
    df = _ob_scenario()
    mirrored = pd.DataFrame(
        {
            "open": 30 - df["open"],
            "high": 30 - df["low"],
            "low": 30 - df["high"],
            "close": 30 - df["close"],
            "volume": df["volume"],
        }
    )
    open_, high, low, close = _arrays(mirrored)
    _swings, changes = structure.detect_swings(high, low, 2)
    blocks = structure.detect_order_blocks(open_, high, low, close, changes)
    block = next(block for block in blocks if block.kind == -1 and block.idx == 5)
    assert block.confirmed == 7
    assert block.mitigated_wick == 9
    assert block.mitigated_close == 9


@pytest.mark.parametrize("seed", [3, 7, 11])
def test_breaks_wait_for_the_pattern_and_the_break(seed: int) -> None:
    df = _frame(random_walk_bars(600, seed))
    _open, high, low, close = _arrays(df)
    swings, changes = structure.detect_swings(high, low, 15)
    breaks = structure.detect_breaks(close, changes)
    assert breaks
    for event in breaks:
        assert event.idx + 2 <= event.broken <= event.confirmed
        later = [s for s in swings if s.idx > event.idx and s.confirmed <= event.confirmed]
        assert len(later) >= 2, "pattern needs two confirmed swings after the broken one"
        crossed = (
            close[event.broken] > event.level
            if event.direction == 1
            else close[event.broken] < event.level
        )
        assert crossed


def test_liquidity_swept_is_null_or_a_later_bar() -> None:
    df = _frame(random_walk_bars(800, 7))
    clusters = structure.liquidity(df, 10, 0.05)
    assert clusters
    high = df["high"].to_numpy()
    low = df["low"].to_numpy()
    for cluster in clusters:
        level = high[cluster.idx] if cluster.kind == 1 else low[cluster.idx]
        assert cluster.level == level
        assert cluster.idx < cluster.end
        assert cluster.swept is None or cluster.swept > cluster.idx


def test_liquidity_band_uses_trailing_window_not_request_range() -> None:
    """The band is rangePercent times the high-low range of the
    _LIQUIDITY_RANGE_BARS bars ending where the first swing is confirmed,
    so bars far earlier in the request do not change it."""
    df = _frame(random_walk_bars(1500, 3))
    high = df["high"].to_numpy()
    low = df["low"].to_numpy()
    window = structure._LIQUIDITY_RANGE_BARS
    range_percent = 0.03
    swings, _changes = structure.detect_swings(high, low, 10)
    confirmed = {swing.idx: swing.confirmed for swing in swings}
    clusters = structure.liquidity(df, 10, range_percent)
    assert any(c.idx > window for c in clusters)
    for cluster in clusters:
        end = confirmed[cluster.idx]
        start = max(0, end - window + 1)
        band = range_percent * (high[start : end + 1].max() - low[start : end + 1].min())
        member = high[cluster.end] if cluster.kind == 1 else low[cluster.end]
        assert abs(member - cluster.level) <= band
        edge = cluster.level + band if cluster.kind == 1 else cluster.level - band
        prices = high if cluster.kind == 1 else low
        stop = cluster.swept if cluster.swept is not None else len(df)
        before = prices[cluster.idx + 1 : stop]
        assert ((before < edge) if cluster.kind == 1 else (before > edge)).all()
        if cluster.swept is not None:
            hit = prices[cluster.swept]
            assert hit >= edge if cluster.kind == 1 else hit <= edge


def test_retracements_start_flat_until_a_leg_is_confirmed() -> None:
    df = _frame(random_walk_bars(300, 11))
    out = structure.retracements(df, 10)
    _swings, changes = structure.detect_swings(
        df["high"].to_numpy(dtype=float), df["low"].to_numpy(dtype=float), 10
    )
    first_leg = next(change.bar for change in changes if len(change.tail) >= 2)
    assert (out["Direction"].iloc[:first_leg] == 0).all()
    assert (out["Direction"].iloc[first_leg:] != 0).all()
    assert (out["DeepestRetracement%"] >= 0).all()
