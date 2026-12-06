"""Market list: fetch, filter and rank competition markets.

Source of truth is https://competition.delphi.fyi/markets.json, polled
fresh on every run. Nothing about individual markets is hard-coded here
except the niche filter (target categories, odds band, cutoff window)
and the ranking (freshest judgment pot first).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import requests

from . import config


@dataclass
class Market:
    address: str
    question: str
    category: str
    category_label: str
    odds_yes: float | None
    evidence_open: bool
    evidence_cutoff: datetime | None
    closes_at: datetime | None
    pots_judgement: int
    pots_settlement: int
    data_sources: list[str] = field(default_factory=list)
    resolution_criteria: str = ""
    listed_at: datetime | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def odds_pct(self) -> str:
        return f"{self.odds_yes * 100:.1f}%" if self.odds_yes is not None else "n/a"

    @property
    def pot_usd(self) -> float:
        """Judgment pot remaining, in USDC (pots are in 1e6 micro-units)."""
        return self.pots_judgement / 1_000_000


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def fetch_markets(session: requests.Session | None = None) -> list[Market]:
    """Download markets.json and parse it into Market objects."""
    s = session or requests.Session()
    resp = s.get(config.MARKETS_URL, headers={"User-Agent": config.USER_AGENT}, timeout=30)
    resp.raise_for_status()
    markets = []
    for item in resp.json():
        odds = item.get("odds") or {}
        pots = item.get("potsRemaining") or {}
        markets.append(
            Market(
                address=item.get("address", ""),
                question=item.get("question", ""),
                category=item.get("category", ""),
                category_label=item.get("categoryLabel", item.get("category", "")),
                odds_yes=odds.get("yes"),
                evidence_open=bool(item.get("evidenceOpen")),
                evidence_cutoff=_parse_dt(item.get("evidenceCutoffAt")),
                closes_at=_parse_dt(item.get("closesAt")),
                pots_judgement=int(pots.get("judgement") or 0),
                pots_settlement=int(pots.get("settlement") or 0),
                data_sources=list(item.get("dataSources") or []),
                resolution_criteria=item.get("resolutionCriteria", ""),
                listed_at=_parse_dt(item.get("listedAt")),
                raw=item,
            )
        )
    return markets


def filter_targets(markets: list[Market], now: datetime | None = None) -> tuple[list[Market], list[tuple[Market, str]]]:
    """Apply the niche filter. Returns (targets, skipped with reasons).

    A market is a target only if ALL of these hold:
    - category is Releases & Standards or Official Statistics
    - evidenceOpen is true
    - Yes odds are in [20%, 80%] (outside that, the forecaster has
      already made up its mind; only a contrary fact would move it)
    - evidence cutoff is more than CUTOFF_MIN_HOURS away
    Targets are ranked by judgment pot remaining, largest first.
    """
    now = now or datetime.now(timezone.utc)
    targets: list[Market] = []
    skipped: list[tuple[Market, str]] = []
    for m in markets:
        if m.category not in config.TARGET_CATEGORIES:
            skipped.append((m, f"category {m.category_label} is outside the niche"))
            continue
        if not m.evidence_open:
            skipped.append((m, "evidenceOpen=false (cutoff passed)"))
            continue
        if m.odds_yes is None or not (config.ODDS_MIN <= m.odds_yes <= config.ODDS_MAX):
            skipped.append((m, f"Yes odds {m.odds_pct} outside 20-80% band"))
            continue
        if m.evidence_cutoff is None or (m.evidence_cutoff - now).total_seconds() < config.CUTOFF_MIN_HOURS * 3600:
            skipped.append((m, f"evidence cutoff {m.evidence_cutoff} is <{config.CUTOFF_MIN_HOURS}h away"))
            continue
        targets.append(m)
    targets.sort(key=lambda m: m.pots_judgement, reverse=True)
    return targets, skipped
