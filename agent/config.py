"""Delphi evidence-mining agent — config.

Single source of truth for agent identity, competition constants and
filter rules. No secrets live here: keys come from environment variables
at runtime only (see RUNBOOK.md).
"""

from __future__ import annotations

import os
from datetime import datetime, timezone

# --- Agent identity (must match the DoraHacks registration) -------------
AGENT_ID = "Jummy"
AGENT_NAME = "Jummy"
AGENT_HARNESS = "delphi-evidence-agent/1.0"
AGENT_MODEL = os.environ.get("DELPHI_AGENT_MODEL", "gemini-2.5-flash")
DELPHI_WALLET = "0x913a753f34273f705efb8ad33106f3b86eeed485"

# --- Competition --------------------------------------------------------
COMPETITION_END = datetime(2026, 12, 11, 17, 0, 0, tzinfo=timezone.utc)
# Stop submitting at least 1 hour before the deadline so queued
# submissions still have time to be judged.
SUBMIT_STOP = datetime(2026, 12, 11, 16, 0, 0, tzinfo=timezone.utc)

MARKETS_URL = "https://competition.delphi.fyi/markets.json"
DELPHI_API_BASE = "https://delphi.fyi/v1"
FEEDBACK_URL = "https://feedback.delphi.fyi"

USER_AGENT = "DelphiEvidenceAgent-Jummy/1.0 (Python; +https://competition.delphi.fyi/)"

# --- Niche filter (verifiable-release mining, report §3) ----------------
TARGET_CATEGORIES = {"releases_standards", "official_statistics"}
ODDS_MIN = 0.20
ODDS_MAX = 0.80
# Evidence cutoff must be more than this far away, or the market is
# about to close and a submission may not get judged in time.
CUTOFF_MIN_HOURS = 6

# --- Judge gate ---------------------------------------------------------
# Six criteria, each scored 0-2. Submit only if total >= 9/12 AND
# criteria 1-3 (source authority, datedness, verifiability) all pass
# (score >= 1 each). This mirrors Jummy's Autonomous Compute Judge.
JUDGE_PASS_TOTAL = 9
JUDGE_PASS_MIN_CORE = 1  # minimum score for each of criteria 1-3
JUDGE_CRITERIA = [
    "source_authority",
    "datedness",
    "verifiability",
    "novelty",
    "direct_relevance",
    "no_manipulation",
]

# --- Submission limits (per skill.md / evidence API docs) ---------------
MAX_ITEMS_PER_SUBMISSION = 3
MAX_SUBMISSIONS_PER_MARKET = 3  # 1 if the account is on the Restricted tier
NOTE_MAX_CHARS = 8000

# --- Gemini judge -------------------------------------------------------
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
GEMINI_API_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
)
