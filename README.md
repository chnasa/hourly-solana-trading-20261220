# Stabilized Washout + Breadth Weather

[![make.fun · u-vinzsenzo-hourly-solana-trading-5475075b](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b.svg)](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b?utm_source=github&utm_medium=readme&utm_campaign=u-vinzsenzo-hourly-solana-trading-5475075b)
[![rank](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b/chnasa/hourly-solana-trading-20261220/rank.svg)](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b/leaderboard)
[![reward](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b/chnasa/hourly-solana-trading-20261220/reward.svg)](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b)

An hourly Solana trading bot for make.fun's
[Hourly Solana Trading Bot Sprint](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b)
bounty. It trades $10,000 of paper money long-only across seven Solana
assets (FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF) on hourly bars
under the `bars-replay/v1` harness: orders decided on one bar fill at the
next bar's open, with fees, slippage, pool-depth price impact, a 25%
per-position weight cap, and end-of-window flattening.

## Strategy

Cash by default; two sleeves, at most four positions at once, each sized
near the weight cap.

- **Sleeve A — stabilized washout.** A symbol down at least 5% from its
  36-bar high close, dislocated at least 1.3% below the universe median
  return, and no longer making new lows for two bars (the knife has
  stopped) is bought, ranked by dislocation.
- **Sleeve B — breadth weather.** When at least five of seven symbols
  are up over 24 bars and the median symbol is up more than 0.5%, the
  four strongest names that are up at least 0.5% but not yet extended
  past +4% are held near cap size, so a rising window is not surrendered
  to buy-and-hold. Sleeve B exits are wider than sleeve A's.
- **Exits** are explicit: +4% take-profit, a 1% trailing stop armed
  after +2%, a −2.5% hard stop, a 30-bar max hold, breadth breakdown
  (two or fewer symbols up) for sleeve B, and a four-bar cooldown after
  every exit.
- **Guards:** no new entries while the median symbol is falling faster
  than −3.5% over six bars; a pacing fallback guarantees the minimum
  trade count on a short window; every lookback adapts to the bars
  actually seen, so the bot works from a cold start with no warm-up.

The bot is deterministic: no clock, no randomness, no network, fixed
symbol order.

## Run

The harness speaks one JSON line at a time on stdin/stdout
(hello/batch/orders). Run it the way the grader does:

```sh
python3 -P -s main.py
```

`vendor/makefun_bars.py` is the make.fun bars SDK shim copied from the
competition kit; `main.py` is the strategy.

## License

MIT — see [LICENSE](LICENSE).

---

Built for [make.fun](https://make.fun/r/gtbx7haj) — referral code `gtbx7haj`.
