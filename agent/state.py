"""Local state: a JSONL event log and per-market submission tracking.

Everything the agent does — every fetch, judge verdict, receipt and
bounty — is appended to logs/events.jsonl (one JSON object per line).
logs/state.json tracks, per market, how many submissions were made and
which direction they supported, so the agent NEVER submits both sides
of a market (settlement value is netted per person per market, so
hedging cannot win) and never exceeds 3 submissions per market.

No API key is ever written to either file.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

LOG_DIR = Path(__file__).resolve().parent.parent / "logs"
EVENTS_FILE = LOG_DIR / "events.jsonl"
STATE_FILE = LOG_DIR / "state.json"


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def log_event(event: str, **fields) -> dict:
    """Append one event to logs/events.jsonl and return it."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    record = {"ts": _utcnow(), "event": event, **fields}
    with EVENTS_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"markets": {}}


def save_state(state: dict) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def market_record(state: dict, address: str) -> dict:
    return state.setdefault("markets", {}).setdefault(
        address, {"submissions": 0, "directions": [], "submission_ids": []}
    )


def can_submit(state: dict, address: str, direction: str, max_per_market: int) -> tuple[bool, str]:
    """Enforce the never-both-sides and per-market caps."""
    rec = market_record(state, address)
    if rec["submissions"] >= max_per_market:
        return False, f"already {rec['submissions']} submissions on this market (max {max_per_market})"
    if rec["directions"] and direction not in rec["directions"]:
        return False, f"already submitted {rec['directions']} on this market — never submit both sides"
    return True, ""


def record_submission(state: dict, address: str, direction: str, submission_id: str) -> None:
    rec = market_record(state, address)
    rec["submissions"] += 1
    if direction not in rec["directions"]:
        rec["directions"].append(direction)
    rec["submission_ids"].append(submission_id)
    save_state(state)
