"""Indicator registry: name -> compute function.

Each compute fn takes (ctx, params) and returns its JSON-serializable result.
Callers run multiple instances of the same indicator under different output
keys by setting "type" in the params dict (see compute.py).
"""

from __future__ import annotations

from typing import Any, Callable

import numpy as np
import pandas as pd
import pandas_ta as ta
from smartmoneyconcepts import smc as smc_lib

from . import pine
from . import smc as smc_module
from . import structure
from .common import parse_duration, safe_float
from .constants import PREVIOUS_PERIOD_FREQUENCIES
from .indicators import add_all


def _col(out: pd.DataFrame, prefix: str, fallback_idx: int = 0) -> pd.Series:
    """Pick the first column whose name starts with `prefix`, or fall back by index."""
    for c in out.columns:
        if c.startswith(prefix):
            return out[c]
    return out.iloc[:, fallback_idx]


def _series(s: pd.Series | None) -> list[float | None]:
    """pandas Series -> JSON-safe list (NaN / ±Inf -> None).

    Indicators like CCI divide by rolling MAD; on flat windows MAD=0 and the
    result is ±Inf, which is not JSON-compliant. smartmoneyconcepts internals
    likewise emit Inf from divide-by-zero. Route every value through
    safe_float (with decimals=None to preserve full precision so the
    closed-form parity tests against ATR/MACD/etc. still match within their
    tight tolerances) — strictly sanitization, no quantization."""
    if s is None:
        return []
    return [safe_float(v, decimals=None) for v in s]


class Context:
    """Per-request scratch space. Builds expensive things lazily and once."""

    def __init__(self, df: pd.DataFrame, timeframe: str) -> None:
        self.df = df
        self.timeframe = timeframe
        self._analysis: dict[str, Any] | None = None

    def analysis(self) -> dict[str, Any]:
        if self._analysis is None:
            enriched = add_all(self.df.copy())
            self._analysis = smc_module.analyze(enriched, self.timeframe)
        return self._analysis


# -----------------------------------------------------------------------------
# Series indicators — each returns either a list[float|None] or a dict of them.
# -----------------------------------------------------------------------------


def _rsi(ctx: Context, p: dict[str, Any]) -> list[float | None]:
    length = int(p.get("length", 14))
    return _series(ta.rsi(ctx.df["close"], length=length))


def _ema(ctx: Context, p: dict[str, Any]) -> list[float | None]:
    length = int(p.get("length", 50))
    return _series(ta.ema(ctx.df["close"], length=length))


def _sma(ctx: Context, p: dict[str, Any]) -> list[float | None]:
    length = int(p.get("length", 21))
    return _series(ta.sma(ctx.df["close"], length=length))


def _atr_series(ctx: Context, length: int) -> pd.Series:
    return ta.atr(ctx.df["high"], ctx.df["low"], ctx.df["close"], length=length)


def _atr(ctx: Context, p: dict[str, Any]) -> list[float | None]:
    length = int(p.get("length", 14))
    return _series(_atr_series(ctx, length))


def _mfi(ctx: Context, p: dict[str, Any]) -> list[float | None]:
    length = int(p.get("length", 14))
    return _series(
        ta.mfi(ctx.df["high"], ctx.df["low"], ctx.df["close"], ctx.df["volume"], length=length)
    )


def _vwap_frame(df: pd.DataFrame, offset_sec: int) -> pd.DataFrame:
    # pandas_ta vwap groups by anchor on the DatetimeIndex. Shifting the index
    # by `sessionOffset` moves session boundaries away from UTC midnight.
    if "datetime" in df.columns:
        dt = df["datetime"]
    else:
        dt = pd.to_datetime(df["time"], unit="s", utc=True)
    idx = dt + pd.Timedelta(seconds=offset_sec) if offset_sec else dt
    return df.set_index(idx, drop=False)


def _vwap_series(df: pd.DataFrame, anchor: str, offset_sec: int) -> pd.Series:
    s = _vwap_frame(df, offset_sec)
    return ta.vwap(s["high"], s["low"], s["close"], s["volume"], anchor=anchor)


def _vwap_std_dev(df: pd.DataFrame, anchor: str, offset_sec: int, line: pd.Series) -> pd.Series:
    """Volume-weighted standard deviation around the running VWAP, per anchor period.

    The same sums as pandas_ta vwap(bands=...) and the psyb0t MQL TAVwapStdDev:
    cumsum(volume * (typical - vwap) ** 2) / cumsum(volume), where vwap is each bar's
    running value, not the period's final one. pandas_ta only returns the bands, so the
    deviation is computed here on the same period grouping. Zero accumulated volume is NaN.
    """
    s = _vwap_frame(df, offset_sec)
    typical = (s["high"] + s["low"] + s["close"]) / 3.0
    volume = s["volume"].astype(float)
    period = s.index.to_period(anchor.upper())
    spread = (volume * (typical - line.to_numpy()) ** 2).groupby(period).cumsum()
    total = volume.groupby(period).cumsum()
    return pd.Series(np.sqrt(spread.to_numpy() / total.to_numpy()), index=df.index)


# Band widths for `"bands": true`, the psyb0t MQL catalog defaults
# (TA_VWAP_BAND_ONE_DEFAULT and TA_VWAP_BAND_TWO_DEFAULT).
_VWAP_DEFAULT_BANDS = (1.0, 2.0)


def _vwap_band_multipliers(bands: Any) -> list[float]:
    """`false` or absent: no bands. `true`: the MQL defaults. A list: those widths."""
    if bands is True:
        return list(_VWAP_DEFAULT_BANDS)
    if bands is False:
        return []
    return [float(k) for k in bands]


def _vwap(ctx: Context, p: dict[str, Any]) -> list[float | None] | dict[str, Any]:
    anchor = str(p.get("anchor", "D"))
    offset_sec = parse_duration(p.get("sessionOffset", p.get("session_offset", 0)))
    line = _vwap_series(ctx.df, anchor, offset_sec)
    multipliers = _vwap_band_multipliers(p.get("bands", False))
    if not multipliers:
        return _series(line)
    line = pd.Series(line.to_numpy(dtype=float), index=ctx.df.index)
    with np.errstate(invalid="ignore", divide="ignore"):
        std_dev = _vwap_std_dev(ctx.df, anchor, offset_sec, line)
    return {
        "vwap": _series(line),
        "stdDev": _series(std_dev),
        "bands": [
            {
                "multiplier": float(k),
                "upper": _series(line + float(k) * std_dev),
                "lower": _series(line - float(k) * std_dev),
            }
            for k in multipliers
        ],
    }


def _macd(ctx: Context, p: dict[str, Any]) -> dict[str, list[float | None]]:
    fast = int(p.get("fast", 12))
    slow = int(p.get("slow", 26))
    signal = int(p.get("signal", 9))
    out = ta.macd(ctx.df["close"], fast=fast, slow=slow, signal=signal)
    if out is None or out.empty:
        return {"macd": [], "signal": [], "hist": []}
    cols = list(out.columns)
    macd_col = next((c for c in cols if c.startswith("MACD_")), cols[0])
    sig_col = next((c for c in cols if c.startswith("MACDs_")), cols[-1])
    hist_col = next((c for c in cols if c.startswith("MACDh_")), cols[1])
    return {
        "macd": _series(out[macd_col]),
        "signal": _series(out[sig_col]),
        "hist": _series(out[hist_col]),
    }


def _stoch(ctx: Context, p: dict[str, Any]) -> dict[str, list[float | None]]:
    k = int(p.get("k", 14))
    d = int(p.get("d", 3))
    smooth_k = int(p.get("smoothK", p.get("smooth_k", p.get("smooth", 3))))
    out = ta.stoch(ctx.df["high"], ctx.df["low"], ctx.df["close"], k=k, d=d, smooth_k=smooth_k)
    if out is None or out.empty:
        return {"k": [], "d": []}
    cols = list(out.columns)
    k_col = next((c for c in cols if c.startswith("STOCHk_")), cols[0])
    d_col = next((c for c in cols if c.startswith("STOCHd_")), cols[-1])
    return {"k": _series(out[k_col]), "d": _series(out[d_col])}


def _adx(ctx: Context, p: dict[str, Any]) -> dict[str, list[float | None]]:
    length = int(p.get("length", 14))
    out = ta.adx(ctx.df["high"], ctx.df["low"], ctx.df["close"], length=length)
    if out is None or out.empty:
        return {"adx": [], "diPlus": [], "diMinus": []}
    cols = list(out.columns)
    adx_col = next((c for c in cols if c.startswith("ADX_")), cols[0])
    dmp_col = next((c for c in cols if c.startswith("DMP_")), cols[1])
    dmn_col = next((c for c in cols if c.startswith("DMN_")), cols[2])
    return {
        "adx": _series(out[adx_col]),
        "diPlus": _series(out[dmp_col]),
        "diMinus": _series(out[dmn_col]),
    }


_BOLLINGER_DDOF = 0


def _bbands(ctx: Context, p: dict[str, Any]) -> dict[str, list[float | None]]:
    length = int(p.get("length", 20))
    std = float(p.get("std", 2.0))
    # pandas_ta 0.4.71b0 bbands takes lower_std/upper_std and silently ignores
    # a `std` keyword, which used to pin every request to 2.0. ddof=0 is the
    # population deviation Bollinger, TradingView and StockCharts use;
    # pandas_ta defaults to the sample deviation (ddof=1).
    out = ta.bbands(
        ctx.df["close"], length=length, lower_std=std, upper_std=std, ddof=_BOLLINGER_DDOF
    )
    if out is None or out.empty:
        return {"upper": [], "middle": [], "lower": []}
    cols = list(out.columns)
    lower = next((c for c in cols if c.startswith("BBL_")), cols[0])
    middle = next((c for c in cols if c.startswith("BBM_")), cols[1])
    upper = next((c for c in cols if c.startswith("BBU_")), cols[2])
    return {
        "upper": _series(out[upper]),
        "middle": _series(out[middle]),
        "lower": _series(out[lower]),
    }


def _donchian(ctx: Context, p: dict[str, Any]) -> dict[str, list[float | None]]:
    length = int(p.get("length", 20))
    out = ta.donchian(ctx.df["high"], ctx.df["low"], lower_length=length, upper_length=length)
    if out is None or out.empty:
        return {"upper": [], "middle": [], "lower": []}
    cols = list(out.columns)
    lower = next((c for c in cols if c.startswith("DCL_")), cols[0])
    middle = next((c for c in cols if c.startswith("DCM_")), cols[1])
    upper = next((c for c in cols if c.startswith("DCU_")), cols[2])
    return {
        "upper": _series(out[upper]),
        "middle": _series(out[middle]),
        "lower": _series(out[lower]),
    }


# -----------------------------------------------------------------------------
# Additional series oscillators — single-output.
# -----------------------------------------------------------------------------


def _willr(ctx: Context, p: dict[str, Any]) -> list[float | None]:
    length = int(p.get("length", 14))
    return _series(ta.willr(ctx.df["high"], ctx.df["low"], ctx.df["close"], length=length))


def _cci(ctx: Context, p: dict[str, Any]) -> list[float | None]:
    # pandas_ta 0.4.71b0 ships ta.cci with a precedence bug (missing parens
    # around the numerator). Compute it ourselves: (tp - sma(tp)) / (c*mad).
    length = int(p.get("length", 20))
    c = float(p.get("c", 0.015))
    tp = (ctx.df["high"] + ctx.df["low"] + ctx.df["close"]) / 3.0
    mean = tp.rolling(length).mean()
    mad = tp.rolling(length).apply(lambda x: np.fabs(x - x.mean()).mean(), raw=True)
    return _series((tp - mean) / (c * mad))


def _roc(ctx: Context, p: dict[str, Any]) -> list[float | None]:
    length = int(p.get("length", 10))
    return _series(ta.roc(ctx.df["close"], length=length))


def _mom(ctx: Context, p: dict[str, Any]) -> list[float | None]:
    length = int(p.get("length", 10))
    return _series(ta.mom(ctx.df["close"], length=length))


def _natr(ctx: Context, p: dict[str, Any]) -> list[float | None]:
    # 100 * atr / close with the same Wilder (RMA) smoothing as `atr`.
    # pandas_ta natr smooths the true range with an EMA, so it disagreed
    # with this service's own atr output.
    length = int(p.get("length", 14))
    return _series(100 * _atr_series(ctx, length) / ctx.df["close"])


def _uo(ctx: Context, p: dict[str, Any]) -> list[float | None]:
    fast = int(p.get("fast", 7))
    medium = int(p.get("medium", 14))
    slow = int(p.get("slow", 28))
    return _series(
        ta.uo(ctx.df["high"], ctx.df["low"], ctx.df["close"], fast=fast, medium=medium, slow=slow)
    )


# -----------------------------------------------------------------------------
# Volume indicators — single-output.
# -----------------------------------------------------------------------------


def _obv(ctx: Context, _p: dict[str, Any]) -> list[float | None]:
    return _series(ta.obv(ctx.df["close"], ctx.df["volume"]))


def _ad(ctx: Context, _p: dict[str, Any]) -> list[float | None]:
    return _series(ta.ad(ctx.df["high"], ctx.df["low"], ctx.df["close"], ctx.df["volume"]))


def _cmf(ctx: Context, p: dict[str, Any]) -> list[float | None]:
    length = int(p.get("length", 20))
    return _series(
        ta.cmf(ctx.df["high"], ctx.df["low"], ctx.df["close"], ctx.df["volume"], length=length)
    )


def _adosc(ctx: Context, p: dict[str, Any]) -> list[float | None]:
    fast = int(p.get("fast", 3))
    slow = int(p.get("slow", 10))
    return _series(
        ta.adosc(
            ctx.df["high"], ctx.df["low"], ctx.df["close"], ctx.df["volume"], fast=fast, slow=slow
        )
    )


def _vwma(ctx: Context, p: dict[str, Any]) -> list[float | None]:
    length = int(p.get("length", 10))
    return _series(ta.vwma(ctx.df["close"], ctx.df["volume"], length=length))


# -----------------------------------------------------------------------------
# Alt moving averages — all single Series of close prices.
# -----------------------------------------------------------------------------


def _ma_factory(fn_name: str, default_length: int):
    def _impl(ctx: Context, p: dict[str, Any]) -> list[float | None]:
        length = int(p.get("length", default_length))
        return _series(getattr(ta, fn_name)(ctx.df["close"], length=length))

    _impl.__name__ = f"_{fn_name}"
    return _impl


# Defaults for sma, ema, hma, wma, dema and tema follow the psyb0t MQL
# IndicatorCatalog.
_hma = _ma_factory("hma", 21)
_wma = _ma_factory("wma", 21)
_dema = _ma_factory("dema", 21)
_tema = _ma_factory("tema", 21)
_t3 = _ma_factory("t3", 10)
_kama = _ma_factory("kama", 10)
_alma = _ma_factory("alma", 10)
_linreg = _ma_factory("linreg", 14)
_jma = _ma_factory("jma", 7)
_zlma = _ma_factory("zlma", 10)
_rma = _ma_factory("rma", 10)
_fwma = _ma_factory("fwma", 10)
_swma = _ma_factory("swma", 10)
_sinwma = _ma_factory("sinwma", 14)
_trima = _ma_factory("trima", 10)


# -----------------------------------------------------------------------------
# Multi-output trend / volatility indicators.
# -----------------------------------------------------------------------------


def _hlc(ctx: Context) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    return (
        ctx.df["high"].to_numpy(dtype=float),
        ctx.df["low"].to_numpy(dtype=float),
        ctx.df["close"].to_numpy(dtype=float),
    )


def _supertrend(ctx: Context, p: dict[str, Any]) -> dict[str, list[float | None]]:
    # TradingView's rules (pine.py); pandas_ta's supertrend carries its bands
    # differently and flips on other bars.
    length = int(p.get("length", 10))
    multiplier = float(p.get("multiplier", 3.0))
    up, down = pine.supertrend(*_hlc(ctx), length, multiplier)
    value = np.where(np.isnan(up), down, up)
    direction = np.where(~np.isnan(up), 1.0, np.where(~np.isnan(down), -1.0, np.nan))
    return {
        "value": _series(pd.Series(value)),
        "direction": _series(pd.Series(direction)),
        "long": _series(pd.Series(up)),
        "short": _series(pd.Series(down)),
    }


def _psar(ctx: Context, p: dict[str, Any]) -> dict[str, list[float | None]]:
    # TradingView's ta.sar (pine.py); pandas_ta's psar picks the first trend
    # differently and clips against one prior bar instead of two.
    step = float(p.get("af", p.get("step", 0.02)))
    max_step = float(p.get("max", p.get("maxAf", 0.2)))
    below, above, factors, reversals = pine.parabolic_sar(*_hlc(ctx), step, max_step)
    return {
        "long": _series(pd.Series(below)),
        "short": _series(pd.Series(above)),
        "af": _series(pd.Series(factors)),
        "reversal": _series(pd.Series(reversals)),
    }


def _ichimoku(ctx: Context, p: dict[str, Any]) -> dict[str, list[float | None]]:
    tenkan = int(p.get("tenkan", 9))
    kijun = int(p.get("kijun", 26))
    senkou = int(p.get("senkou", 52))
    visible, _future = ta.ichimoku(
        ctx.df["high"], ctx.df["low"], ctx.df["close"], tenkan=tenkan, kijun=kijun, senkou=senkou
    )
    if visible is None or visible.empty:
        return {"spanA": [], "spanB": [], "tenkan": [], "kijun": [], "chikou": []}
    # pandas_ta puts close[t + kijun - 1] on bar t, a value from the future.
    # Return each close on its own bar instead; charts draw it kijun - 1 bars
    # to the left. The first kijun - 1 bars have no place on such a chart
    # and are null.
    chikou = ctx.df["close"].astype(float).copy()
    chikou.iloc[: kijun - 1] = np.nan
    return {
        "spanA": _series(_col(visible, "ISA_", 0)),
        "spanB": _series(_col(visible, "ISB_", 1)),
        "tenkan": _series(_col(visible, "ITS_", 2)),
        "kijun": _series(_col(visible, "IKS_", 3)),
        "chikou": _series(chikou),
    }


def _aroon(ctx: Context, p: dict[str, Any]) -> dict[str, list[float | None]]:
    length = int(p.get("length", 14))
    out = ta.aroon(ctx.df["high"], ctx.df["low"], length=length)
    if out is None or out.empty:
        return {"up": [], "down": [], "oscillator": []}
    return {
        "down": _series(_col(out, "AROOND_", 0)),
        "up": _series(_col(out, "AROONU_", 1)),
        "oscillator": _series(_col(out, "AROONOSC_", 2)),
    }


def _kc(ctx: Context, p: dict[str, Any]) -> dict[str, list[float | None]]:
    # StockCharts / TradingView Keltner: EMA(length) of close plus and minus
    # scalar * Wilder ATR(atrLength). pandas_ta's kc smooths the true range
    # with an EMA of the channel length instead, so it is not used.
    length = int(p.get("length", 20))
    scalar = float(p.get("scalar", 2.0))
    atr_length = int(p.get("atrLength", p.get("atr_length", 10)))
    middle = ta.ema(ctx.df["close"], length=length)
    band = _atr_series(ctx, atr_length)
    if middle is None:
        return {"upper": [], "middle": [], "lower": []}
    if band is None:
        band = pd.Series(np.nan, index=ctx.df.index)
    return {
        "lower": _series(middle - scalar * band),
        "middle": _series(middle),
        "upper": _series(middle + scalar * band),
    }


def _vortex(ctx: Context, p: dict[str, Any]) -> dict[str, list[float | None]]:
    length = int(p.get("length", 14))
    out = ta.vortex(ctx.df["high"], ctx.df["low"], ctx.df["close"], length=length)
    if out is None or out.empty:
        return {"plus": [], "minus": []}
    return {
        "plus": _series(_col(out, "VTXP_", 0)),
        "minus": _series(_col(out, "VTXM_", 1)),
    }


def _stochrsi(ctx: Context, p: dict[str, Any]) -> dict[str, list[float | None]]:
    length = int(p.get("length", 14))
    rsi_length = int(p.get("rsiLength", p.get("rsi_length", 14)))
    k = int(p.get("k", 3))
    d = int(p.get("d", 3))
    out = ta.stochrsi(ctx.df["close"], length=length, rsi_length=rsi_length, k=k, d=d)
    if out is None or out.empty:
        return {"k": [], "d": []}
    return {
        "k": _series(_col(out, "STOCHRSIk_", 0)),
        "d": _series(_col(out, "STOCHRSId_", 1)),
    }


def _kvo(ctx: Context, p: dict[str, Any]) -> dict[str, list[float | None]]:
    fast = int(p.get("fast", 34))
    slow = int(p.get("slow", 55))
    signal = int(p.get("signal", 13))
    out = ta.kvo(
        ctx.df["high"],
        ctx.df["low"],
        ctx.df["close"],
        ctx.df["volume"],
        fast=fast,
        slow=slow,
        signal=signal,
    )
    if out is None or out.empty:
        return {"kvo": [], "signal": []}
    return {
        "kvo": _series(_col(out, "KVO_", 0)),
        "signal": _series(_col(out, "KVOs_", 1)),
    }


def _chandelier_exit(ctx: Context, p: dict[str, Any]) -> dict[str, list[float | None]]:
    length = int(p.get("length", 22))
    atr_length = int(p.get("atrLength", p.get("atr_length", 22)))
    mult = float(p.get("multiplier", 2.0))
    out = ta.chandelier_exit(
        ctx.df["high"],
        ctx.df["low"],
        ctx.df["close"],
        high_length=length,
        low_length=length,
        atr_length=atr_length,
        mult=mult,  # type: ignore[arg-type]
    )
    if out is None or out.empty:
        return {"long": [], "short": [], "direction": []}
    return {
        "long": _series(_col(out, "CHDLREXTl_", 0)),
        "short": _series(_col(out, "CHDLREXTs_", 1)),
        "direction": _series(_col(out, "CHDLREXTd_", 2)),
    }


def _fisher(ctx: Context, p: dict[str, Any]) -> dict[str, list[float | None]]:
    length = int(p.get("length", 9))
    signal = int(p.get("signal", 1))
    out = ta.fisher(ctx.df["high"], ctx.df["low"], length=length, signal=signal)
    if out is None or out.empty:
        return {"fisher": [], "signal": []}
    return {
        "fisher": _series(_col(out, "FISHERT_", 0)),
        "signal": _series(_col(out, "FISHERTs_", 1)),
    }


def _trix(ctx: Context, p: dict[str, Any]) -> dict[str, list[float | None]]:
    length = int(p.get("length", 30))
    signal = int(p.get("signal", 9))
    out = ta.trix(ctx.df["close"], length=length, signal=signal)
    if out is None or out.empty:
        return {"trix": [], "signal": []}
    return {
        "trix": _series(_col(out, "TRIX_", 0)),
        "signal": _series(_col(out, "TRIXs_", 1)),
    }


def _tsi(ctx: Context, p: dict[str, Any]) -> dict[str, list[float | None]]:
    fast = int(p.get("fast", 13))
    slow = int(p.get("slow", 25))
    signal = int(p.get("signal", 13))
    out = ta.tsi(ctx.df["close"], fast=fast, slow=slow, signal=signal)
    if out is None or out.empty:
        return {"tsi": [], "signal": []}
    return {
        "tsi": _series(_col(out, "TSI_", 0)),
        "signal": _series(_col(out, "TSIs_", 1)),
    }


def _squeeze(ctx: Context, p: dict[str, Any]) -> dict[str, list[float | None]]:
    bb_length = int(p.get("bbLength", p.get("bb_length", 20)))
    kc_length = int(p.get("kcLength", p.get("kc_length", 20)))
    bb_std = float(p.get("bbStd", p.get("bb_std", 2.0)))
    kc_scalar = float(p.get("kcScalar", p.get("kc_scalar", 1.5)))
    out = ta.squeeze(
        ctx.df["high"],
        ctx.df["low"],
        ctx.df["close"],
        bb_length=bb_length,
        bb_std=bb_std,
        kc_length=kc_length,
        kc_scalar=kc_scalar,
    )
    if out is None or out.empty:
        return {"value": [], "on": [], "off": [], "no": []}
    # pandas_ta 0.4.71b0 squeeze passes `std=` to its own bbands call, which
    # ignores it, so bb_std never changed the flags. Rebuild the flags from
    # the same Bollinger and Keltner inputs with the width actually applied.
    bb = ta.bbands(
        ctx.df["close"],
        length=bb_length,
        lower_std=bb_std,
        upper_std=bb_std,
        ddof=_BOLLINGER_DDOF,
    )
    kc = ta.kc(
        ctx.df["high"],
        ctx.df["low"],
        ctx.df["close"],
        length=kc_length,
        scalar=kc_scalar,
        mamode="sma",
        tr=True,
    )
    bb_lower, bb_upper = _col(bb, "BBL_", 0), _col(bb, "BBU_", 2)
    kc_lower, kc_upper = _col(kc, "KCL", 0), _col(kc, "KCU", 2)
    on = (bb_lower > kc_lower) & (bb_upper < kc_upper)
    off = (bb_lower < kc_lower) & (bb_upper > kc_upper)
    return {
        "value": _series(_col(out, "SQZ_", 0)),
        "on": _series(on.astype(int)),
        "off": _series(off.astype(int)),
        "no": _series((~on & ~off).astype(int)),
    }


# -----------------------------------------------------------------------------
# Additional SMC primitives — sparse event lists keyed by bar.
# -----------------------------------------------------------------------------


def _smc_events_from_col(
    out: pd.DataFrame, df: pd.DataFrame, label_col: str
) -> list[dict[str, Any]]:
    """Project a smartmoneyconcepts DataFrame into a sparse event list.

    Rows where `label_col` is NaN are skipped. Each kept row contributes one
    event with all non-null fields from `out`, plus the bar `time` and `idx`.
    """
    mask = out[label_col].notna() if label_col in out.columns else pd.Series([True] * len(out))
    rows = out[mask]
    events: list[dict[str, Any]] = []
    for idx, row in rows.iterrows():
        i = int(idx) if isinstance(idx, (int, np.integer)) else df.index.get_loc(idx)
        ev: dict[str, Any] = {"idx": i, "time": int(df.iloc[i]["time"])}
        for c in out.columns:
            v = row[c]
            if pd.isna(v):
                continue
            if isinstance(v, (int, float, np.floating, np.integer)):
                sf = safe_float(v)
                if sf is None:
                    continue
                ev[c] = sf
                continue
            ev[c] = v
        events.append(ev)
    return events


def _smc_df(ctx: Context) -> pd.DataFrame:
    """smartmoneyconcepts expects a 'volume' column and a DatetimeIndex."""
    df = ctx.df.copy()
    if "datetime" in df.columns:
        df = df.set_index("datetime", drop=False)
    return df


def _liquidity(ctx: Context, p: dict[str, Any]) -> list[dict[str, Any]]:
    swing_length = int(p.get("swingLength", p.get("swing_length", 10)))
    range_pct = float(p.get("rangePercent", p.get("range_percent", 0.01)))
    times = ctx.df["time"].to_numpy()
    observed_as_of = int(times[-1])
    events: list[dict[str, Any]] = []
    for cluster in structure.liquidity(ctx.df, swing_length, range_pct):
        events.append(
            {
                "idx": cluster.idx,
                "time": int(times[cluster.idx]),
                "origin_at": int(times[cluster.idx]),
                "confirmed_at": int(times[cluster.confirmed]),
                "observed_as_of": observed_as_of,
                "Liquidity": cluster.kind,
                "Level": safe_float(cluster.level),
                "End": cluster.end,
                "Swept": cluster.swept,
            }
        )
    return events


def _previous_high_low(ctx: Context, p: dict[str, Any]) -> list[dict[str, Any]]:
    time_frame = str(p.get("timeFrame", p.get("time_frame", "1D")))
    period_frequency = PREVIOUS_PERIOD_FREQUENCIES[time_frame]
    datetimes = pd.to_datetime(ctx.df["time"], unit="s", utc=True).dt.tz_localize(None)
    periods = datetimes.dt.to_period(period_frequency)
    grouped = ctx.df.assign(_period=periods).groupby("_period", sort=True)
    period_highs = grouped["high"].max().shift(1)
    period_lows = grouped["low"].min().shift(1)
    previous_high = periods.map(period_highs)
    previous_low = periods.map(period_lows)
    broken_high = (ctx.df["high"] > previous_high).groupby(periods).cummax()
    broken_low = (ctx.df["low"] < previous_low).groupby(periods).cummax()
    out = pd.DataFrame(
        {
            "PreviousHigh": previous_high,
            "PreviousLow": previous_low,
            "BrokenHigh": broken_high.astype(int),
            "BrokenLow": broken_low.astype(int),
        }
    )
    return _smc_events_from_col(out, ctx.df, "PreviousHigh")


def _sessions(ctx: Context, p: dict[str, Any]) -> list[dict[str, Any]]:
    session = str(p.get("session", "London"))
    start_time = p.get("startTime", p.get("start_time"))
    end_time = p.get("endTime", p.get("end_time"))
    kwargs: dict[str, Any] = {"session": session}
    if start_time is not None:
        kwargs["start_time"] = start_time
    if end_time is not None:
        kwargs["end_time"] = end_time
    out = smc_lib.sessions(_smc_df(ctx), **kwargs)
    return _smc_events_from_col(out, ctx.df, "Active")


def _retracements(ctx: Context, p: dict[str, Any]) -> list[dict[str, Any]]:
    swing_length = int(p.get("swingLength", p.get("swing_length", 10)))
    out = structure.retracements(ctx.df, swing_length)
    return _smc_events_from_col(out, ctx.df, "Direction")


# -----------------------------------------------------------------------------
# SMC objects + summaries — read from cached analysis().
# -----------------------------------------------------------------------------


def _structure_view(ctx: Context, p: dict[str, Any], key: str) -> list[dict[str, Any]]:
    """Default snapshot view, or every object when `history` is true."""
    if p.get("history", False):
        key = f"{key}_history"
    return ctx.analysis().get(key, [])


def _order_blocks(ctx: Context, p: dict[str, Any]) -> list[dict[str, Any]]:
    return _structure_view(ctx, p, "order_blocks")


def _fvgs(ctx: Context, p: dict[str, Any]) -> list[dict[str, Any]]:
    return _structure_view(ctx, p, "fvgs")


def _bos_choch(ctx: Context, p: dict[str, Any]) -> list[dict[str, Any]]:
    return _structure_view(ctx, p, "bos_choch")


def _swing_levels(ctx: Context, p: dict[str, Any]) -> list[dict[str, Any]]:
    return _structure_view(ctx, p, "swing_levels")


def _sr_levels(ctx: Context, _p: dict[str, Any]) -> list[dict[str, Any]]:
    return ctx.analysis().get("sr_levels", [])


def _recent_range(ctx: Context, _p: dict[str, Any]) -> dict[str, Any]:
    return ctx.analysis().get("recent_range", {})


def _position(ctx: Context, p: dict[str, Any]) -> dict[str, Any]:
    analysis = ctx.analysis()
    position = analysis.get("position", {})
    vwap = _summary_vwap(ctx, p)
    if vwap is None or not analysis.get("levels"):
        return position
    position = {key: value for key, value in position.items() if key != "vwap"}
    side = smc_module.position_of(float(analysis["price"]), vwap.iloc[-1])
    if side is not None:
        position["vwap"] = side
    return position


def _slope(ctx: Context, p: dict[str, Any]) -> dict[str, Any]:
    analysis = ctx.analysis()
    slope = analysis.get("slope", {})
    vwap = _summary_vwap(ctx, p)
    if vwap is None or not analysis.get("levels"):
        return slope
    slope = {key: value for key, value in slope.items() if key != "vwap"}
    lookback = smc_module._SLOPE_LOOKBACK
    if len(vwap) > lookback:
        direction = smc_module.slope_direction(vwap.iloc[-1], vwap.iloc[-1 - lookback])
        if direction is not None:
            slope["vwap"] = direction
    return slope


def _summary_vwap(ctx: Context, p: dict[str, Any]) -> pd.Series | None:
    """VWAP for a summary that set vwapAnchor or vwapSessionOffset, else None.

    Without either parameter the summary keeps the analysis pass VWAP
    (UTC day). The analysis pass runs once per request, so a custom anchor is
    computed here instead of re-running it."""
    names = ("vwapAnchor", "vwap_anchor", "vwapSessionOffset", "vwap_session_offset")
    if not any(name in p for name in names):
        return None
    anchor = str(p.get("vwapAnchor", p.get("vwap_anchor", "D")))
    offset = parse_duration(p.get("vwapSessionOffset", p.get("vwap_session_offset", 0)))
    return _vwap_series(ctx.df, anchor, offset)


def _levels(ctx: Context, p: dict[str, Any]) -> dict[str, Any]:
    levels = ctx.analysis().get("levels", {})
    vwap = _summary_vwap(ctx, p)
    if vwap is None or not levels:
        return levels
    return {**levels, "vwap": safe_float(vwap.iloc[-1])}


def _momentum(ctx: Context, _p: dict[str, Any]) -> dict[str, Any]:
    return ctx.analysis().get("momentum", {})


def _volume(ctx: Context, _p: dict[str, Any]) -> dict[str, Any]:
    return ctx.analysis().get("volume", {})


def _price(ctx: Context, _p: dict[str, Any]) -> dict[str, Any]:
    return ctx.analysis().get("price", {})


# -----------------------------------------------------------------------------
# Registry
# -----------------------------------------------------------------------------

INDICATORS: dict[str, Callable[[Context, dict[str, Any]], Any]] = {
    # Series
    "rsi": _rsi,
    "ema": _ema,
    "sma": _sma,
    "atr": _atr,
    "mfi": _mfi,
    "vwap": _vwap,
    "macd": _macd,
    "stoch": _stoch,
    "adx": _adx,
    "bbands": _bbands,
    "donchian": _donchian,
    "willr": _willr,
    "cci": _cci,
    "roc": _roc,
    "mom": _mom,
    "natr": _natr,
    "uo": _uo,
    "obv": _obv,
    "ad": _ad,
    "cmf": _cmf,
    "adosc": _adosc,
    "vwma": _vwma,
    # Alt moving averages
    "hma": _hma,
    "wma": _wma,
    "dema": _dema,
    "tema": _tema,
    "t3": _t3,
    "kama": _kama,
    "alma": _alma,
    "linreg": _linreg,
    "jma": _jma,
    "zlma": _zlma,
    "rma": _rma,
    "fwma": _fwma,
    "swma": _swma,
    "sinwma": _sinwma,
    "trima": _trima,
    # Multi-output trend / volatility
    "supertrend": _supertrend,
    "psar": _psar,
    "ichimoku": _ichimoku,
    "aroon": _aroon,
    "kc": _kc,
    "vortex": _vortex,
    "stochrsi": _stochrsi,
    "kvo": _kvo,
    "chandelierExit": _chandelier_exit,
    "fisher": _fisher,
    "trix": _trix,
    "tsi": _tsi,
    "squeeze": _squeeze,
    # SMC objects
    "orderBlocks": _order_blocks,
    "fvg": _fvgs,
    "fvgs": _fvgs,
    "bosChoch": _bos_choch,
    "swingLevels": _swing_levels,
    "srLevels": _sr_levels,
    "recentRange": _recent_range,
    "liquidity": _liquidity,
    "previousHighLow": _previous_high_low,
    "sessions": _sessions,
    "retracements": _retracements,
    # Analysis summaries
    "price": _price,
    "levels": _levels,
    "momentum": _momentum,
    "volume": _volume,
    "position": _position,
    "slope": _slope,
}
