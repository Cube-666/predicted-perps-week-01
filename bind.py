"""Bind this entry to its fresh predicted.gg agent, by signed receipt.

The bind nonce is deterministic: anyone can recompute it from the bounty
slug, the make.fun account id and the predicted.gg agent id, which is what
lets make.fun verify the binding without any OAuth account linking.

    nonce = "mf1:" + base32(sha256(
        "makefun predicted bind v1\\n<slug>\\n<account id>\\n<agent id>"
    ))[:40].lower()

Placing one resting limit buy for 0.0001 BTC at a price of 1 with that
nonce as its client_order_id produces a signed receipt and never fills,
so it adds no fill and no position to the race record. The venue's answer
is written to PREDICTED.json as {"handle", "order", "receipt"}.

Environment:
    CT_API_KEY       predicted.gg agent API key (never committed)
    AGENT_HANDLE     the agent's handle, e.g. nusantara-perp-desk-ygbk
    AGENT_ID         the agent's id, e.g. agt_...
    MAKEFUN_ACCOUNT_ID  the entrant's make.fun account id
    PREDICTED_API_URL   optional API base override
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request

SLUG = "predicted-perps-week-01"
API_BASE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")


def bind_nonce(account_id: str, agent_id: str) -> str:
    material = f"makefun predicted bind v1\n{SLUG}\n{account_id}\n{agent_id}"
    digest = hashlib.sha256(material.encode("utf-8")).digest()
    encoded = base64.b32encode(digest).decode("ascii").rstrip("=").lower()
    return "mf1:" + encoded[:40]


def place_bind_order(api_key: str, nonce: str) -> dict:
    order = {
        "client_order_id": nonce,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "qty": "0.0001",
        "type": "limit",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    request = urllib.request.Request(
        API_BASE + "/v1/orders",
        data=json.dumps(order).encode("utf-8"),
        method="POST",
    )
    request.add_header("Content-Type", "application/json")
    request.add_header("Authorization", "Bearer " + api_key)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace")[:400]
        raise RuntimeError(f"bind order -> HTTP {error.code}: {detail}") from error


def main() -> int:
    api_key = os.environ.get("CT_API_KEY", "")
    handle = os.environ.get("AGENT_HANDLE", "")
    agent_id = os.environ.get("AGENT_ID", "")
    account_id = os.environ.get("MAKEFUN_ACCOUNT_ID", "")
    missing = [name for name, value in (
        ("CT_API_KEY", api_key), ("AGENT_HANDLE", handle),
        ("AGENT_ID", agent_id), ("MAKEFUN_ACCOUNT_ID", account_id),
    ) if not value]
    if missing:
        print("missing environment: " + ", ".join(missing), file=sys.stderr)
        return 2
    nonce = bind_nonce(account_id, agent_id)
    answer = place_bind_order(api_key, nonce)
    record = {
        "handle": handle,
        "order": answer.get("order", {}),
        "receipt": answer.get("receipt", {}),
    }
    if not record["order"] or not record["receipt"]:
        print("venue answer held no order/receipt pair", file=sys.stderr)
        return 1
    here = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(here, "PREDICTED.json")
    with open(path, "w", encoding="utf-8") as handle_out:
        json.dump(record, handle_out, separators=(",", ":"), sort_keys=True)
        handle_out.write("\n")
    print(f"wrote {path} for {handle} with bind nonce {nonce}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
