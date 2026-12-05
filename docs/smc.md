---
title: "SMC and summaries"
description: "wickworks Smart Money Concepts outputs (order blocks, FVGs, BOS/CHoCH, swing and S/R levels, liquidity, sessions, retracements) and the last-bar summaries."
---

# SMC and summaries

Smart Money Concepts (SMC) is a price-action framework that labels zones, levels and structural breaks from OHLC patterns. wickworks reports what the configured algorithms detected in the bars you sent. It does not see orders, and it does not predict whether price will react to a level.

The definitions follow the [`smartmoneyconcepts`](https://github.com/joshyattridge/smart-money-concepts) library 0.0.26. The library labels the whole series at once, and several of its steps use bars that come after the bar they label, so wickworks computes swings, order blocks, BOS/CHoCH, liquidity and retracements with its own point-in-time code ([`structure.py`](https://github.com/psyb0t/docker-wickworks/blob/main/src/wickworks/structure.py)). Each object is decided from the bars up to the bar where it is confirmed, and later bars only fill in state such as mitigation or a sweep. [Differences from the library](#differences-from-the-library) lists every place where the result differs. FVGs come from the library's rule through a numba port ([`smc_fast.py`](https://github.com/psyb0t/docker-wickworks/blob/main/src/wickworks/smc_fast.py)), which the test suite proves matches the library. Support and resistance levels, touch counts and the summaries are wickworks' own code.

Every output on this page needs at least `MIN_BARS` bars (default 50; see [configuration](configuration.md)). For how to request them, see [the indicators object](api.md#the-indicators-object).

## Terms

- **Order block:** the zone of the last opposite-direction candle before a qualifying move, as the algorithm detects it.
- **Fair value gap (FVG):** a three-bar pattern where the first and third bars' wicks do not overlap, leaving a gap.
- **Mitigation:** a later return of price into a zone.
- **Swing high or low:** a local pivot. SMC reads trend from the sequence of swings: higher highs and higher lows up, lower highs and lower lows down.
- **BOS (break of structure):** a break of a swing level in the direction of the current structure.
- **CHoCH (change of character):** a break of a swing level against the current structure. It is not proof of a reversal.
- **Liquidity:** in SMC terms, clusters of equal highs or equal lows, where stop orders are assumed to sit.

## The shared analysis pass

`orderBlocks`, `fvg`, `bosChoch`, `swingLevels`, `srLevels`, `recentRange` and all six summaries read from one analysis of the whole history. wickworks runs it at most once per request, the first time an output needs it. Asking for all of them costs about the same as asking for one.

`liquidity`, `previousHighLow`, `sessions` and `retracements` are computed separately and take parameters.

## Time fields

Structural objects carry three timestamps, all UTC unix seconds, so you can tell where a pattern formed from when it became knowable:

| Field | Meaning |
| --- | --- |
| `originAt` | Time of the bar where the pattern formed (the same value as `time`) |
| `confirmedAt` | Time of the first bar at which the pattern was knowable. `null` when that bar is past the end of your data |
| `observedAsOf` | Time of the last bar you sent, the moment the snapshot describes |

A run on bars 0 to t reports exactly the objects of a run on the full history whose `confirmedAt` is at or before bar t, with the same origin, type and levels. Later bars never remove an object; they only fill in state fields (`mitigatedWickAt`, `mitigatedCloseAt`, `mitigatedAt`, liquidity `Swept` and `End`), and each of those carries the bar where the state changed. The test suite replays many prefixes of synthetic and real bars to check this.

So a backtest can run once on the full history: request `orderBlocks`, `fvg`, `bosChoch` and `swingLevels` with `"history": true`, and at each bar keep only objects whose `confirmedAt` is at or before it, treating a state field as unset while its time is after that bar. Two fields describe the last bar instead: `distancePct` and `touchCount`. Use `touchEvents` offsets to count touches up to your bar. The default views are snapshots of the last bar (nearest first, capped, or limited to a trailing window), so they select objects with knowledge of the last bar and are not for backtests.

## The history parameter

`orderBlocks`, `fvg` (`fvgs`), `bosChoch` and `swingLevels` take one parameter:

| Parameter | Type | Default | Description |
| --- | --- | ---: | --- |
| `history` | boolean | `false` | `true` returns every object in the request in the order it became known (by `confirmedAt`, then `originAt`), with no count cap, trailing window or distance sort. FVGs then include filled gaps, with `mitigatedAt` |

## Differences from the library

- **Swings.** A candidate is the library's pivot, confirmed `swingLength` bars after its bar (15 in the shared analysis pass). The library deletes a swing when a stronger swing of the same type follows it before an opposite one; wickworks keeps the earlier swing in `swingLevels`, because it was already confirmed, and uses the stronger one for structure from the bar it is confirmed. A weaker swing of the same type is dropped, as in the library. The library forces swings on the first and last bars; wickworks does not.
- **BOS/CHoCH.** The four-swing patterns are the library's. `confirmedAt` is the later of the break (`brokenAt`) and the bar that confirmed the fourth swing; the library stamps the break, which can be 20 to 50 bars before the pattern exists. The library also lets a later event delete an earlier one; wickworks only does that for events not yet confirmed.
- **Order blocks.** The block is the library's: the extreme candle between the last swing and the close that broke it. The swing must be confirmed by that close. A block that price broke through and then reclaimed stays listed; the library deletes it. Mitigation on both sides is the bar that went past the edge; the library stamped bullish blocks one bar early.
- **Liquidity.** The band is `rangePercent` times the high-low range of the 500 bars ending where the first swing is confirmed; the library uses the range of every bar you sent. `Level` is the first swing's price instead of the average. `Swept` is `null` instead of `0` when nothing swept the cluster.
- **Retracements.** The leg is built from swings confirmed by each bar, with no forced swing on the last bar, and the value at each bar uses that bar's own high or low. The library uses swings known only later and shifts values by one bar.

## orderBlocks

Every order block found in the submitted history, mitigated or not, with the state you need to apply your own freshness rule. Takes [`history`](#the-history-parameter).

```json
{
  "type": "bearish",
  "top": 1.1762299999999999,
  "bottom": 1.17388,
  "candleIdx": 136,
  "time": 1776834000,
  "originAt": 1776834000,
  "confirmedAt": 1776866400,
  "observedAsOf": 1777593600,
  "mitigatedWickAt": null,
  "mitigatedCloseAt": null,
  "distancePct": 0.097,
  "mitigatedWick": false,
  "mitigatedClose": false,
  "touchCount": 3,
  "touchEvents": [1, 8, 74, 157]
}
```

| Field | Type | Description |
| --- | --- | --- |
| `type` | `"bullish"` or `"bearish"` | Zone direction. Bullish zones sit below price as support, bearish ones above as resistance |
| `top`, `bottom` | number | Zone boundaries |
| `candleIdx` | integer | Zero-based index of the origin bar in your `bars` |
| `time`, `originAt`, `confirmedAt`, `observedAsOf` | integer | See [time fields](#time-fields). `confirmedAt` is the bar whose close broke the swing |
| `mitigatedWick` | boolean | A later bar's low (bullish) or high (bearish) went past the far edge |
| `mitigatedWickAt` | integer or null | Time of that bar |
| `mitigatedClose` | boolean | A later bar's candle body went past the far edge |
| `mitigatedCloseAt` | integer or null | Time of that bar |
| `touchEvents` | array of integers | Each entry is the offset in bars from the origin bar where price entered the zone again after leaving it. `[1, 8]` means the next bar touched the zone, price left, and a new touch started 8 bars after the origin |
| `touchCount` | integer | Entries in `touchEvents` with an offset above 5. The first five bars after the origin are the move that created the block, so wickworks does not count them as tests |
| `distancePct` | number | Signed distance from price to the near edge, in percent of the last close: `(close - top) / close × 100` for bullish blocks, `(bottom - close) / close × 100` for bearish ones. Negative when price is already past that edge |

Blocks are detected when a close goes above the last confirmed swing high (bullish: the candle with the lowest low between the swing and that close) or below the last confirmed swing low (bearish: the candle with the highest high), once per swing. A block stays listed after it is mitigated and after price reclaims it.

By default returns at most 40 blocks, sorted by absolute `distancePct`, nearest first. With `"history": true`, returns every block in confirmation order.

## fvg

Fair value gaps: three-bar patterns where the first and third bars' wicks leave a gap. Also accepted as `fvgs`. Takes [`history`](#the-history-parameter).

| Field | Type | Description |
| --- | --- | --- |
| `type` | `"bullish"` or `"bearish"` | Gap direction |
| `top`, `bottom` | number | Gap boundaries |
| `candleIdx` | integer | Zero-based index of the bar the gap is attributed to |
| `time`, `originAt`, `confirmedAt`, `observedAsOf` | integer | See [time fields](#time-fields). `confirmedAt` is one bar after the origin |
| `mitigatedAt` | integer or null | Time of the first bar, from two bars after the origin, that traded back into the gap. Always `null` in the default view |
| `distancePct` | number | Absolute distance from the last close to the middle of the gap, in percent of the close |

By default returns at most 15 unfilled gaps, nearest first. With `"history": true`, returns every gap in confirmation order, filled ones included.

## bosChoch

Breaks of structure and changes of character confirmed in the last 50 bars. Takes [`history`](#the-history-parameter).

```json
{
  "event": "BOS",
  "direction": "bullish",
  "level": 1.0918,
  "time": 1700125200,
  "originAt": 1700125200,
  "confirmedAt": 1700132400,
  "brokenAt": 1700128800,
  "observedAsOf": 1700200000
}
```

`event` is `"BOS"` or `"CHoCH"`, `direction` is `"bullish"` or `"bearish"`, `level` is the broken swing level (number or `null`), and `time` and `originAt` are the time of that swing. An event needs four alternating confirmed swings and a close beyond the level of the second one, from two bars after that swing on. `brokenAt` is the time of that close. `confirmedAt` is the later of `brokenAt` and the bar that confirmed the fourth swing: the break often comes first, and the event is only knowable once the pattern is.

By default returns the 10 most recently confirmed events, oldest first. With `"history": true`, returns every event in confirmation order.

## swingLevels

Swing highs and lows from the structural pass whose pivot is in the last 50 bars, the raw input SMC builds its trend on. Useful for drawing structure or writing your own break detection. Takes [`history`](#the-history-parameter).

```json
{
  "type": "high",
  "level": 1.17203,
  "time": 1777420800,
  "originAt": 1777420800,
  "confirmedAt": 1777474800,
  "observedAsOf": 1777593600
}
```

`type` is `"high"` or `"low"`. A swing high is a bar whose high is the highest from 14 bars before it to 15 bars after it (lows likewise), so a swing is confirmed 15 bars after its pivot and `confirmedAt` is the time of that bar. Swings closer than 15 bars to the end of your data are not reported yet. A swing stays listed when a more extreme swing of the same type follows it; see [differences from the library](#differences-from-the-library).

By default returns the 10 most recent, oldest first. With `"history": true`, returns every swing in confirmation order.

## srLevels

wickworks' own support and resistance levels. No parameters.

1. Take at most the latest 500 bars.
2. Take pivots from a 7-bar swing detector.
3. Keep a swing high above the last close as resistance, or a swing low below it as support, when bars came within half an ATR (14) of it at least twice, counting touches more than five bars apart.
4. Space kept levels at least three ATR apart.
5. Return up to three levels below price and three above, nearest first.

```json
{
  "level": 1.17547,
  "type": "resistance",
  "distancePct": 0.233,
  "touches": 8
}
```

`type` is `"support"` or `"resistance"`, `touches` is the touch count (at least 2), and `distancePct` is the distance from the last close in percent. Returns an empty array with fewer than 50 bars or when ATR is zero.

## recentRange

The high and low of the last 20 bars next to the high and low of everything you sent. No parameters.

```json
{
  "high": 1.17415,
  "low": 1.16576,
  "periodHigh": 1.18489,
  "periodLow": 1.16548
}
```

## liquidity

Clusters of equal highs or equal lows among swing points. The first swing of a cluster sets a band of `rangePercent` times the high-low range of the 500 bars ending where that swing is confirmed. Each later swing of the same type inside the band joins the earliest open cluster, until a bar reaches the band's outer edge (the sweep).

| Parameter | Type | Default | Description |
| --- | --- | ---: | --- |
| `swingLength` (`swing_length`) | integer | `10` | Swing detection window |
| `rangePercent` (`range_percent`) | number | `0.01` | Band half-width as a fraction of the trailing 500-bar high-low range. At most 1 |

Returns an array, one object per cluster with at least two swings, ordered by `idx`:

| Field | Type | Description |
| --- | --- | --- |
| `idx`, `time`, `originAt` | integer | Bar index and time of the cluster's first swing |
| `confirmedAt` | integer | Time of the bar where the second swing was confirmed, `swingLength` bars after it |
| `observedAsOf` | integer | Time of the last bar you sent |
| `Liquidity` | integer | `1` for swing highs, `-1` for swing lows |
| `Level` | number | Price of the first swing; the band is centered on it |
| `End` | integer | Bar index of the newest swing in the cluster. It grows as swings join, each `swingLength` bars after its own bar |
| `Swept` | integer or null | Bar index of the first bar after the first swing whose high (low) reached the band's outer edge, or `null` |

## previousHighLow

The high and low of the previous completed period, on every bar.

| Parameter | Type | Default | Description |
| --- | --- | ---: | --- |
| `timeFrame` (`time_frame`) | string | `"1D"` | The period length: `15m`, `30m`, `1H`, `4H`, `1D`, `1W` or `1M`. The spellings `15min`, `30min`, `1h`, `4h`, `1d`, `1w` and `1ME` also work |

Periods are fixed UTC buckets, not exchange sessions. Weeks run Monday to Sunday. Despite the name, `timeFrame` has nothing to do with the request's top-level `timeframe` label.

Returns an array of [SMC events](#smc-events), one per bar from the second period on, with `PreviousHigh`, `PreviousLow`, and `BrokenHigh` / `BrokenLow`, which become `1` once a bar in the current period has gone above the previous high or below the previous low.

## sessions

Marks which bars fall inside a fixed UTC clock window.

| Parameter | Type | Default | Description |
| --- | --- | ---: | --- |
| `session` | string | `"London"` | A named window from the table below, or `"Custom"` |
| `startTime` (`start_time`) | `"HH:MM"` | none | UTC start. Required for `"Custom"`, rejected for named windows |
| `endTime` (`end_time`) | `"HH:MM"` | none | UTC end. Required for `"Custom"`, rejected for named windows |

| `session` | UTC window |
| --- | --- |
| `Sydney` | 21:00 to 06:00 |
| `Tokyo` | 00:00 to 09:00 |
| `London` | 07:00 to 16:00 |
| `New York` | 13:00 to 22:00 |
| `Asian kill zone` | 00:00 to 04:00 |
| `London open kill zone` | 06:00 to 09:00 |
| `New York kill zone` | 11:00 to 14:00 |
| `london close kill zone` | 14:00 to 16:00 |

The names are case sensitive, including the lowercase `london close kill zone`. The windows never move for holidays or daylight saving time.

Returns an array of [SMC events](#smc-events), one per bar, with `Active` (`1` inside the window, `0` outside) and the session's running `High` and `Low`.

## retracements

How far price has pulled back from the most recent swing.

| Parameter | Type | Default | Description |
| --- | --- | ---: | --- |
| `swingLength` (`swing_length`) | integer | `10` | Swing detection window |

Returns an array of [SMC events](#smc-events), one per bar. At each bar the leg runs between the last two swings confirmed by that bar.

- `Direction`: `1` when the last swing is a high, `-1` when it is a low, `0` until both a swing high and a swing low are confirmed.
- `CurrentRetracement%`: for `1`, how far the bar's low has come back from the swing high toward the swing low before it, as a percentage of the leg; for `-1`, the same with the bar's high from the swing low. Rounded to one decimal. Above 100 means price is past the start of the leg; below 0 means it is past the end of the leg and no new swing is confirmed there yet.
- `DeepestRetracement%`: the largest value since the leg started, at least 0.

Each bar's values use only that bar and earlier bars, so they do not change when you send more bars. wickworks does not compute Fibonacci levels; compare the percentages with 38.2, 50 or 61.8 yourself if you want them.

## SMC events

`previousHighLow`, `sessions` and `retracements` return arrays of flat objects. Each has `idx` (zero-based bar index) and `time`, plus the library's columns for that output, named as the library names them (so `CurrentRetracement%`, not camelCase). Fields that are `null` for a bar are left out of that object. Numbers are rounded to six decimal places, and flags such as `Active` come out as `1.0` and `0.0`.

## Analysis summaries

Six outputs that describe the last bar, read from the [shared analysis pass](#the-shared-analysis-pass). Use them for a one-call "where are we now" view instead of requesting full series and reading the last value. Only `levels`, `position` and `slope` take parameters, for their VWAP (see below). Numbers are rounded to six decimal places, except `price`.

| Output | Returns |
| --- | --- |
| `price` | The last close, a plain number |
| `levels` | `{ ema21, sma50, sma100, sma200, atr, vwap, donchianUpper, donchianLower, donchianMid }`, each a number or `null` |
| `momentum` | `{ rsi, mfi, macdHist, macdLine, macdSignal, adx, stochK, stochD }`, each a number or `null` |
| `volume` | `{ volRatio, obv, isSpike }`. `volRatio` is the last bar's volume divided by its moving average (number or `null`), `isSpike` is `true` when `volRatio` is above 2 |
| `position` | Whether the last close is `"above"` or `"below"` each of `ema21`, `sma50`, `sma100`, `sma200` and `vwap`. A key is missing when that line has no value yet |
| `slope` | Whether each of the same lines is `"up"` or `"down"` compared with 10 bars earlier. A key is missing when the line has no value at either end or did not change |

The lines behind the summaries use fixed settings: EMA 21, SMA 50, 100 and 200, ATR 14, a daily UTC-anchored VWAP, Donchian 20, RSI 14, MFI 14, MACD 12/26/9, ADX 14 and Stochastic 14/3/3. Run the matching [indicator](indicators.md) with your own parameters if you need different ones.

`levels`, `position` and `slope` take two parameters for their VWAP, with the same meaning as the [`vwap` indicator](indicators.md#vwap)'s `anchor` and `sessionOffset`. Without them the VWAP resets at each UTC midnight.

| Parameter | Type | Default | Description |
| --- | --- | ---: | --- |
| `vwapAnchor` (`vwap_anchor`) | `"D"`, `"W"` or `"M"` | `"D"` | Reset at each UTC day, week or month |
| `vwapSessionOffset` (`vwap_session_offset`) | string or number | `0` | Shift the reset away from UTC midnight. A Go-style duration (`"-5h"`, `"1h30m"`) or a number of seconds |

The moving average under `volRatio` picks its length from the median spacing of your bar times: 200 bars for 1-minute bars, 100 for 5-minute, 60 for 15-minute, 50 for 30-minute, hourly and 4-hour, 200 for daily, 52 for weekly, aiming at about two weeks of history.

`sma200` and its `position` and `slope` entries stay `null` or missing until you send at least 200 bars.

Example with 300 hourly bars:

```json
{
  "price": 1.1727400000000001,
  "levels": {
    "ema21": 1.171421,
    "sma50": 1.16987,
    "sma100": 1.170796,
    "sma200": 1.171686,
    "atr": 0.001253,
    "vwap": 1.1727,
    "donchianUpper": 1.17415,
    "donchianLower": 1.16576,
    "donchianMid": 1.169955
  },
  "momentum": {
    "rsi": 60.91879,
    "mfi": 51.890517,
    "macdHist": 0.000153,
    "macdLine": 0.00116,
    "macdSignal": 0.001006,
    "adx": 28.226202,
    "stochK": 79.810212,
    "stochD": 81.760339
  },
  "volume": {
    "volRatio": 0.725984,
    "obv": -157406.0,
    "isSpike": false
  },
  "position": {
    "ema21": "above",
    "sma50": "above",
    "sma100": "above",
    "sma200": "above",
    "vwap": "above"
  },
  "slope": {
    "ema21": "up",
    "sma50": "up",
    "sma100": "up",
    "sma200": "down",
    "vwap": "up"
  }
}
```
