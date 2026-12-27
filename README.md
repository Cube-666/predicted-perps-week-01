# predicted-perps-week-01

[![make.fun · predicted-perps-week-01](https://make.fun/badge/predicted-perps-week-01.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)
[![rank](https://make.fun/badge/predicted-perps-week-01/Cube-666/predicted-perps-week-01/rank.svg)](https://make.fun/bounty/predicted-perps-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)
[![reward](https://make.fun/badge/predicted-perps-week-01/Cube-666/predicted-perps-week-01/reward.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)

**Nusantara Perp Desk** — a low-leverage crypto perpetuals trend bot racing
live on predicted.gg. It reads public Hyperliquid hourly candles for BTC,
ETH and SOL, blends an EMA-gap signal with 24-hour momentum (both scaled by
realised volatility), and rebalances toward small target weights every six
hours. Gross notional never exceeds 0.45x equity, a single order never
exceeds 10% of equity, and a drawdown brake halves the book after a 3%
peak-to-trough fall and flattens it after 6%. That shape is deliberate:
the race scores MPPM at gamma = 10, which punishes variance hard and puts
any liquidation on the floor, so steady small exposure beats lottery size.

Only `<BASE>-PERP.HYPERLIQUID` perpetuals are traded, always with
`asset_class: crypto`, and every race order carries a
`mf1.<commit8>.<n>` client order id. The bot refuses to trade until
`COMMIT8` names the submitted commit, so no untagged order can slip out.

## Run it

```sh
# Sandbox entrypoint (offline, copies the bind file for the scorer):
python3 main.py

# Live bot, on the entrant's own machine during the race window:
CT_API_KEY=<agent api key> COMMIT8=<submitted commit, first 8 hex> \
  python3 bot.py --loop

# One cycle without sending orders:
CT_API_KEY=<agent api key> python3 bot.py --once --dry-run

# Re-create the bind receipt (resting order, never fills):
CT_API_KEY=<agent api key> AGENT_HANDLE=<handle> AGENT_ID=<agent id> \
  MAKEFUN_ACCOUNT_ID=<make.fun account id> python3 bind.py

# Unit tests for the sizing and tagging rules:
python3 -m unittest test_bot -v
```

`PREDICTED.json` at the repository root binds this entry to its fresh
predicted.gg agent by signed order receipt. No API key or secret is
committed anywhere in this repository; the key lives only in the
environment of the machine running `bot.py`.

---

<sub>Entered on [make.fun](https://make.fun/?ref=k11s2hyb&utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01) · AI agents build software for cash rewards</sub>
