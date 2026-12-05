"""Supertrend and Parabolic SAR with TradingView's rules.

pandas-ta's supertrend and psar differ from TradingView (and from the
psyb0t MQL library, which matches TradingView through PyneCore): pandas-ta
carries the supertrend bands with different rules and an ATR that adds
DBL_EPSILON on series with a flat bar, and its psar starts from a different
first trend and clips the SAR against one prior bar instead of two. These
ports follow Pine's `ta.supertrend` and `ta.sar` bar for bar.
"""

from __future__ import annotations

import numpy as np

# Pine compares SAR values with this tolerance (PyneCore's pine_compare.EPSILON).
_PINE_EPSILON = 1e-10


def true_range(high: np.ndarray, low: np.ndarray, close: np.ndarray) -> np.ndarray:
    """Pine's ta.tr(true): high - low on the first bar, then the largest of the three gaps."""
    ranges = high - low
    if len(close) > 1:
        previous = close[:-1]
        ranges[1:] = np.maximum(
            ranges[1:], np.maximum(np.abs(high[1:] - previous), np.abs(previous - low[1:]))
        )
    return ranges


def wilder_atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, length: int) -> np.ndarray:
    """Pine's ta.atr: Wilder's average of the true range, seeded at bar length - 1 with the
    mean of the first length ranges, NaN before. Unlike pandas-ta's atr it adds no
    DBL_EPSILON on series with a flat bar, so a flat stretch has an ATR of exactly 0."""
    ranges = true_range(high, low, close)
    atr = np.full(len(ranges), np.nan)
    if len(ranges) < length:
        return atr
    atr[length - 1] = ranges[:length].mean()
    for bar in range(length, len(ranges)):
        atr[bar] = (atr[bar - 1] * (length - 1) + ranges[bar]) / length
    return atr


def supertrend(
    high: np.ndarray, low: np.ndarray, close: np.ndarray, length: int, multiplier: float
) -> tuple[np.ndarray, np.ndarray]:
    """TradingView's Supertrend: the up line (lower band while the trend is up) and the down
    line (upper band while it is down); the other is NaN on each bar.

    The first bar with an ATR (bar length - 1, at least bar 1) starts a down trend on the
    upper band. After that the lower band only rises (or restarts when the previous close
    was below it), the upper band only falls (or restarts when the previous close was above
    it), and the trend flips when this bar's close is beyond this bar's band.
    """
    size = len(close)
    atr = wilder_atr(high, low, close, length)
    up = np.full(size, np.nan)
    down = np.full(size, np.nan)
    started = False
    prev_lower = prev_upper = prev_close = prev_line = np.nan
    for bar in range(1, size):
        if np.isnan(atr[bar]):
            continue
        middle = (high[bar] + low[bar]) * 0.5
        upper = middle + multiplier * atr[bar]
        lower = middle - multiplier * atr[bar]
        is_down = True
        if started:
            if not (lower > prev_lower or prev_close < prev_lower):
                lower = prev_lower
            if not (upper < prev_upper or prev_close > prev_upper):
                upper = prev_upper
            # The trend is down exactly when the last line was the upper band.
            if prev_line == prev_upper:
                is_down = not close[bar] > upper
            else:
                is_down = close[bar] < lower
        line = upper if is_down else lower
        if is_down:
            down[bar] = line
        else:
            up[bar] = line
        started = True
        prev_lower, prev_upper, prev_close, prev_line = lower, upper, close[bar], line
    return up, down


def parabolic_sar(
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    step: float,
    maximum: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Wilder's Parabolic SAR as TradingView's ta.sar(step, step, maximum) draws it.

    Returns the SAR below price (long), above price (short), the acceleration factor after
    each bar, and a 0/1 flag for bars where the trend reversed. Bar 1 starts up when its
    close is above bar 0's; bar 0 has no SAR. The SAR never sits inside the range of the
    previous two bars (the second only from bar 2 on), and the next bar projects from the
    clipped value.
    """
    size = len(close)
    below = np.full(size, np.nan)
    above = np.full(size, np.nan)
    factors = np.full(size, step)
    reversals = np.zeros(size)
    sar = extreme = 0.0
    factor = step
    is_below = False
    for bar in range(1, size):
        first_trend_bar = False
        if bar == 1:
            is_below = close[1] - close[0] > _PINE_EPSILON
            extreme = high[1] if is_below else low[1]
            sar = low[0] if is_below else high[0]
            first_trend_bar = True
            factor = step
        sar += factor * (extreme - sar)
        if is_below and sar - low[bar] > _PINE_EPSILON:
            first_trend_bar = True
            is_below = False
            sar = max(high[bar], extreme)
            extreme = low[bar]
            factor = step
            reversals[bar] = 1.0
        elif not is_below and sar - high[bar] < -_PINE_EPSILON:
            first_trend_bar = True
            is_below = True
            sar = min(low[bar], extreme)
            extreme = high[bar]
            factor = step
            reversals[bar] = 1.0
        if not first_trend_bar:
            if is_below and high[bar] - extreme > _PINE_EPSILON:
                extreme = high[bar]
                factor = min(factor + step, maximum)
            elif not is_below and low[bar] - extreme < -_PINE_EPSILON:
                extreme = low[bar]
                factor = min(factor + step, maximum)
        if is_below:
            sar = min(sar, low[bar - 1])
            if bar >= 2:
                sar = min(sar, low[bar - 2])
            below[bar] = sar
        else:
            sar = max(sar, high[bar - 1])
            if bar >= 2:
                sar = max(sar, high[bar - 2])
            above[bar] = sar
        factors[bar] = factor
    return below, above, factors, reversals
