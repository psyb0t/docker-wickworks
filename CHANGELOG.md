# Changelog

All notable changes per release. Versions follow [semver](https://semver.org)
pre-1.0 conventions: minor bumps may include breaking REST changes (called
out explicitly), patch bumps are docs / build / fixes only.

## v0.9.0 (2026-12-06)

- `vwap` takes a new optional `bands` parameter for volume-weighted standard-deviation bands. `true` gives widths 1 and 2, the defaults of the psyb0t MQL library; a list gives up to 5 widths, each above 0 and at most 10. With bands the output is an object with `vwap`, `stdDev` and `bands` (`multiplier`, `upper`, `lower` per width). The deviation is pandas-ta's and the MQL library's: `sqrt(cumsum(volume * (typical - vwap)^2) / cumsum(volume))` per anchor period, with each bar's running VWAP, and it resets with the line, `sessionOffset` included. Without `bands`, or with `false`, `vwap` returns the same plain series as before, so existing requests are unchanged.

## v0.8.0 (2026-12-05)

Point-in-time structure and indicator fixes. This release changes values and the REST contract of several outputs, listed below.

Structure outputs: a run on bars 0 to t now reports exactly the objects of a full run whose `confirmedAt` is at or before bar t, and later bars only fill in state fields with the bar where the state changed. A new test replays prefixes of synthetic and real bars to enforce it. Swings, order blocks, BOS/CHoCH, liquidity and retracements now come from wickworks' own point-in-time code (`structure.py`), which follows the `smartmoneyconcepts` definitions; `smc_fast.py` stays a faithful port of the library, and its parity test is unchanged.

- New `history` parameter on `orderBlocks`, `fvg`/`fvgs`, `bosChoch` and `swingLevels`. With `true` they return every object in confirmation order, without caps, trailing windows or the distance sort. The default views are unchanged in shape and remain last-bar snapshots, not for backtests.
- `bosChoch` (values and contract): `confirmedAt` is now the later of the break and the bar that confirmed the pattern's fourth swing. It was the breaking bar, often 20 to 50 bars before the pattern existed. New field `brokenAt` holds the breaking bar. A confirmed event is no longer deleted by a later one. The default view now lists events confirmed in the last 50 bars instead of events whose swing is in the last 50 bars, so it is often shorter.
- `swingLevels` (values): a swing is no longer deleted when a stronger swing of the same type follows; both stay listed. No swing is forced on the first or last bar.
- `orderBlocks` (values): blocks broken through and then reclaimed stay listed instead of disappearing. A block needs a swing confirmed by the breaking close. `mitigatedWickAt` and `mitigatedCloseAt` for bullish blocks are the bar that went past the edge; they were one bar early.
- `fvg`/`fvgs` (contract): new field `mitigatedAt`, always `null` in the default view.
- `liquidity` (values and contract): the band is `rangePercent` times the high-low range of the 500 bars ending where the cluster's first swing is confirmed, instead of the range of every bar sent, so results no longer change with request length. `Level` is the first swing's price instead of the average. `Swept` is `null` when nothing swept the cluster, instead of `0`. New fields `originAt`, `confirmedAt` and `observedAsOf`; `End` and `Swept` are integers.
- `retracements` (values): legs use only swings confirmed by each bar, with no forced swing on the last bar, so earlier bars no longer change when more bars arrive. Values above 100 or below 0 still occur and mean price is past the start or the end of the leg.

Indicators:

The indicators below now match the psyb0t MQL library, which follows the standard definitions (Bollinger's own, Wilder's, TradingView's defaults). Their values differ from earlier versions; tests compare every bar with ports of that library's Python references.

- `bbands` (values): `std` was ignored and every request used 2. pandas-ta 0.4.71b0 takes `lower_std` and `upper_std`; wickworks now passes the width to both. The deviation is now the population standard deviation (divisor `length`) instead of the sample one, so the bands are narrower by a factor of `sqrt((length - 1) / length)`.
- `squeeze` (values): `bbStd` was ignored for the `on`, `off` and `no` flags for the same reason. The flags are now built from Bollinger Bands with the requested width and the population deviation. `value` is unchanged.
- `kc` (values and contract): Keltner Channels are now the EMA of the close plus and minus `scalar` times Wilder's ATR, as StockCharts and TradingView define them. pandas-ta's `kc` smoothed the true range with an EMA of the channel length. New parameter `atrLength` (`atr_length`, default 10) sets the ATR window; the minimum bar count is now `max(length, atrLength + 1)`.
- `supertrend` (values and contract): now TradingView's Supertrend, with Wilder's ATR seeded from the first `length` true ranges, TradingView's band carry-forward and a flip when the bar's close crosses the active band. pandas-ta used other band rules and flipped on other bars. The default `length` is 10 instead of 7. `value` and `direction` are `null` until the first band, at bar `length - 1`.
- `psar` (values): now TradingView's `ta.sar`: bar 1 starts in the direction of its close against bar 0's, the SAR is clipped to the previous two bars' range, and reversals follow its rules. `af` and `step`/`max` keep their meaning. `reversal` is `1` on bars where the trend flipped, which can include bar 1.
- Default parameters changed to match the psyb0t MQL IndicatorCatalog, so requests that relied on them get different values: `cci` length 20 (was 14), `ema` 50 (was 21), `sma` 21 (was 50), `hma` and `wma` 21 (were 14), `dema` and `tema` 21 (were 10), `supertrend` 10 (was 7). The other catalog defaults (RSI, MACD, Stochastic, StochRSI, ADX, MFI, ATR, Williams %R, Donchian, Bollinger, PSAR, Ichimoku, VWAP) already matched.
- `ichimoku` (values): `chikou` at bar t held the close of bar t + kijun - 1, a value from the future. It now holds the close of bar t, with the first kijun - 1 bars `null`; charts draw it kijun - 1 bars to the left. I kept the output rather than dropping it because each old value is still there, moved to the bar it comes from, and existing requests keep working.
- `natr` (values): now `100 * atr / close` with the same Wilder smoothing as `atr`. It used pandas-ta's EMA-smoothed true range, so it disagreed with `atr`.
- `levels`, `position` and `slope` take `vwapAnchor` (`"D"`, `"W"` or `"M"`) and `vwapSessionOffset`, with the same meaning as the `vwap` indicator's `anchor` and `sessionOffset`. Without them the VWAP still resets at UTC midnight.
- `vwap` refuses an `anchor` other than `"D"`, `"W"` or `"M"` with a 400. Other values used to pass validation and could fail inside pandas-ta with a 500.
- The metadata catalog gives StochRSI its real 0 to 100 scale and 80/20 levels instead of 0 to 1 and 0.8/0.2.

## v0.7.3 (2026-11-27)

- The agent skill declares what it runs and who it talks to: `docker` and `curl`, the HTTP and MCP API at `WICKWORKS_URL`, and no files. It says the instance at `WICKWORKS_URL` is the only host that receives your bars, so it should be on loopback or behind an HTTPS proxy you run. Its description is now quoted, because the unquoted text was not valid YAML front matter.
- On a release, a bare or `:latest` reference to `psyb0t/wickworks` in the ClawHub copy of the skill becomes the release tag and digest. The repository keeps its references.
- The documentation site moved from Jekyll to Docusaurus at the same URLs. A new `docs.yml` workflow builds it on every pull request and publishes it from `main`, `make docs` fails on a broken internal link or anchor, and `make docs-lock` refreshes the pinned dependency lockfile.
- The image publish job runs only on pushes to the default branch. It also sets the Docker Hub repository to public and sets its short description from the GitHub description.
- The project rules in `.agents/rules/` keep only what is specific to this repository.

## v0.7.2 (2026-11-10)

- The documentation is published at [psyb0t.github.io/docker-wickworks](https://psyb0t.github.io/docker-wickworks/). The API reference, every indicator and SMC primitive, MCP, configuration and the architecture moved there from the README, which keeps the quick start.
- The agent skill no longer lists a `slope` indicator, and its setup reference runs a clone with `make run` in the dev image instead of a `make install` target that does not exist.
- CI runs lint and the full test suite, Docker integration tests included, on every branch push. A push to `main` also publishes `psyb0t/wickworks:sha-<commit>`, and a release tag no longer rebuilds the image: it waits for that commit's `main` run to pass and promotes the same image.
- The funding links include Buy Me a Coffee, and `AGENTS.md` plus the project rules in `.agents/rules/` for coding agents are committed.

## v0.7.1 (2026-10-10)

Documentation only. The README's agent integrations section names [peen](https://github.com/psyb0t/peen) as an example of an agent that reads `.agents/skills/`.

## v0.7.0 (2026-09-05)

Input validation and point-in-time correctness. This release contains a
breaking request-schema change.

- Replaced the vendor-specific `tickVolume` and `realVolume` inputs with one
  required `volume` field. Callers choose the activity or volume series before
  sending bars. Legacy volume fields are rejected instead of being silently
  preferred, ignored, or replaced with zero.
- Bars now require finite positive OHLC values, valid candle geometry, a
  finite non-negative volume, and strictly increasing unique UTC timestamps.
- Indicator specifications now reject unknown, malformed, and inconsistent
  parameters before calculation.
- Removed the inert `recentBars` request field from REST and MCP.
- Structural objects now expose origin, confirmation, observation, and
  mitigation timestamps where applicable. This separates where a pattern
  formed from when it became knowable.
- Previous-period high and low now use the immediately completed fixed UTC
  bucket. Weeks run Monday through Sunday. The nested aggregation bucket is
  independent of the top-level chart interval label.
- Session output is documented and validated as fixed UTC clock windows, not
  an exchange calendar or daylight-saving-aware schedule.
- Support and resistance now use a bounded 500-bar evidence window and require
  distinct touches to be at least five bars apart.
- Updated the REST schema, MCP contract, metadata catalog, agent skill, and
  README to describe the actual calculations and their limitations.

## v0.6.8 — 2026-08-01

Infrastructure only. No code in this repo changed — every commit since v0.6.7 touches `.github/workflows/`.

- The pipeline was split: building and publishing stay in `pipeline.yml`, and everything that leaves the host now lives beside it in `mirror-and-archive.yml`.
- The repo is mirrored to Codeberg as well as GitLab.
- It is archived to the Wayback Machine, Software Heritage and archive.org.
- Issues opened on either mirror are copied back to GitHub every six hours, and closed here when the original closes.
- Pull requests are switched off on the mirrors: they are force-pushed from GitHub, so anything merged there would be destroyed by the next sync. Issues and forking stay enabled.

## v0.6.7 — 2026-07-27

- Fixed the README's `## Agent integrations` → Codex subsection: it told readers to run `codex plugin marketplace add psyb0t/agents` and then stopped, never showing the actual install command. Added `codex plugin add wickworks@psyb0t`.
- Clarified that the skill's invocation form depends on how Codex picked it up: installed via the marketplace it's `$wickworks:wickworks`; picked up automatically from a repo's own `.agents/skills/` (no install needed) it's plain `$wickworks`.

## v0.6.6 — 2026-07-27

- Added `.agents/.claude-plugin/plugin.json` and `.agents/.codex-plugin/plugin.json` — makes the existing `.agents/skills/wickworks` skill and `.agents/plugins/wickworks` MCP bridge installable natively via `claude plugin install wickworks@psyb0t` and `codex plugin marketplace add psyb0t/agents`. The Claude Code manifest declares `userConfig` for the wickworks URL and optional bearer token so the client prompts for them instead of requiring manual env exports.
- Added a **README** `## Agent integrations` section (with Table of Contents entry) documenting the Claude Code, Codex, and OpenClaw install paths, including the `openclaw plugins install clawhub:@psyb0t/wickworks` MCP bridge line.

## v0.6.5 — 2026-07-27

- Added a GitHub Actions CI status badge to the README.

## v0.6.4 — 2026-07-27

- Added self-hosted version and license badges plus a Docker Hub pulls badge; wired a badges job into pipeline.yml.

## v0.6.3 — 2026-07-26

- Shortened `server.json`'s `description` to ≤100 chars — the official MCP Registry rejects longer ones (HTTP 422). No behavior change; completes the v0.6.2 registry listing.

## v0.6.2 — 2026-07-26

Listed on the official MCP Registry — no behavior or API change.

- Added `server.json` — published to the official Model Context Protocol Registry (`registry.modelcontextprotocol.io`) as `io.github.psyb0t/wickworks`, pointing at the `psyb0t/wickworks` Docker image (Streamable-HTTP MCP at `:8000/mcp`). Ownership is proven by an `io.modelcontextprotocol.server.name` LABEL on the runtime image; publishing runs on tag pushes via GitHub OIDC (secretless). Also added a `glama.json` maintainer claim. The MCP/REST surface itself is unchanged.

## v0.6.1 — 2026-07-26

Third-party license notices. Documentation only, no behavior change.

- Added `THIRD_PARTY.md` + `LICENSES/` documenting the MIT-licensed smart-money-concepts port used in the SMC indicator (© 2020 NeuralNine). The project's own code stays WTFPL.

## v0.6.0 — 2026-07-25

MCP server — everything the REST API does is now also available over the Model Context Protocol.

- **New streamable-HTTP MCP server mounted at `/mcp`** (same process, stateless). Tools mirror the REST surface: `health`, `list_indicators` (the registered indicator types), `metadata` (the output-path catalog), and `compute` (bars + an indicator selection in, primitives out — the same envelope as `POST /`). The MCP transport's DNS-rebinding Host check is disabled so the endpoint works behind any hostname / reverse proxy; gate access at your proxy. See `src/wickworks/mcp_server.py` + the mount in `src/wickworks/server.py`.
- **Agent skill + plugin.** Added `.agents/skills/wickworks/` (documents the REST + MCP surface, the indicator catalog, and setup) and the `@psyb0t/wickworks` OpenClaw plugin (`.agents/plugins/wickworks/`) — a thin stdio↔HTTP bridge to `/mcp/`. CI now publishes both to ClawHub on tag pushes.
- New dependency `mcp==1.27.1` (exact-pinned, within the supply-chain `exclude-newer` gate).
- README gains an **MCP** section; the test suite gains `tests/test_mcp.py` (contract tests through the mounted MCP app). No change to the REST API surface.

## v0.5.2 — 2026-06-08

Republish of v0.5.1. No source changes — pyproject version bump only.

- The `v0.5.1` tag on remote points at an intermediate commit that
  was missing ~98 lines of the touch_events / touch_count work the
  v0.5.1 entry below describes. The complete code did land on `main`
  (commit `53f1ecf`) but the tag was not re-pointed (force-moving a
  published tag would have left the previous Docker image cached at
  the same name).
- v0.5.2 re-tags `main` at the complete code so the published Docker
  image and the v0.5.1 entry below match. Consumers pinning to
  `v0.5.1` need to switch to `v0.5.2` to pick up the missing logic.

## v0.5.1 — 2026-06-08

Per-OB `touch_count` + raw `touch_events` for trader-eye freshness.

- Adds `touch_events: list[int]` per OB: the 1-based bar offsets from
  the OB candle where a contiguous run of later-bar [low..high]
  intersected the OB's [bottom..top] BEGAN. Each in-and-out of the
  zone = one entry. Raw list lets the chart frontend apply a user-
  tunable settle window without having to recompute server-side.
- Adds `touch_count: int` per OB: the same data, with the default
  settle window applied (`_OB_TOUCH_SETTLE_BARS = 5` — touches at
  offset 1..5 are dropped as OB-own-impulse continuation). Consumers
  that can't see the FE cog (quanthex scoring) read this directly.
- Captures the trader's "price already tested this zone N times"
  intuition. Neither lib mitigation flag does — the lib only fires
  on invalidating breaks (price PAST the zone in the wrong direction),
  not on entries/exits.
- Cost: one numpy slice + diff per OB to detect rising edges. Sub-ms.
- Additive — existing flags + cap unchanged.

## v0.5.0 — 2026-06-07

Surface both mitigation criteria for SMC order blocks.

- Order block extraction no longer drops mitigated OBs at the source.
  Every OB the smc lib detects now ships through, each tagged with two
  flags so the consumer can pick its own freshness criterion:
  - `mitigatedWick` — a later bar's wick fully traversed the zone
    (the loose, lib-default criterion that was the previous filter)
  - `mitigatedClose` — a later bar's close crossed into/through the
    zone (the stricter criterion most SMC traders read by eye)
- Runs `smc.ob` twice internally (one pass per `close_mitigation` value)
  to derive both flags; OB type/top/bottom/origin bar stay identical
  between the passes.
- `_order_blocks` cap raised 20 → 40 since we no longer pre-filter — a
  tighter cap would silently drop signals consumers might still want.
- **Breaking for FE renderers that assumed all OBs were live.** Filter
  on `mitigatedClose === false` for the strict-fresh view, or on
  `mitigatedWick === false` for the legacy behavior.
- Quanthex scoring continues to gate on `mitigated_wick` (unchanged
  semantics); the new flag is purely additive for chart overlays.

## v0.4.0 — 2026-05-30

Human-readable metadata catalog + GET /metadata endpoint.

- Adds `GET /metadata` returning a static catalog of every indicator,
  signal, and level the compute endpoint emits, with human labels,
  descriptions, interpretation hints, units, and categories. Consumers
  fetch once on startup; cache invalidates on version bump.
- Includes `lookup(path)` helper with three-tier fallback
  (exact → strip array indices → bare leaf) so dynamic dot-paths like
  `retracements[42].Direction` or `prevTimeframe.rsi` still resolve.
- Covers all ~70 top-level registry indicators plus nested object
  fields for SMC events, retracements, sessions, and divergences.
- 321 unit tests passing (11 new metadata tests).
- Backwards compatible — no schema changes to the compute response.

## v0.3.3 — 2026-05-22

Single source of truth for version.

- Drops the hardcoded `__version__` literal in
  `src/wickworks/__init__.py` in favour of
  `importlib.metadata.version("wickworks")`. `pyproject.toml` is now the
  only place a release number lives, so the `/health` endpoint can't
  drift from the tag again the way it did between v0.3.1 and v0.3.2.
- No runtime behavior change.

## v0.3.2 — 2026-05-20

Filter ±Inf/NaN from JSON output; preserve crypto micro-cap precision.

- Hardens the JSON output path: indicator series and SMC events route
  through `safe_float` so ±Inf / NaN never reach FastAPI (previously
  crashed the response with HTTPException 500 on symbols whose
  internals divided by zero, e.g. neousd, flwusd). `analyze()` bails
  early on a degenerate last-bar close to avoid the downstream
  divide-by-price storm.
- `safe_float` gets a `decimals=None` opt-out so crypto prices below
  `1e-6` (SHIB / PEPE / micro-caps down to ~1e-15) are no longer
  silently floored to zero by the default 6-decimal round, which
  previously caused the `price > 0` guard to bail on perfectly valid
  symbols.
- Bug-fix only — no API shape change. 310 unit tests pass.

## v0.3.1 — 2026-05-15

Tighten Bar volume validation; drop alias doc surface.

- Stricter input validation on the `Bar` schema: `volume` must be
  a finite, non-negative number; rejects NaN, ±Inf, negative values
  with a clear 400 instead of silently propagating into indicator
  internals.
- Drops the secondary alias docs from the README — the canonical
  field names are the documented surface.

## v0.3.0 — 2026-05-10

Primitives-only purification.

- Removed every legacy "computed signal" the early prototype shipped
  with — scores, weighted composites, derived buckets. Wickworks is
  now strictly bars-in → indicators + SMC objects out. Downstream
  consumers (quanthex) own all scoring logic.
- **Breaking.** Response no longer includes the score/composite top-
  level keys that v0.2 shipped; callers must compute their own.
- 287 unit tests passing.

## v0.2.0 — 2026-04-28

Initial public-ish release with full SMC coverage.

- Adds order blocks, FVGs, swing H/L, BOS/CHoCH, liquidity pools,
  previous H/L, sessions, retracements.
- FastAPI server + `/compute` POST endpoint.

## v0.1.0 — 2026-04-15

Initial scaffold.

- Bar schema, basic indicator surface (RSI, MACD, MA family).
- FastAPI server skeleton.
