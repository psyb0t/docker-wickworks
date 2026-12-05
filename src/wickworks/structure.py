"""Point-in-time Smart Money Concepts structure.

The `smartmoneyconcepts` library (and its port in `smc_fast.py`) labels
structure on the whole series at once. Several of its steps use bars that come
after the bar they label: swing de-duplication deletes a swing once a stronger
one appears, the first and last bars get forced swings, BOS/CHoCH events are
stamped with the breaking bar although the pattern needs a swing that is only
confirmed later, an order block that is broken and reclaimed is deleted, and
the liquidity band is a fraction of the range of every submitted bar.

This module keeps the library's definitions but decides every object from the
bars up to its confirmation bar. Later bars only fill in state fields
(mitigation, sweep, the newest cluster member) with the bar where that state
changed. Running it on bars[0..t] therefore reports exactly the objects of a
full run whose confirmation bar is at or before t. `smc_fast.py` stays a
faithful port of upstream; tests/test_smc_fast_parity.py pins that.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

# Liquidity band: rangePercent times the high-low range of this many bars,
# ending at the bar where the cluster's first swing is confirmed. Upstream
# used the range of every submitted bar, which changed with request length.
_LIQUIDITY_RANGE_BARS = 500


@dataclass(frozen=True)
class Swing:
    idx: int
    kind: int  # 1 swing high, -1 swing low
    level: float
    confirmed: int


@dataclass(frozen=True)
class OrderBlock:
    kind: int  # 1 bullish, -1 bearish
    top: float
    bottom: float
    idx: int
    confirmed: int
    mitigated_wick: int | None
    mitigated_close: int | None


@dataclass(frozen=True)
class FairValueGap:
    kind: int
    top: float
    bottom: float
    idx: int
    confirmed: int
    mitigated: int | None


@dataclass(frozen=True)
class StructureBreak:
    event: str  # "BOS" or "CHoCH"
    direction: int
    level: float
    idx: int  # bar of the broken swing
    broken: int
    confirmed: int


@dataclass(frozen=True)
class Liquidity:
    kind: int
    level: float
    idx: int  # bar of the first swing in the cluster
    confirmed: int  # bar where the second swing was confirmed
    end: int  # bar of the newest swing in the cluster
    swept: int | None


@dataclass(frozen=True)
class Structure:
    swings: list[Swing]
    order_blocks: list[OrderBlock]
    fvgs: list[FairValueGap]
    breaks: list[StructureBreak]


@dataclass(frozen=True)
class _Change:
    """The structural sequence after a swing was confirmed (last four swings)."""

    bar: int
    swing: Swing
    tail: tuple[Swing, ...]


def _first_index(mask: np.ndarray, offset: int) -> int | None:
    if not mask.any():
        return None
    return offset + int(np.argmax(mask))


def detect_swings(
    high: np.ndarray, low: np.ndarray, length: int
) -> tuple[list[Swing], list[_Change]]:
    """Swing highs and lows with causal de-duplication.

    A candidate is the upstream pivot: a high equal to the maximum of the
    highs from `length - 1` bars before to `length` bars after it (lows
    likewise), confirmed `length` bars after the pivot. Candidates are taken
    in confirmation order. A candidate of the same type as the last swing in
    the structure replaces it in the structure only when it is more extreme,
    and is dropped otherwise. A replaced swing stays reported, because it was
    already confirmed. No swings are forced at the first or last bar.

    Returns every reported swing and the structure after each change.
    """
    n = len(high)
    window = length * 2
    roll_high = pd.Series(high).shift(-length).rolling(window).max().to_numpy()
    roll_low = pd.Series(low).shift(-length).rolling(window).min().to_numpy()
    with np.errstate(invalid="ignore"):
        kinds = np.where(high == roll_high, 1, np.where(low == roll_low, -1, 0))

    swings: list[Swing] = []
    changes: list[_Change] = []
    sequence: list[Swing] = []
    for idx in np.flatnonzero(kinds):
        kind = int(kinds[idx])
        level = float(high[idx] if kind == 1 else low[idx])
        confirmed = int(idx) + length
        if confirmed >= n:
            continue
        swing = Swing(int(idx), kind, level, confirmed)
        if sequence and sequence[-1].kind == kind:
            last = sequence[-1].level
            if not (level > last if kind == 1 else level < last):
                continue
            sequence[-1] = swing
        else:
            sequence.append(swing)
        swings.append(swing)
        changes.append(_Change(confirmed, swing, tuple(sequence[-4:])))
    return swings, changes


def _pattern(tail: tuple[Swing, ...]) -> tuple[str, int] | None:
    """Upstream four-swing BOS/CHoCH patterns on the last four structure swings."""
    if len(tail) < 4:
        return None
    s0, s1, s2, s3 = tail
    l0, l1, l2, l3 = s0.level, s1.level, s2.level, s3.level
    if s3.kind == 1:  # low, high, low, high
        if l0 < l2 < l1 < l3:
            return "BOS", 1
        if l3 > l1 > l0 > l2:
            return "CHoCH", 1
    else:  # high, low, high, low
        if l0 > l2 > l1 > l3:
            return "BOS", -1
        if l3 < l1 < l0 < l2:
            return "CHoCH", -1
    return None


def detect_breaks(close: np.ndarray, changes: list[_Change]) -> list[StructureBreak]:
    """BOS/CHoCH events, confirmed when both the pattern and the break are known.

    The pattern is known when its fourth swing is confirmed. The break is the
    first close beyond the level from two bars after the broken swing, as
    upstream. `confirmed` is the later of the two. Upstream lets a later event
    delete an earlier one whose break came at or after its own; here that
    only applies to events not yet confirmed, and confirmed events stay.
    """
    n = len(close)
    change_at = {change.bar: change for change in changes}
    seen: set[int] = set()
    pending: list[tuple[str, int, float, int]] = []
    events: list[StructureBreak] = []

    def crosses(value: float, direction: int, level: float) -> bool:
        return value > level if direction == 1 else value < level

    for bar in range(n):
        batch: list[tuple[str, int, float, int, int]] = []
        still: list[tuple[str, int, float, int]] = []
        for kind, direction, level, idx in pending:
            if crosses(close[bar], direction, level):
                batch.append((kind, direction, level, idx, bar))
            else:
                still.append((kind, direction, level, idx))
        pending = still

        change = change_at.get(bar)
        if change is not None:
            found = _pattern(change.tail)
            if found is not None and change.tail[1].idx not in seen:
                kind, direction = found
                broken_swing = change.tail[1]
                seen.add(broken_swing.idx)
                start = broken_swing.idx + 2
                segment = close[start : bar + 1]
                mask = (
                    segment > broken_swing.level if direction == 1 else segment < broken_swing.level
                )
                broken = _first_index(mask, start)
                if broken is None:
                    pending.append((kind, direction, broken_swing.level, broken_swing.idx))
                else:
                    batch.append((kind, direction, broken_swing.level, broken_swing.idx, broken))

        if not batch:
            continue
        batch.sort(key=lambda item: item[3])
        kept: list[tuple[str, int, float, int, int]] = []
        for item in batch:
            kept = [other for other in kept if other[4] < item[4]]
            kept.append(item)
        newest = max(item[3] for item in kept)
        pending = [item for item in pending if item[3] > newest]
        for kind, direction, level, idx, broken in kept:
            events.append(StructureBreak(kind, direction, level, idx, broken, bar))
    return events


def detect_order_blocks(
    open_: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    changes: list[_Change],
) -> list[OrderBlock]:
    """Order blocks from closes through the last confirmed structure swing.

    Upstream rule: a close above the last swing high marks the bar with the
    lowest low between that swing and the breaking bar as a bullish block
    (mirrored for bearish), once per swing. The swing must be confirmed by
    the breaking bar. Mitigation is the first later bar whose low (bullish)
    or high (bearish) goes past the far edge, or whose candle body does for
    the close variant. A mitigated block stays reported even if price later
    reclaims it.
    """
    n = len(close)
    change_at = {change.bar: change for change in changes}
    body_low = np.minimum(open_, close)
    body_high = np.maximum(open_, close)
    last_high: Swing | None = None
    last_low: Swing | None = None
    used: set[int] = set()
    blocks: list[OrderBlock] = []

    for bar in range(n):
        change = change_at.get(bar)
        if change is not None:
            if change.swing.kind == 1:
                last_high = change.swing
            else:
                last_low = change.swing

        if last_high is not None and last_high.idx not in used and close[bar] > last_high.level:
            used.add(last_high.idx)
            segment = low[last_high.idx + 1 : bar]
            origin = last_high.idx + 1 + int(len(segment) - 1 - np.argmin(segment[::-1]))
            top, bottom = float(high[origin]), float(low[origin])
            blocks.append(
                OrderBlock(
                    1,
                    top,
                    bottom,
                    origin,
                    bar,
                    _first_index(low[bar + 1 :] < bottom, bar + 1),
                    _first_index(body_low[bar + 1 :] < bottom, bar + 1),
                )
            )

        if last_low is not None and last_low.idx not in used and close[bar] < last_low.level:
            used.add(last_low.idx)
            segment = high[last_low.idx + 1 : bar]
            origin = last_low.idx + 1 + int(len(segment) - 1 - np.argmax(segment[::-1]))
            top, bottom = float(high[origin]), float(low[origin])
            blocks.append(
                OrderBlock(
                    -1,
                    top,
                    bottom,
                    origin,
                    bar,
                    _first_index(high[bar + 1 :] > top, bar + 1),
                    _first_index(body_high[bar + 1 :] > top, bar + 1),
                )
            )
    return blocks


def detect_fvgs(df: pd.DataFrame) -> list[FairValueGap]:
    """Fair value gaps from the library's three-bar rule, confirmed on the third bar."""
    from smartmoneyconcepts.smc import smc

    ohlc = df[["open", "high", "low", "close"]].copy()
    ohlc["volume"] = df["volume"].to_numpy()
    out = smc.fvg(ohlc, join_consecutive=False)
    gaps: list[FairValueGap] = []
    for idx in np.flatnonzero(out["FVG"].notna().to_numpy()):
        mitigated = out["MitigatedIndex"].iloc[idx]
        gaps.append(
            FairValueGap(
                int(out["FVG"].iloc[idx]),
                float(out["Top"].iloc[idx]),
                float(out["Bottom"].iloc[idx]),
                int(idx),
                int(idx) + 1,
                int(mitigated) if pd.notna(mitigated) and mitigated > 0 else None,
            )
        )
    return gaps


def detect(df: pd.DataFrame, swing_length: int) -> Structure:
    """Every structure object in `df` (columns open, high, low, close, volume)."""
    open_ = df["open"].to_numpy(dtype=float)
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    close = df["close"].to_numpy(dtype=float)
    swings, changes = detect_swings(high, low, swing_length)
    return Structure(
        swings=swings,
        order_blocks=detect_order_blocks(open_, high, low, close, changes),
        fvgs=detect_fvgs(df),
        breaks=detect_breaks(close, changes),
    )


def retracements(df: pd.DataFrame, swing_length: int) -> pd.DataFrame:
    """Per-bar retracement of the latest confirmed swing leg.

    At each bar the leg runs between the last two swings in the structure
    confirmed at or before that bar. Direction 1: the last swing is a high
    and the value is how far the bar's low has come back from it toward the
    swing low before it. Direction -1 mirrors that with the bar's high.
    Values above 100 mean price is past the start of the leg; values below 0
    mean price is past its end, before a new swing is confirmed there.
    Deepest is the largest value since the leg started, at least 0.
    """
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    n = len(high)
    _swings, changes = detect_swings(high, low, swing_length)
    change_at = {change.bar: change for change in changes}

    direction = np.zeros(n, dtype=np.int64)
    current = np.zeros(n, dtype=float)
    deepest = np.zeros(n, dtype=float)
    tail: tuple[Swing, ...] = ()
    deep = 0.0
    for bar in range(n):
        change = change_at.get(bar)
        if change is not None:
            tail = change.tail
            deep = 0.0
        if len(tail) < 2:
            continue
        last, before = tail[-1], tail[-2]
        span = last.level - before.level
        if span == 0:
            value = float("nan")
        elif last.kind == 1:
            value = round((last.level - low[bar]) / span * 100, 1)
        else:
            value = round((high[bar] - last.level) / -span * 100, 1)
        direction[bar] = last.kind
        current[bar] = value
        if value == value:
            deep = max(deep, value)
        deepest[bar] = deep
    return pd.DataFrame(
        {
            "Direction": direction,
            "CurrentRetracement%": current,
            "DeepestRetracement%": deepest,
        }
    )


def liquidity(df: pd.DataFrame, swing_length: int, range_percent: float) -> list[Liquidity]:
    """Clusters of swing highs (or lows) within a band around the first one.

    Upstream rule, made causal: swings of one type are taken in order; a swing
    not yet in a cluster starts one, and each later swing of that type within
    the band joins the earliest open cluster whose first swing has not been
    swept before it. The band is rangePercent times the high-low range of the
    `_LIQUIDITY_RANGE_BARS` bars ending where the first swing is confirmed.
    Swept is the first bar after the first swing whose high (low) reaches
    the band's outer edge. A cluster exists once its second swing is
    confirmed; `end` then grows as more swings join.
    """
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    swings, _changes = detect_swings(high, low, swing_length)
    clusters: list[Liquidity] = []
    for kind in (1, -1):
        candidates = [swing for swing in swings if swing.kind == kind]
        used: set[int] = set()
        for position, anchor in enumerate(candidates):
            if anchor.idx in used:
                continue
            start = max(0, anchor.confirmed - _LIQUIDITY_RANGE_BARS + 1)
            band = range_percent * float(
                high[start : anchor.confirmed + 1].max() - low[start : anchor.confirmed + 1].min()
            )
            band_low, band_high = anchor.level - band, anchor.level + band
            after = anchor.idx + 1
            if kind == 1:
                swept = _first_index(high[after:] >= band_high, after)
            else:
                swept = _first_index(low[after:] <= band_low, after)
            members = [anchor]
            for candidate in candidates[position + 1 :]:
                if swept is not None and candidate.idx >= swept:
                    break
                if candidate.idx in used:
                    continue
                if band_low <= candidate.level <= band_high:
                    members.append(candidate)
                    used.add(candidate.idx)
            if len(members) < 2:
                continue
            clusters.append(
                Liquidity(
                    kind,
                    anchor.level,
                    anchor.idx,
                    members[1].confirmed,
                    members[-1].idx,
                    swept,
                )
            )
    clusters.sort(key=lambda cluster: (cluster.idx, cluster.kind))
    return clusters
