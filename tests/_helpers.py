"""Shared test helpers — bar generators, HTTP client, reference math.

Reference math is implemented with pure numpy/pandas (no pandas_ta) so it
catches drift between the spec and the backing library. Tolerances are
chosen for FX-tick prices around 1.0–200.0.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

from wickworks.server import app

client = TestClient(app)


# -----------------------------------------------------------------------------
# Bar fixtures with known mathematical properties.
# -----------------------------------------------------------------------------


def flat_bars(n: int, price: float = 100.0) -> list[dict[str, Any]]:
    """All bars identical → atr=0, rsi=NaN/50, slope=0, std=0."""
    return [
        {
            "time": 1_700_000_000 + i * 3600,
            "open": price,
            "high": price,
            "low": price,
            "close": price,
            "volume": 1000,
        }
        for i in range(n)
    ]


def monotone_up_bars(n: int, start: float = 100.0, step: float = 1.0) -> list[dict[str, Any]]:
    """Strictly increasing close → rsi=100 at tail, all returns positive."""
    bars = []
    for i in range(n):
        c = start + i * step
        bars.append(
            {
                "time": 1_700_000_000 + i * 3600,
                "open": c - step / 2,
                "high": c + step / 4,
                "low": c - step,
                "close": c,
                "volume": 1000,
            }
        )
    return bars


def monotone_down_bars(n: int, start: float = 200.0, step: float = 1.0) -> list[dict[str, Any]]:
    """Strictly decreasing close → rsi=0 at tail."""
    bars = []
    for i in range(n):
        c = start - i * step
        bars.append(
            {
                "time": 1_700_000_000 + i * 3600,
                "open": c + step / 2,
                "high": c + step,
                "low": c - step / 4,
                "close": c,
                "volume": 1000,
            }
        )
    return bars


def random_walk_bars(n: int, seed: int, start: float = 100.0) -> list[dict[str, Any]]:
    """Seeded random walk with uneven wicks: enough swings, gaps and breaks
    for the structure outputs, unlike the smooth sine-wave fixture."""
    rng = np.random.default_rng(seed)
    close = start + np.cumsum(rng.normal(0, 1, n)) + rng.normal(0, 0.3, n)
    close = close - min(0.0, float(close.min())) + 10.0
    open_ = np.r_[close[0], close[:-1]]
    high = np.maximum(open_, close) + rng.uniform(0.05, 0.8, n)
    low = np.minimum(open_, close) - rng.uniform(0.05, 0.8, n)
    return [
        {
            "time": 1_700_000_000 + i * 3600,
            "open": float(open_[i]),
            "high": float(high[i]),
            "low": float(low[i]),
            "close": float(close[i]),
            "volume": float(rng.uniform(100, 1000)),
        }
        for i in range(n)
    ]


def post(bars: list[dict[str, Any]], indicators: dict[str, Any], **extra: Any) -> dict[str, Any]:
    """POST / and return the parsed JSON, asserting 200."""
    body = {"bars": bars, "indicators": indicators, **extra}
    r = client.post("/", json=body)
    assert r.status_code == 200, r.text
    return r.json()


# -----------------------------------------------------------------------------
# eurusd fixture → pandas DataFrame for closed-form reference math.
# -----------------------------------------------------------------------------


def bars_to_df(bars: list[dict[str, Any]]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "open": [b["open"] for b in bars],
            "high": [b["high"] for b in bars],
            "low": [b["low"] for b in bars],
            "close": [b["close"] for b in bars],
            "volume": [b.get("volume", b.get("legacyRealVolume", 0)) for b in bars],
        }
    )


# -----------------------------------------------------------------------------
# Closed-form reference implementations — these match pandas_ta's specific
# defaults (ddof, Wilder seeding, etc.) so the assertions are exact at the
# last bar where pandas_ta is past its warmup.
# -----------------------------------------------------------------------------


def ref_sma(close: pd.Series, length: int) -> pd.Series:
    return close.rolling(length).mean()


def ref_ema(close: pd.Series, length: int) -> pd.Series:
    """pandas_ta EMA: seeded with SMA of first N closes, then recursive.

    EMA[N-1] = mean(close[0..N-1]); EMA[i] = alpha*close[i] + (1-alpha)*EMA[i-1]
    where alpha = 2/(N+1). NaN before index N-1.
    """
    alpha = 2.0 / (length + 1.0)
    out = pd.Series(np.nan, index=close.index, dtype=float)
    if len(close) < length:
        return out
    out.iloc[length - 1] = close.iloc[:length].mean()
    for i in range(length, len(close)):
        out.iloc[i] = alpha * close.iloc[i] + (1 - alpha) * out.iloc[i - 1]
    return out


def ref_wilder(series: pd.Series, length: int) -> pd.Series:
    """Wilder RMA: seed at index `length` with SMA of first `length` values
    starting at index 1 (Wilder skips the first diff). EMA-like with
    alpha = 1/length thereafter.
    """
    out = pd.Series(np.nan, index=series.index, dtype=float)
    if len(series) <= length:
        return out
    out.iloc[length] = series.iloc[1 : length + 1].mean()
    for i in range(length + 1, len(series)):
        out.iloc[i] = (out.iloc[i - 1] * (length - 1) + series.iloc[i]) / length
    return out


def ref_rsi(close: pd.Series, length: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = ref_wilder(gain, length)
    avg_loss = ref_wilder(loss, length)
    rs = avg_gain / avg_loss
    return 100 - 100 / (1 + rs)


def ref_true_range(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    prev_close = close.shift(1)
    return pd.concat(
        [(high - low), (high - prev_close).abs(), (low - prev_close).abs()],
        axis=1,
    ).max(axis=1)


def ref_atr(high: pd.Series, low: pd.Series, close: pd.Series, length: int = 14) -> pd.Series:
    return ref_wilder(ref_true_range(high, low, close), length)


def ref_macd(
    close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9
) -> dict[str, pd.Series]:
    macd = ref_ema(close, fast) - ref_ema(close, slow)
    sig = ref_ema(macd.dropna(), signal).reindex(close.index)
    hist = macd - sig
    return {"macd": macd, "signal": sig, "hist": hist}


def ref_bbands(
    close: pd.Series, length: int = 20, std: float = 2.0, ddof: int = 0
) -> dict[str, pd.Series]:
    """Bollinger Bands with the population standard deviation (ddof=0), as
    John Bollinger, TradingView and the psyb0t MQL TABollinger define them."""
    middle = close.rolling(length).mean()
    sd = close.rolling(length).std(ddof=ddof)
    return {
        "upper": middle + std * sd,
        "middle": middle,
        "lower": middle - std * sd,
    }


def ref_donchian(high: pd.Series, low: pd.Series, length: int = 20) -> dict[str, pd.Series]:
    """pandas_ta donchian: rolling max/min over HIGH/LOW, including current bar."""
    upper = high.rolling(length).max()
    lower = low.rolling(length).min()
    return {"upper": upper, "middle": (upper + lower) / 2, "lower": lower}


def ref_williams_r(
    high: pd.Series, low: pd.Series, close: pd.Series, length: int = 14
) -> pd.Series:
    hh = high.rolling(length).max()
    ll = low.rolling(length).min()
    return -100 * (hh - close) / (hh - ll)


def ref_roc(close: pd.Series, length: int = 10) -> pd.Series:
    return 100 * (close - close.shift(length)) / close.shift(length)


def ref_mom(close: pd.Series, length: int = 10) -> pd.Series:
    return close - close.shift(length)


def ref_obv(close: pd.Series, volume: pd.Series) -> pd.Series:
    direction = np.sign(close.diff()).fillna(0)
    return (direction * volume).cumsum()


def ref_stoch_basic(high: pd.Series, low: pd.Series, close: pd.Series, k: int = 14) -> pd.Series:
    """Raw %K (no smoothing): 100 * (close - min_low) / (max_high - min_low)."""
    ll = low.rolling(k).min()
    hh = high.rolling(k).max()
    return 100 * (close - ll) / (hh - ll)


def ref_stoch(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    k: int = 14,
    d: int = 3,
    smooth_k: int = 3,
) -> dict[str, pd.Series]:
    """pandas_ta stoch: smooth raw %K by SMA(smooth_k), then %D = SMA(%K, d)."""
    raw = ref_stoch_basic(high, low, close, k)
    smoothed_k = raw.rolling(smooth_k).mean()
    d_line = smoothed_k.rolling(d).mean()
    return {"k": smoothed_k, "d": d_line}


def ref_aroon(high: pd.Series, low: pd.Series, length: int = 14) -> dict[str, pd.Series]:
    """Aroon up/down: 100 * (length - bars_since_extreme) / length.

    pandas_ta uses window of (length+1) and looks back including the current
    bar (argmax in window of length+1).
    """
    w = length + 1
    up = high.rolling(w).apply(lambda x: 100 * x.argmax() / length, raw=True)
    dn = low.rolling(w).apply(lambda x: 100 * x.argmin() / length, raw=True)
    return {"up": up, "down": dn, "oscillator": up - dn}


def ref_cci(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    length: int = 14,
    c: float = 0.015,
) -> pd.Series:
    """Patched CCI (matches wickworks' fixed implementation)."""
    tp = (high + low + close) / 3.0
    mean = tp.rolling(length).mean()
    mad = tp.rolling(length).apply(lambda x: np.fabs(x - x.mean()).mean(), raw=True)
    return (tp - mean) / (c * mad)


def ref_vwma(close: pd.Series, volume: pd.Series, length: int = 10) -> pd.Series:
    pv = (close * volume).rolling(length).sum()
    v = volume.rolling(length).sum()
    return pv / v


# -----------------------------------------------------------------------------
# Comparison helper — strip Nones, compare last-bar value within tolerance.
# -----------------------------------------------------------------------------


def assert_last_bar_matches(
    response_series: list[float | None],
    expected: pd.Series,
    rtol: float = 1e-5,
    atol: float = 1e-8,
) -> None:
    actual = response_series[-1]
    expected_val = expected.iloc[-1]
    assert actual is not None, "response tail is None — wickworks returned NaN"
    assert not pd.isna(
        expected_val
    ), "reference tail is NaN — fixture too short or formula warmup not met"
    assert abs(actual - expected_val) <= atol + rtol * abs(expected_val), (
        f"mismatch: wickworks={actual} reference={expected_val} " f"diff={actual - expected_val}"
    )


# -----------------------------------------------------------------------------
# References ported from the psyb0t MQL library's Python fixtures
# (scripts/fixtures/generate_ta.py and pine_indicators.py, which match
# TradingView through PyneCore). Full series, not just the last bar.
# -----------------------------------------------------------------------------

PINE_EPSILON = 1e-10


def ref_mql_atr(high: pd.Series, low: pd.Series, close: pd.Series, length: int) -> np.ndarray:
    """MQL TAAtr (= pandas-ta atr): Wilder's average seeded at bar length - 1 with the mean
    of the first length true ranges (bar 0's is high - low). Every range gets DBL_EPSILON
    added when any bar of the series has high == low."""
    h, lo, c = (x.to_numpy(dtype=float) for x in (high, low, close))
    epsilon = np.finfo(float).eps if np.any(h - lo == 0.0) else 0.0
    ranges = h - lo + epsilon
    ranges[1:] = np.maximum(ranges[1:], np.maximum(np.abs(h[1:] - c[:-1]), np.abs(c[:-1] - lo[1:])))
    out = np.full(len(ranges), np.nan)
    if len(ranges) < length:
        return out
    out[length - 1] = ranges[:length].mean()
    for i in range(length, len(ranges)):
        out[i] = (out[i - 1] * (length - 1) + ranges[i]) / length
    return out


def ref_keltner(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    length: int = 20,
    scalar: float = 2.0,
    atr_length: int = 10,
) -> dict[str, np.ndarray]:
    """MQL TAKeltner: EMA(length) of close, plus and minus scalar * Wilder ATR(atr_length)."""
    middle = ref_ema(close, length).to_numpy()
    band = ref_mql_atr(high, low, close, atr_length)
    return {"lower": middle - scalar * band, "middle": middle, "upper": middle + scalar * band}


def _pine_atr(h: np.ndarray, lo: np.ndarray, c: np.ndarray, length: int) -> np.ndarray:
    ranges = h - lo
    ranges[1:] = np.maximum(ranges[1:], np.maximum(np.abs(h[1:] - c[:-1]), np.abs(c[:-1] - lo[1:])))
    if length == 1:
        return ranges
    out = np.full(len(ranges), np.nan)
    if len(ranges) < length:
        return out
    out[length - 1] = ranges[:length].mean()
    for i in range(length, len(ranges)):
        out[i] = (out[i - 1] * (length - 1) + ranges[i]) / length
    return out


def ref_supertrend(
    high: pd.Series, low: pd.Series, close: pd.Series, length: int = 10, factor: float = 3.0
) -> dict[str, np.ndarray]:
    """TradingView's Supertrend (pine_indicators.supertrend): up and down lines."""
    h, lo, c = (x.to_numpy(dtype=float) for x in (high, low, close))
    atr = _pine_atr(h, lo, c, length)
    up = np.full(len(c), np.nan)
    down = np.full(len(c), np.nan)
    started = False
    p_lower = p_upper = p_close = p_line = np.nan
    for bar in range(1, len(c)):
        if np.isnan(atr[bar]):
            continue
        mid = (h[bar] + lo[bar]) * 0.5
        upper = mid + factor * atr[bar]
        lower = mid - factor * atr[bar]
        if not started:
            started, is_down, line = True, True, upper
        else:
            if not (lower > p_lower or p_close < p_lower):
                lower = p_lower
            if not (upper < p_upper or p_close > p_upper):
                upper = p_upper
            if p_line == p_upper:
                is_down = not c[bar] > upper
            else:
                is_down = c[bar] < lower
            line = upper if is_down else lower
        (down if is_down else up)[bar] = line
        p_lower, p_upper, p_close, p_line = lower, upper, c[bar], line
    return {"up": up, "down": down}


def ref_psar(
    high: pd.Series, low: pd.Series, close: pd.Series, step: float = 0.02, maximum: float = 0.2
) -> dict[str, np.ndarray]:
    """TradingView's ta.sar(step, step, maximum) (pine_indicators.parabolic_sar)."""
    h, lo, c = (x.to_numpy(dtype=float) for x in (high, low, close))
    below = np.full(len(c), np.nan)
    above = np.full(len(c), np.nan)
    result = extreme = acc = np.nan
    is_below = False
    for bar in range(1, len(c)):
        first = False
        if bar == 1:
            is_below = c[1] - c[0] > PINE_EPSILON
            extreme = h[1] if is_below else lo[1]
            result = lo[0] if is_below else h[0]
            first = True
            acc = step
        result = result + acc * (extreme - result)
        if is_below and result - lo[bar] > PINE_EPSILON:
            first, is_below = True, False
            result, extreme, acc = max(h[bar], extreme), lo[bar], step
        elif not is_below and result - h[bar] < -PINE_EPSILON:
            first, is_below = True, True
            result, extreme, acc = min(lo[bar], extreme), h[bar], step
        if not first:
            if is_below and h[bar] - extreme > PINE_EPSILON:
                extreme, acc = h[bar], min(acc + step, maximum)
            elif not is_below and lo[bar] - extreme < -PINE_EPSILON:
                extreme, acc = lo[bar], min(acc + step, maximum)
        if is_below:
            result = min(result, lo[bar - 1])
            if bar >= 2:
                result = min(result, lo[bar - 2])
            below[bar] = result
        else:
            result = max(result, h[bar - 1])
            if bar >= 2:
                result = max(result, h[bar - 2])
            above[bar] = result
    return {"long": below, "short": above}


def max_series_diff(actual: list[float | None], expected: Any) -> float:
    """Largest absolute difference over every bar; the null pattern must match exactly."""
    a = np.array([np.nan if v is None else v for v in actual], dtype=float)
    e = np.asarray(expected, dtype=float)
    assert a.shape == e.shape, f"length {a.shape} vs {e.shape}"
    mismatch = np.flatnonzero(np.isnan(a) != np.isnan(e))
    assert not len(mismatch), f"null pattern differs at bars {mismatch[:10].tolist()}"
    m = ~np.isnan(e)
    return float(np.max(np.abs(a[m] - e[m]))) if m.any() else 0.0


def with_flat_bars(bars: list[dict[str, Any]], every: int = 37) -> list[dict[str, Any]]:
    """Copy of bars where every `every`-th bar is flat (open = high = low = close), the case
    where pandas-ta's ATR adds DBL_EPSILON and TradingView's does not."""
    out = [dict(bar) for bar in bars]
    for i in range(5, len(out), every):
        price = out[i]["close"]
        out[i].update(open=price, high=price, low=price)
    return out


def parity_bar_sets(eurusd_bars: list[dict[str, Any]]) -> list[tuple[str, list[dict[str, Any]]]]:
    """The series the MQL parity tests run on: two random walks, one with flat bars, and
    the real EURUSD fixture."""
    return [
        ("walk3", random_walk_bars(400, 3)),
        ("walk7", random_walk_bars(400, 7)),
        ("flat11", with_flat_bars(random_walk_bars(400, 11))),
        ("eurusd", eurusd_bars),
    ]


def ref_vwap_bands(
    bars: list[dict[str, Any]],
    anchor: str = "D",
    offset_seconds: int = 0,
    multipliers: tuple[float, ...] = (1.0, 2.0),
) -> dict[str, Any]:
    """VWAP with standard-deviation bands, per UTC period shifted by offset_seconds, as the
    psyb0t MQL TAVwapStdDev / TAVwapBands and pandas-ta's vwap(bands=...) define them:
    vwap = cumsum(typical * volume) / cumsum(volume), variance = cumsum(volume * (typical -
    vwap) ** 2) / cumsum(volume) with each bar's running vwap, bands vwap +/- k * std.
    Weeks start Monday. Zero accumulated volume is NaN."""
    shifted = pd.to_datetime([b["time"] + offset_seconds for b in bars], unit="s")
    days = np.array([b["time"] + offset_seconds for b in bars]) // 86_400
    if anchor == "D":
        keys = days
    elif anchor == "W":
        keys = (days + 3) // 7  # 1970-01-01 is a Thursday; +3 makes weeks start Monday
    else:
        keys = shifted.year * 12 + shifted.month
    vwap = np.full(len(bars), np.nan)
    std = np.full(len(bars), np.nan)
    previous_key = None
    for i, bar in enumerate(bars):
        if keys[i] != previous_key:
            pv = volume_sum = spread = 0.0
            previous_key = keys[i]
        typical = (bar["high"] + bar["low"] + bar["close"]) / 3.0
        pv += typical * bar["volume"]
        volume_sum += bar["volume"]
        if volume_sum > 0:
            vwap[i] = pv / volume_sum
            spread += bar["volume"] * (typical - vwap[i]) ** 2
            std[i] = (spread / volume_sum) ** 0.5
    return {
        "vwap": vwap,
        "stdDev": std,
        "bands": {k: (vwap + k * std, vwap - k * std) for k in multipliers},
    }


def calendar_bars(n: int, seed: int, start: int, step: int = 3600) -> list[dict[str, Any]]:
    """random_walk_bars re-timed from `start`, with zero volume on the first bars of some
    UTC days so a period can open with nothing accumulated."""
    bars = random_walk_bars(n, seed)
    for i, bar in enumerate(bars):
        bar["time"] = start + i * step
        if (start + i * step) % 86_400 < 2 * step and (i // 24) % 3 == 0:
            bar["volume"] = 0.0
    return bars
