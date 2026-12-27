"""Nusantara Perp Desk: a low-leverage crypto perpetuals trend bot.

The bot runs on the entrant's own machine during the predicted.gg race
window. It reads public Hyperliquid candle data (no key required), turns a
slow hourly trend into small target weights for BTC, ETH and SOL perpetuals,
and rebalances on predicted.gg at most once every six hours.

Design choices follow the scoring rule, MPPM with gamma = 10, which punishes
variance hard and scores a liquidation at the floor:

* gross notional is capped well under 1x equity (0.45x at most), so a
  liquidation is effectively out of reach and daily swings stay small;
* each single order is capped at 10% of equity, inside the venue's 25% cap;
* a drawdown brake halves targets after a 3% peak-to-trough fall and
  flattens the book after 6%;
* only ``<BASE>-PERP.HYPERLIQUID`` symbols with ``asset_class: crypto`` are
  ever sent, so no spot fill can put the entry out of class;
* every race order is tagged ``mf1.<commit8>.<n>`` and the bot refuses to
  trade at all until COMMIT8 names the submitted commit.

Environment:
    CT_API_KEY     predicted.gg agent API key (never committed)
    COMMIT8        first 8 hex chars of the submitted commit SHA
    PREDICTED_API_URL  optional API base override
    BOT_STATE      optional path for the local counter/peak state file
    BOT_INTERVAL_SECONDS  rebalance interval, default 21600 (6 hours)

Usage:
    python3 bot.py --once            one rebalance cycle, then exit
    python3 bot.py --loop            rebalance every interval until stopped
    python3 bot.py --once --dry-run  print the plan, send no orders
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

API_BASE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
HYPERLIQUID_INFO = "https://api.hyperliquid.xyz/info"
ASSETS = ("BTC", "ETH", "SOL")
GROSS_CAP = 0.45            # max total |notional| as a fraction of equity
ASSET_CAP = 0.20            # max |notional| per asset, fraction of equity
ORDER_CAP = 0.10            # max single order, fraction of equity
MIN_TRADE_USD = 600.0       # smallest rebalance worth a fill
STEP = 0.02                 # target weights are quantised to 2% of equity
DEFAULT_INTERVAL = 6 * 60 * 60
COMMIT8_RE = re.compile(r"^[0-9a-f]{8}$")


# --------------------------------------------------------------------------
# Small HTTP helpers (standard library only)
# --------------------------------------------------------------------------

def http_json(method: str, url: str, payload=None, api_key: str | None = None):
    """JSON request with a few retries on transient network failures.

    Retrying an order POST is safe here: client_order_id is the venue's
    idempotency key, so a repeated send answers the first order instead
    of placing a second one.
    """
    # requests handles these venues' chunked/gzip bodies reliably where
    # urllib short-reads; fall through to urllib when it is unavailable.
    try:
        import requests
    except ImportError:
        requests = None
    if requests is not None:
        headers = {"Content-Type": "application/json",
                   "User-Agent": "nusantara-perp-desk/1.0"}
        if api_key:
            headers["Authorization"] = "Bearer " + api_key
        last_error = None
        for attempt in range(4):
            try:
                resp = requests.request(method, url, json=payload,
                                        headers=headers, timeout=30)
                if resp.status_code in (429, 502, 503, 504) and attempt < 3:
                    last_error = RuntimeError(f"HTTP {resp.status_code}")
                    time.sleep(2 ** attempt)
                    continue
                if resp.status_code >= 400:
                    raise RuntimeError(
                        f"{method} {url} -> HTTP {resp.status_code}: "
                        f"{resp.text[:400]}")
                return resp.json() if resp.content else {}
            except RuntimeError:
                raise
            except Exception as error:
                last_error = error
                if attempt == 3:
                    raise
                time.sleep(2 ** attempt)
        raise RuntimeError(f"{method} {url} failed: {last_error}")
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    last_error: Exception | None = None
    for attempt in range(4):
        request = urllib.request.Request(url, data=data, method=method)
        request.add_header("Content-Type", "application/json")
        request.add_header("User-Agent", "nusantara-perp-desk/1.0")
        if api_key:
            request.add_header("Authorization", "Bearer " + api_key)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                raw = response.read()
            return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:400]
            if error.code not in (429, 502, 503, 504) or attempt == 3:
                raise RuntimeError(
                    f"{method} {url} -> HTTP {error.code}: {detail}") from error
            last_error = error
        except Exception as error:  # dropped connection, timeout, short read
            last_error = error
            if attempt == 3:
                raise
        time.sleep(2 ** attempt)
    raise RuntimeError(f"{method} {url} failed: {last_error}")


def as_float(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


# --------------------------------------------------------------------------
# Market data: public Hyperliquid candles, no key
# --------------------------------------------------------------------------

def fetch_closes(coin: str, hours: int = 96) -> list[float]:
    """Hourly closes for one coin, oldest first; empty list on any failure."""
    now_ms = int(time.time() * 1000)
    payload = {
        "type": "candleSnapshot",
        "req": {
            "coin": coin,
            "interval": "1h",
            "startTime": now_ms - hours * 3600 * 1000,
            "endTime": now_ms,
        },
    }
    try:
        rows = http_json("POST", HYPERLIQUID_INFO, payload)
    except Exception as error:  # a dead feed must never crash the loop
        print(f"price feed {coin}: {error}", flush=True)
        return []
    closes = [as_float(row.get("c")) for row in rows if isinstance(row, dict)]
    return [price for price in closes if price > 0]


def ema(values: list[float], span: int) -> float:
    if not values:
        return 0.0
    weight = 2.0 / (span + 1)
    result = values[0]
    for value in values[1:]:
        result = weight * value + (1.0 - weight) * result
    return result


def trend_score(closes: list[float]) -> float:
    """Trend strength in [-1, 1] from EMA gap plus 24h momentum.

    The EMA gap is scaled by a typical hourly volatility so a quiet drift
    and a violent spike do not size the same; momentum confirms direction.
    """
    if len(closes) < 30:
        return 0.0
    fast = ema(closes, 12)
    slow = ema(closes, 48)
    returns = [math.log(b / a) for a, b in zip(closes[-49:], closes[-48:]) if a > 0]
    if not returns:
        return 0.0
    mean = sum(returns) / len(returns)
    variance = sum((r - mean) ** 2 for r in returns) / len(returns)
    hourly_vol = max(math.sqrt(variance), 0.0015)
    gap_z = math.log(fast / slow) / (hourly_vol * 6.0) if slow > 0 else 0.0
    day = closes[-25] if len(closes) >= 25 else closes[0]
    momentum_z = math.log(closes[-1] / day) / (hourly_vol * math.sqrt(24.0))
    blended = 0.65 * gap_z + 0.35 * momentum_z
    return max(-1.0, min(1.0, math.tanh(blended)))


def quantise(weight: float) -> float:
    # Floor toward zero, never round up: quantising must not push a weight
    # past the per-asset or gross cap it was just scaled to fit.
    return math.copysign(math.floor(abs(weight) / STEP + 1e-9) * STEP, weight)


def target_weights(scores: dict[str, float], brake: float) -> dict[str, float]:
    """Map trend scores to signed target weights under the gross cap.

    A minimum 4%-of-equity starter in the trend direction (long when the
    signal is exactly flat) guarantees the first cycle opens all three
    legs, which is how the entry banks its early fills. Weak signals stay
    small; strong ones scale up to the per-asset cap.
    """
    weights: dict[str, float] = {}
    for coin in ASSETS:
        score = scores.get(coin, 0.0)
        if abs(score) < 0.08:
            weight = 0.04
        else:
            weight = math.copysign(0.04 + 0.16 * abs(score), score)
        weights[coin] = quantise(max(-ASSET_CAP, min(ASSET_CAP, weight)) * brake)
    gross = sum(abs(w) for w in weights.values())
    if gross > GROSS_CAP:
        scale = GROSS_CAP / gross
        weights = {coin: quantise(w * scale) for coin, w in weights.items()}
    return weights


# --------------------------------------------------------------------------
# predicted.gg account state, parsed defensively
# --------------------------------------------------------------------------

def read_equity(api_key: str) -> float:
    account = http_json("GET", API_BASE + "/v1/account", api_key=api_key)
    queue = [account]
    while queue:
        node = queue.pop(0)
        if isinstance(node, dict):
            for key in ("equity", "equity_usd", "account_equity", "net_liquidation"):
                if key in node and as_float(node[key]) > 0:
                    return as_float(node[key])
            queue.extend(node.values())
        elif isinstance(node, list):
            queue.extend(node)
    raise RuntimeError("could not find equity in /v1/account response")


def read_positions(api_key: str) -> dict[str, float]:
    """Signed quantity per base coin for our three perpetuals only."""
    body = http_json("GET", API_BASE + "/v1/positions", api_key=api_key)
    if isinstance(body, dict):
        rows = body.get("items", body.get("positions", []))
    else:
        rows = body
    held: dict[str, float] = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        symbol = str(row.get("symbol", ""))
        for coin in ASSETS:
            if symbol == f"{coin}-PERP.HYPERLIQUID":
                qty = 0.0
                for key in ("qty", "quantity", "size", "position_qty", "net_qty"):
                    if key in row:
                        qty = as_float(row[key])
                        break
                side = str(row.get("side", "")).lower()
                if side in ("short", "sell") and qty > 0:
                    qty = -qty
                held[coin] = qty
    return held


# --------------------------------------------------------------------------
# Local state: order counter and equity peak survive restarts
# --------------------------------------------------------------------------

@dataclass
class State:
    counter: int = 0
    peak_equity: float = 0.0
    cycles: int = 0

    @classmethod
    def load(cls, path: str) -> "State":
        try:
            with open(path, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
            return cls(int(raw["counter"]), float(raw["peak_equity"]), int(raw["cycles"]))
        except Exception:
            return cls()

    def save(self, path: str) -> None:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(
                {"counter": self.counter, "peak_equity": self.peak_equity,
                 "cycles": self.cycles},
                handle,
            )
        os.replace(tmp, path)


def brake_factor(equity: float, peak: float) -> float:
    """1.0 normally, 0.5 after a 3% drawdown, 0.0 (flatten) after 6%."""
    if peak <= 0:
        return 1.0
    drawdown = 1.0 - equity / peak
    if drawdown >= 0.06:
        return 0.0
    if drawdown >= 0.03:
        return 0.5
    return 1.0


# --------------------------------------------------------------------------
# One rebalance cycle
# --------------------------------------------------------------------------

def plan_orders(weights, held, prices, equity):
    """Signed USD deltas per coin, honouring the per-order cap.

    Every leg whose delta clears MIN_TRADE_USD trades. If none does, the
    leg furthest from target still gets a minimum-size nudge toward its
    target, so a six-hour cycle reliably produces a fill and the week
    clears the ten-fill gate with room to spare.
    """
    deltas: dict[str, float] = {}
    for coin in ASSETS:
        price = prices.get(coin, 0.0)
        if price <= 0:
            continue
        current_usd = held.get(coin, 0.0) * price
        delta = weights.get(coin, 0.0) * equity - current_usd
        cap = ORDER_CAP * equity
        delta = max(-cap, min(cap, delta))
        if abs(delta) >= MIN_TRADE_USD:
            deltas[coin] = delta
    if not deltas:
        candidates = [c for c in ASSETS if prices.get(c, 0.0) > 0]
        if candidates:
            coin = max(
                candidates,
                key=lambda c: abs(weights.get(c, 0.0) * equity
                                  - held.get(c, 0.0) * prices[c]),
            )
            gap = weights.get(coin, 0.0) * equity - held.get(coin, 0.0) * prices[coin]
            deltas[coin] = math.copysign(MIN_TRADE_USD, gap if gap else 1.0)
    return deltas


def place_order(api_key: str, commit8: str, counter: int, coin: str,
                delta_usd: float, price: float) -> dict:
    # Venue qty increments: BTC 0.0001, ETH 0.001, SOL 0.01 — round down
    # to a whole step or the order is refused (qty_increment).
    step = {"BTC": 0.0001, "ETH": 0.001, "SOL": 0.01}[coin]
    qty = math.floor(abs(delta_usd) / price / step) * step
    if qty <= 0:
        raise RuntimeError(f"{coin} delta too small for one qty step")
    order = {
        "client_order_id": f"mf1.{commit8}.{counter}",
        "symbol": f"{coin}-PERP.HYPERLIQUID",
        "asset_class": "crypto",
        "side": "buy" if delta_usd > 0 else "sell",
        "qty": f"{qty:.6f}".rstrip("0").rstrip(".") or "0",
        "type": "market",
        "time_in_force": "gtc",
    }
    return http_json("POST", API_BASE + "/v1/orders", order, api_key=api_key)


def run_cycle(api_key: str, commit8: str, state: State, state_path: str,
              dry_run: bool) -> int:
    equity = read_equity(api_key)
    state.peak_equity = max(state.peak_equity, equity)
    brake = brake_factor(equity, state.peak_equity)
    closes = {coin: fetch_closes(coin) for coin in ASSETS}
    prices = {coin: rows[-1] for coin, rows in closes.items() if rows}
    if len(prices) < len(ASSETS):
        # Candle history failed for some coin: fall back to the public
        # mid-price snapshot so the leg can still size and trade, with a
        # flat trend score for that coin this cycle.
        try:
            mids = http_json("POST", HYPERLIQUID_INFO, {"type": "allMids"})
            for coin in ASSETS:
                if coin not in prices and as_float(mids.get(coin)) > 0:
                    prices[coin] = as_float(mids[coin])
        except Exception as error:
            print(f"mid-price fallback failed: {error}", flush=True)
    scores = {coin: trend_score(rows) for coin, rows in closes.items()}
    weights = target_weights(scores, brake)
    held = read_positions(api_key)
    deltas = plan_orders(weights, held, prices, equity)
    state.cycles += 1
    print(
        f"cycle {state.cycles}: equity={equity:.2f} brake={brake} "
        f"scores={ {c: round(s, 3) for c, s in scores.items()} } "
        f"weights={ {c: round(w, 3) for c, w in weights.items()} } "
        f"deltas_usd={ {c: round(d, 2) for c, d in deltas.items()} }",
        flush=True,
    )
    sent = 0
    for coin, delta in deltas.items():
        state.counter += 1
        if dry_run:
            print(f"  dry-run mf1.{commit8 or 'xxxxxxxx'}.{state.counter} "
                  f"{coin} delta=${delta:.2f}", flush=True)
            continue
        try:
            answer = place_order(api_key, commit8, state.counter, coin,
                                 delta, prices[coin])
            order = answer.get("order", answer) if isinstance(answer, dict) else {}
            print(f"  mf1.{commit8}.{state.counter} {coin} delta=${delta:.2f} "
                  f"status={order.get('status', 'accepted')}", flush=True)
            sent += 1
        except Exception as error:
            # One refused leg must not stop the others or the loop.
            print(f"  {coin} order failed: {error}", flush=True)
    state.save(state_path)
    return sent


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Nusantara Perp Desk bot")
    parser.add_argument("--once", action="store_true", help="one cycle, then exit")
    parser.add_argument("--loop", action="store_true", help="run every interval")
    parser.add_argument("--dry-run", action="store_true", help="send no orders")
    args = parser.parse_args(argv)

    api_key = os.environ.get("CT_API_KEY") or os.environ.get("PREDICTED_API_KEY", "")
    commit8 = os.environ.get("COMMIT8", "").strip().lower()
    if not api_key:
        print("CT_API_KEY is not set; refusing to run", file=sys.stderr)
        return 2
    if not args.dry_run and not COMMIT8_RE.match(commit8):
        print("COMMIT8 must be the first 8 hex chars of the submitted commit; "
              "refusing to trade untagged", file=sys.stderr)
        return 2
    state_path = os.environ.get("BOT_STATE", "bot-state.json")
    state = State.load(state_path)
    interval = int(os.environ.get("BOT_INTERVAL_SECONDS", DEFAULT_INTERVAL))

    while True:
        try:
            run_cycle(api_key, commit8, state, state_path, args.dry_run)
        except Exception as error:
            print(f"cycle failed: {error}", flush=True)
            if not args.loop:
                return 1
        if not args.loop:
            return 0
        time.sleep(max(60, interval))


if __name__ == "__main__":
    sys.exit(main())
