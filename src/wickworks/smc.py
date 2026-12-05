"""
SMC (Smart Money Concepts) analysis. Takes a DataFrame with all indicator
columns added and returns a structured analysis dict for a single timeframe.
"""

from typing import Any

import numpy as np
import pandas as pd

from . import structure
from .common import find_col
from .common import safe_float
from .common import safe_float as _safe

# Swing window of the shared analysis pass. A swing is confirmed this many
# bars after its pivot.
_SMC_SWING_LENGTH = 15
# Default snapshot views. `history: true` returns every object instead.
_OB_LIMIT = 40
_FVG_LIMIT = 15
_TRAILING_BARS = 50
_TRAILING_LIMIT = 10
_SR_EVIDENCE_BARS = 500
_SR_TOUCH_SEPARATION_BARS = 5


def _count_sr_touches(
    highs: np.ndarray,
    lows: np.ndarray,
    level: float,
    atr: float,
    separation_bars: int = _SR_TOUCH_SEPARATION_BARS,
) -> int:
    tolerance = atr * 0.5
    touches = 0
    last_touch_idx = -separation_bars - 1
    for i in range(len(highs)):
        if abs(highs[i] - level) > tolerance and abs(lows[i] - level) > tolerance:
            continue
        if i - last_touch_idx <= separation_bars:
            continue
        touches += 1
        last_touch_idx = i
    return touches


def get_sr_levels(df: pd.DataFrame, price: float, atr: float, max_levels: int = 3) -> list[dict]:
    if not atr or atr <= 0 or len(df) < 50:
        return []

    # Reuse sw7 columns already computed by price_action_swing_structure.add()
    if "sw7_hl" not in df.columns or "sw7_level" not in df.columns:
        return []

    evidence = df.tail(_SR_EVIDENCE_BARS)
    sw7_type = evidence["sw7_hl"]
    sw7_level = evidence["sw7_level"]

    # Pre-extract numpy arrays once — avoids df.iloc per touch-count call
    highs = evidence["high"].to_numpy(dtype=float)
    lows = evidence["low"].to_numpy(dtype=float)

    threshold = atr * 3.0
    placed: list[float] = []
    levels: list[dict] = []

    for target_type, sr_type in [(1, "resistance"), (-1, "support")]:
        # Vectorized swing point lookup instead of row-by-row .iloc loop
        mask = (sw7_type == target_type) & sw7_level.notna()
        if target_type == 1:
            mask &= sw7_level > price
        else:
            mask &= sw7_level < price

        candidates = []
        for lvl in sw7_level[mask]:
            lvl_f = float(lvl)
            touches = _count_sr_touches(highs, lows, lvl_f, atr)
            if touches < 2:
                continue
            candidates.append((abs(lvl_f - price), lvl_f, touches))

        candidates.sort(key=lambda x: x[0])
        count = 0
        for dist, lvl, touches in candidates:
            if count >= max_levels:
                break
            if any(abs(lvl - p) < threshold for p in placed):
                continue
            placed.append(lvl)
            count += 1
            levels.append(
                {
                    "level": lvl,
                    "type": sr_type,
                    "distance_pct": round(abs(price - lvl) / price * 100, 3),
                    "touches": touches,
                }
            )

    levels.sort(key=lambda x: float(x["distance_pct"]))  # type: ignore[arg-type]
    return levels


def analyze(
    df: pd.DataFrame,
    timeframe: str,
    detected: structure.Structure | None = None,
) -> dict:
    """
    Run full SMC + levels analysis on a single-timeframe DataFrame.
    Returns a structured dict with all analysis data.

    `detected` holds the structure objects; when it is None they are
    detected from the DataFrame's OHLCV columns with `_SMC_SWING_LENGTH`.
    Each structure output comes twice: the default snapshot view and a
    `*_history` list with every object in confirmation order.

    Returns a minimal stub when the last bar's close is non-positive or
    non-finite. Most downstream computations here divide by `price`
    (distance_pct in order blocks, FVGs, S/R) and would emit ±Inf into
    the JSON response, which FastAPI then refuses to serialize. A
    zero/negative/NaN close is a data error anyway — no meaningful TA
    can be derived from it, so we bail with an empty-but-typed result.
    """
    latest = df.iloc[-1]
    # decimals=None: crypto prices can sit below 1e-6 (e.g. PEPE ~1e-7,
    # micro-caps ~1e-12). Rounding here would clamp them to 0 and then the
    # `price <= 0` guard would falsely bail. Keep full precision; the
    # downstream divides are stable as long as price is strictly positive.
    price = safe_float(latest["close"], decimals=None)
    if price is None or price <= 0:
        return {
            "timeframe": timeframe,
            "candles": len(df),
            "price": price if price is not None else 0.0,
            "time": int(latest["time"]),
            "levels": {},
            "momentum": {},
            "volume": {},
            "position": {},
            "slope": {},
            "order_blocks": [],
            "fvgs": [],
            "bos_choch": [],
            "swing_levels": [],
            "order_blocks_history": [],
            "fvgs_history": [],
            "bos_choch_history": [],
            "swing_levels_history": [],
            "sr_levels": [],
            "recent_range": {},
        }

    dcu_col = find_col(df, "DCU_")
    dcl_col = find_col(df, "DCL_")
    dcm_col = find_col(df, "DCM_")
    macdh_col = find_col(df, "MACDh_")
    macdl_col = find_col(df, "MACD_")
    macds_col = find_col(df, "MACDs_")
    adx_col = find_col(df, "ADX_")
    stochk_col = find_col(df, "STOCHk_")
    stochd_col = find_col(df, "STOCHd_")

    atr_val = latest.get("atr")
    atr = float(atr_val) if atr_val is not None and not np.isnan(float(atr_val)) else 0.0

    observed_as_of = int(latest["time"])
    if detected is None:
        detected = structure.detect(df, _SMC_SWING_LENGTH)
    order_blocks = _by_confirmation(_order_blocks(df, detected.order_blocks, price, observed_as_of))
    fvgs = _by_confirmation(_fvgs(df, detected.fvgs, price, observed_as_of))
    bos_choch = _bos_choch(df, detected.breaks, observed_as_of)
    swing_levels = _swing_levels(df, detected.swings, observed_as_of)
    result = {
        "timeframe": timeframe,
        "candles": len(df),
        "price": price,
        "time": int(latest["time"]),
        "observed_as_of": observed_as_of,
        "levels": {
            "ema_21": _safe(latest.get("ema_21")),
            "sma_50": _safe(latest.get("sma_50")),
            "sma_100": _safe(latest.get("sma_100")),
            "sma_200": _safe(latest.get("sma_200")),
            "atr": _safe(latest.get("atr")),
            "vwap": _safe(latest.get("vwap")),
            "donchian_upper": _safe(latest.get(dcu_col)) if dcu_col else None,
            "donchian_lower": _safe(latest.get(dcl_col)) if dcl_col else None,
            "donchian_mid": _safe(latest.get(dcm_col)) if dcm_col else None,
        },
        "momentum": {
            "rsi": _safe(latest.get("rsi")),
            "mfi": _safe(latest.get("mfi")),
            "macd_hist": _safe(latest.get(macdh_col)) if macdh_col else None,
            "macd_line": _safe(latest.get(macdl_col)) if macdl_col else None,
            "macd_signal": _safe(latest.get(macds_col)) if macds_col else None,
            "adx": _safe(latest.get(adx_col)) if adx_col else None,
            "stoch_k": _safe(latest.get(stochk_col)) if stochk_col else None,
            "stoch_d": _safe(latest.get(stochd_col)) if stochd_col else None,
        },
        "volume": {
            "vol_ratio": _safe(latest.get("vol_ratio")),
            "obv": _safe(latest.get("obv")),
            "is_spike": (
                bool(latest.get("vol_ratio", 0) > 2.0)
                if pd.notna(latest.get("vol_ratio"))
                else False
            ),
        },
        "position": _price_position(latest, price),
        "slope": _ma_slopes(df),
        "order_blocks": _order_block_view(order_blocks),
        "fvgs": _fvg_view(fvgs),
        "bos_choch": _bos_choch_view(df, bos_choch),
        "swing_levels": _swing_view(df, swing_levels),
        "order_blocks_history": order_blocks,
        "fvgs_history": fvgs,
        "bos_choch_history": bos_choch,
        "swing_levels_history": swing_levels,
        "sr_levels": get_sr_levels(df, price, atr),
        "recent_range": {
            "high": safe_float(df["high"].tail(20).max(), decimals=None),
            "low": safe_float(df["low"].tail(20).min(), decimals=None),
            "period_high": safe_float(df["high"].max(), decimals=None),
            "period_low": safe_float(df["low"].min(), decimals=None),
        },
    }

    return result


_SLOPE_LOOKBACK = 10

# Bars after an OB's candle that are ignored when counting touches: the
# next few bars are the OB's own impulse leg (the smc lib detects OBs as
# the last down candle before a strong up move, so idx+1..idx+SETTLE are
# the impulse continuation; their wicks routinely brush the OB top by a
# tick — that's not a "test", it's the same price action that defined
# the level). Real touches need price to leave the zone, do something
# else, then come back. The raw `touch_events` list in each OB ships
# WITHOUT this filter so the FE can let the user tune it per-cog; the
# server-computed `touch_count` field has this default applied so
# quanthex scoring (which can't see the user's cog) gets a sensible
# default without extra work.
_OB_TOUCH_SETTLE_BARS = 5


def slope_direction(cur: Any, old: Any) -> str | None:
    """ "up" or "down" between two positive values, None when either is missing or equal."""
    if not pd.notna(cur) or not pd.notna(old) or cur <= 0 or old <= 0:
        return None
    if cur > old:
        return "up"
    if cur < old:
        return "down"
    return None


def position_of(price: float, value: Any) -> str | None:
    """ "above" or "below" a positive line value, None when the value is missing."""
    if not pd.notna(value) or value <= 0:
        return None
    return "above" if price > value else "below"


def _ma_slopes(df: pd.DataFrame) -> dict:
    """Direction of each MA over the last _SLOPE_LOOKBACK bars."""
    slopes: dict[str, str] = {}
    if len(df) <= _SLOPE_LOOKBACK:
        return slopes

    last = df.iloc[-1]
    prev = df.iloc[-1 - _SLOPE_LOOKBACK]
    for col in ("ema_21", "sma_50", "sma_100", "sma_200", "vwap"):
        direction = slope_direction(last.get(col), prev.get(col))
        if direction is not None:
            slopes[col] = direction
    return slopes


def _price_position(latest: pd.Series, price: float) -> dict:
    position = {}
    for ma_name, col in [
        ("ema_21", "ema_21"),
        ("sma_50", "sma_50"),
        ("sma_100", "sma_100"),
        ("sma_200", "sma_200"),
    ]:
        val = latest.get(col)
        if not pd.notna(val) or val <= 0:
            continue
        position[ma_name] = "above" if price > val else "below"
    vwap_val = latest.get("vwap")
    if pd.notna(vwap_val) and vwap_val > 0:
        position["vwap"] = "above" if price > vwap_val else "below"
    return position


def _time_at(df: pd.DataFrame, raw_index: Any) -> int | None:
    if raw_index is None or not pd.notna(raw_index):
        return None
    index = int(raw_index)
    if index < 0 or index >= len(df):
        return None
    return int(df.iloc[index]["time"])


def _by_confirmation(items: list[dict]) -> list[dict]:
    return sorted(items, key=lambda item: (item["confirmed_at"], item["origin_at"]))


def _order_blocks(
    df: pd.DataFrame,
    blocks: list[structure.OrderBlock],
    price: float,
    observed_as_of: int,
) -> list[dict]:
    # Emit every order block, mitigated or not. Each row carries three
    # independent state fields so consumers pick their freshness criterion:
    #   * mitigated_wick:  a later bar's wick went past the far edge
    #   * mitigated_close: a later bar's candle body went past the far edge
    #   * touch_count:     number of DISTINCT touch events, contiguous runs
    #                      of later bars whose range intersected the block.
    # Pre-filtering server-side hid blocks that visually look mitigated but
    # have not been wicked all the way through. Let the consumer decide.
    highs_arr = df["high"].to_numpy(dtype=float)
    lows_arr = df["low"].to_numpy(dtype=float)
    n_bars = len(df)

    obs = []
    for block in blocks:
        top, bottom, ob_idx = block.top, block.bottom, block.idx
        if block.kind == 1:
            dist = round((price - top) / price * 100, 3)
        else:
            dist = round((bottom - price) / price * 100, 3)

        # Raw touch events (no settle filter): each entry is a 1-based offset
        # from ob_idx where a contiguous run of later-bar [low..high]
        # intersecting [bottom..top] began. Offsets let a backtest count only
        # the touches up to its own bar. touch_count applies the default
        # settle window for consumers that cannot tune it.
        touch_events: list[int] = []
        if ob_idx + 1 < n_bars:
            fut_lows = lows_arr[ob_idx + 1 :]
            fut_highs = highs_arr[ob_idx + 1 :]
            inside = (fut_lows <= top) & (fut_highs >= bottom)
            if inside.any():
                inside_i = inside.astype(np.int8)
                edges = np.diff(inside_i, prepend=np.int8(0))
                touch_events = [int(i + 1) for i in np.nonzero(edges > 0)[0]]
        touch_count = sum(1 for off in touch_events if off > _OB_TOUCH_SETTLE_BARS)

        origin_at = int(df.iloc[ob_idx]["time"])
        obs.append(
            {
                "type": "bullish" if block.kind == 1 else "bearish",
                "top": top,
                "bottom": bottom,
                "candle_idx": ob_idx,
                "time": origin_at,
                "origin_at": origin_at,
                "confirmed_at": _time_at(df, block.confirmed),
                "observed_as_of": observed_as_of,
                "mitigated_wick_at": _time_at(df, block.mitigated_wick),
                "mitigated_close_at": _time_at(df, block.mitigated_close),
                "distance_pct": dist,
                "mitigated_wick": block.mitigated_wick is not None,
                "mitigated_close": block.mitigated_close is not None,
                "touch_count": touch_count,
                "touch_events": touch_events,
            }
        )
    return obs


def _order_block_view(obs: list[dict]) -> list[dict]:
    # Cap raised from 20 to 40 when mitigated blocks stopped being dropped at
    # the source, so a tighter cap would not silently hide live blocks.
    return sorted(obs, key=lambda x: abs(float(x["distance_pct"])))[:_OB_LIMIT]


def _fvgs(
    df: pd.DataFrame,
    gaps: list[structure.FairValueGap],
    price: float,
    observed_as_of: int,
) -> list[dict]:
    fvgs = []
    for gap in gaps:
        mid = (gap.top + gap.bottom) / 2
        origin_at = int(df.iloc[gap.idx]["time"])
        fvgs.append(
            {
                "type": "bullish" if gap.kind == 1 else "bearish",
                "top": gap.top,
                "bottom": gap.bottom,
                "candle_idx": gap.idx,
                "time": origin_at,
                "origin_at": origin_at,
                "confirmed_at": _time_at(df, gap.confirmed),
                "observed_as_of": observed_as_of,
                "mitigated_at": _time_at(df, gap.mitigated),
                "distance_pct": round(abs(price - mid) / price * 100, 3),
            }
        )
    return fvgs


def _fvg_view(fvgs: list[dict]) -> list[dict]:
    live = [fvg for fvg in fvgs if fvg["mitigated_at"] is None]
    return sorted(live, key=lambda x: float(x["distance_pct"]))[:_FVG_LIMIT]


def _bos_choch(
    df: pd.DataFrame,
    breaks: list[structure.StructureBreak],
    observed_as_of: int,
) -> list[dict]:
    events: list[dict] = []
    for item in breaks:
        origin_at = int(df.iloc[item.idx]["time"])
        events.append(
            {
                "event": item.event,
                "direction": "bullish" if item.direction == 1 else "bearish",
                "level": _safe(item.level),
                "time": origin_at,
                "origin_at": origin_at,
                "confirmed_at": _time_at(df, item.confirmed),
                "broken_at": _time_at(df, item.broken),
                "observed_as_of": observed_as_of,
            }
        )
    return _by_confirmation(events)


def _bos_choch_view(df: pd.DataFrame, events: list[dict]) -> list[dict]:
    # Events confirmed within the trailing window, newest last.
    cutoff = int(df.iloc[max(0, len(df) - _TRAILING_BARS)]["time"])
    recent = [event for event in events if event["confirmed_at"] >= cutoff]
    return recent[-_TRAILING_LIMIT:]


def _swing_levels(
    df: pd.DataFrame,
    swings: list[structure.Swing],
    observed_as_of: int,
) -> list[dict]:
    levels = []
    for swing in swings:
        level = safe_float(swing.level, decimals=None)
        if level is None:
            continue
        origin_at = int(df.iloc[swing.idx]["time"])
        levels.append(
            {
                "type": "high" if swing.kind == 1 else "low",
                "level": level,
                "time": origin_at,
                "origin_at": origin_at,
                "confirmed_at": _time_at(df, swing.confirmed),
                "observed_as_of": observed_as_of,
            }
        )
    return _by_confirmation(levels)


def _swing_view(df: pd.DataFrame, levels: list[dict]) -> list[dict]:
    # Swings whose pivot bar is within the trailing window, newest last.
    cutoff = int(df.iloc[max(0, len(df) - _TRAILING_BARS)]["time"])
    recent = [level for level in levels if level["origin_at"] >= cutoff]
    return recent[-_TRAILING_LIMIT:]
