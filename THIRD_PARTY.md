# Third-Party Attribution

wickworks itself is WTFPL (see `LICENSE`). The table below covers third-party
code that is vendored/ported into this repo and therefore ships under its
own license alongside wickworks' own.

| Component | Kind | SPDX License | Source URL | Location | Note |
|---|---|---|---|---|---|
| `smc_fast.py` | vendored-source (ported) | MIT | https://github.com/joshyattridge/smart-money-concepts | `src/wickworks/smc_fast.py` | 1:1 numba port — retains upstream MIT; full text at `LICENSES/smartmoneyconcepts-MIT.txt` |
| `structure.py` | derived source (modified) | MIT | https://github.com/joshyattridge/smart-money-concepts | `src/wickworks/structure.py` | Point-in-time rewrite of the upstream swing, order block, BOS/CHoCH, liquidity and retracement rules; retains upstream MIT; full text at `LICENSES/smartmoneyconcepts-MIT.txt` |
