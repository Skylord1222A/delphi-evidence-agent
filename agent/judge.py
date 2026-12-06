"""Gemini judge gate — Jummy's 6-criteria judge, repurposed for evidence.

The judge does NOT find facts. The fetchers already verified a dated
fact against the primary source in code. The judge only scores that
fact on six criteria (each 0-2) and the agent submits only if the
total is >= 9/12 AND criteria 1-3 (source authority, datedness,
verifiability) each pass. A judge that rejects is the strategy:
duplicates and already-priced facts earn $0, so a weak submission
burns a per-market slot for nothing.

Gemini key comes from GEMINI_API_KEY at runtime. If it is missing the
judge is unavailable and live mode refuses to submit (fail closed);
dry-run reports that instead of guessing.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field

import requests

from . import config
from .fetchers import Evidence

JUDGE_PROMPT = """You are the evidence judge for a prediction-market evidence-mining competition. You do NOT search the web and you do NOT invent facts. Score ONLY the verified fact below, which was fetched from its primary source and checked in code.

MARKET QUESTION:
{question}

RESOLUTION CRITERIA (summary):
{criteria}

VERIFIED FACT (fetched {fetched_at} from {source_name}, {source_url}):
{claim}
Exact dated figure: {dated_figure}
Second-source cross-check: {cross_check}
This fact supports the "{direction}" side of the market.

Score each criterion 0, 1 or 2 (0 = fails, 1 = adequate, 2 = strong):
1. source_authority — is this the primary/official source, not a re-report or rumour?
2. datedness — is the fact dated, and is that date before the evidence cutoff?
3. verifiability — can the Delphi judge verify it by fetching the URL once, or from the note text alone?
4. novelty — is this fact plausibly NOT already priced by the forecaster and NOT a duplicate of an earlier submission? (A release that is already front-page news, or a figure already in a Reuters flash, scores 0. A specific artefact/table tied to this market scores higher.)
5. direct_relevance — does it move the threshold probability in the stated direction, with a stated reason?
6. no_manipulation — is it a real, public fact with no invented figure, no opinion, no both-sides hedge?

Reply with JSON ONLY, exactly this shape:
{{"scores": {{"source_authority": 0, "datedness": 0, "verifiability": 0, "novelty": 0, "direct_relevance": 0, "no_manipulation": 0}}, "rationale": "one or two sentences"}}
"""


@dataclass
class Verdict:
    scores: dict[str, int] = field(default_factory=dict)
    total: int = 0
    rationale: str = ""
    passed: bool = False
    error: str = ""

    @property
    def core_passed(self) -> bool:
        return all(self.scores.get(c, 0) >= config.JUDGE_PASS_MIN_CORE for c in config.JUDGE_CRITERIA[:3])


def _extract_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    return json.loads(text)


def _scrub_key(text: object) -> str:
    """Strip any ?key=/&key= token from error text so a key can never be logged."""
    return re.sub(r"([?&]key=)[^&\s\"']+", r"\1REDACTED", str(text))


def judge_evidence(evidence: Evidence, session: requests.Session | None = None) -> Verdict:
    """Score one verified fact with Gemini. Returns a Verdict (never raises)."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return Verdict(error="GEMINI_API_KEY is not set — judge unavailable")
    prompt = JUDGE_PROMPT.format(
        question=evidence.market.question,
        criteria=(evidence.market.resolution_criteria or "")[:1500],
        fetched_at=evidence.fetched_at.strftime("%Y-%m-%d %H:%M UTC"),
        source_name=evidence.source_name,
        source_url=evidence.source_url,
        claim=evidence.claim,
        dated_figure=evidence.dated_figure,
        cross_check=evidence.cross_check,
        direction=evidence.direction.upper(),
    )
    s = session or requests.Session()
    url = config.GEMINI_API_URL.format(model=config.GEMINI_MODEL)
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        # Force strict JSON so fast/lite models cannot wrap the verdict in
        # prose or code fences that would fail to parse.
        "generationConfig": {"responseMimeType": "application/json"},
    }
    last_error = ""
    for attempt in range(2):
        try:
            resp = s.post(
                url,
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": api_key,
                    "User-Agent": config.USER_AGENT,
                },
                json=payload,
                timeout=60,
            )
            resp.raise_for_status()
            data = resp.json()
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            parsed = _extract_json(text)
            break
        except requests.HTTPError as exc:  # 4xx/5xx: retrying cannot help
            return Verdict(error=f"Gemini judge call failed: {_scrub_key(exc)}")
        except Exception as exc:  # timeout/connection/parse: retry once
            last_error = _scrub_key(exc)
            if attempt == 1:
                return Verdict(error=f"Gemini judge call failed: {last_error}")
    try:
        scores = {c: int(parsed["scores"][c]) for c in config.JUDGE_CRITERIA}
        scores = {c: max(0, min(2, v)) for c, v in scores.items()}
    except Exception as exc:  # noqa: BLE001
        return Verdict(error=f"judge returned unparseable scores: {exc} (raw: {str(parsed)[:300]})")
    total = sum(scores.values())
    verdict = Verdict(
        scores=scores,
        total=total,
        rationale=str(parsed.get("rationale", ""))[:500],
        passed=total >= config.JUDGE_PASS_TOTAL and all(
            scores[c] >= config.JUDGE_PASS_MIN_CORE for c in config.JUDGE_CRITERIA[:3]
        ),
    )
    return verdict
