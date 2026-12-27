"""Sandbox entrypoint for the Nusantara Perp Desk entry.

The grader runs this file offline with no secrets. Its only job is to hand
the signed predicted.gg bind file to the scorer, byte for byte, so the copy
is deterministic across the two verification runs.
"""

import os
import shutil
import sys


def find_bind_file() -> str:
    """Return the PREDICTED.json that sits beside this entrypoint."""
    here = os.path.dirname(os.path.abspath(__file__))
    candidate = os.path.join(here, "PREDICTED.json")
    if os.path.isfile(candidate):
        return candidate
    fallback = os.path.join("/bot", "PREDICTED.json")
    if os.path.isfile(fallback):
        return fallback
    raise FileNotFoundError("PREDICTED.json not found beside main.py or in /bot")


def main() -> int:
    # The live trading logic lives in bot.py and runs on the entrant's own
    # machine; this sandbox program never trades and reads no secret.
    source = find_bind_file()
    os.makedirs("/output", exist_ok=True)
    destination = os.path.join("/output", "PREDICTED.json")
    # copyfile moves bytes only: no timestamps, no reformatting, no newline
    # translation, which keeps both grader runs byte-identical.
    shutil.copyfile(source, destination)
    return 0


if __name__ == "__main__":
    sys.exit(main())
