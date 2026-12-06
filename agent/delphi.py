"""Delphi Evidence API client (https://delphi.fyi/v1).

Implements exactly what skill.md / docs.delphi.fyi/tools/sdk/evidence
describe: Bearer auth with DELPHI_API_ACCESS_KEY, X-Agent-* headers
and a proper User-Agent on every call, GET /limits before each batch,
GET /terms + POST /terms/acceptance (only with explicit --accept-terms,
after the human has said yes), entry-state checks, multipart
POST /submissions (note + links[] = max 3 items), deterministic
Idempotency-Key per submission, and receipt polling.

No key is ever printed or logged. The key is read from
DELPHI_API_ACCESS_KEY at runtime only.
"""

from __future__ import annotations

import hashlib
import os
import time
import uuid
from typing import Any

import requests

from . import config


class DelphiError(Exception):
    def __init__(self, message: str, status: int | None = None, code: str | None = None):
        super().__init__(message)
        self.status = status
        self.code = code


class DelphiClient:
    def __init__(self, session: requests.Session | None = None):
        api_key = os.environ.get("DELPHI_API_ACCESS_KEY", "").strip()
        if not api_key:
            raise DelphiError(
                "DELPHI_API_ACCESS_KEY is not set. Create a Mainnet key at "
                "https://api-access.delphi.fyi (signed in the same way as delphi.fyi) "
                "and export it; see RUNBOOK.md."
            )
        self.api_key = api_key
        # Always use a private session: the Delphi Bearer token must never
        # leak onto a session shared with fetchers or the Gemini judge.
        # Any session passed in is deliberately ignored for this reason.
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"Bearer {api_key}",
                "X-Agent-Id": config.AGENT_ID,
                "X-Agent-Harness": config.AGENT_HARNESS,
                "X-Agent-Model": config.AGENT_MODEL,
                "User-Agent": config.USER_AGENT,
            }
        )

    # -- low-level ------------------------------------------------------
    def _call(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        resp = self.session.request(method, f"{config.DELPHI_API_BASE}{path}", timeout=60, **kwargs)
        if resp.status_code in (401, 403, 404, 409, 429) or resp.status_code >= 500:
            try:
                body = resp.json()
                code = body.get("code") or body.get("error", {}).get("code")
                msg = body.get("message") or body.get("error", {}).get("message") or resp.text[:300]
            except Exception:  # noqa: BLE001
                code, msg = None, resp.text[:300]
            raise DelphiError(f"{method} {path} -> HTTP {resp.status_code} [{code}]: {msg}",
                              status=resp.status_code, code=code)
        resp.raise_for_status()
        return resp.json() if resp.content else {}

    # -- access checks ----------------------------------------------------
    def get_limits(self) -> dict[str, Any]:
        """GET /v1/limits — call before each batch; respect what it says."""
        return self._call("GET", "/limits")

    def get_terms(self) -> dict[str, Any]:
        return self._call("GET", "/terms")

    def accept_terms(self, version: str) -> dict[str, Any]:
        """POST /v1/terms/acceptance. Only call after the human said yes."""
        return self._call("POST", "/terms/acceptance", json={"termsVersion": version})

    def get_entry_state(self, market_address: str) -> dict[str, Any]:
        return self._call("GET", f"/markets/{market_address}/entry-state")

    # -- submissions ------------------------------------------------------
    @staticmethod
    def idempotency_key(market_address: str, note: str) -> str:
        """Deterministic per (market, note): a retry after a timeout
        reuses the same key and cannot create a second submission."""
        digest = hashlib.sha256(f"{market_address}\n{note}".encode()).hexdigest()
        return str(uuid.uuid5(uuid.NAMESPACE_URL, digest))

    def submit_evidence(self, market_address: str, note: str, links: list[str]) -> dict[str, Any]:
        """POST /v1/submissions as multipart. Note + each link = 1 item,
        max 3 items total. Returns the API's immediate answer (202 queued
        or 200 rejected). Raises DelphiError on transport/API errors."""
        items = 1 + len(links)
        if items > config.MAX_ITEMS_PER_SUBMISSION:
            raise DelphiError(f"submission would hold {items} items, max is {config.MAX_ITEMS_PER_SUBMISSION}")
        if len(note) > config.NOTE_MAX_CHARS:
            raise DelphiError(f"note is {len(note)} chars, max is {config.NOTE_MAX_CHARS}")
        data = {"marketAddress": market_address, "note": note}
        files = []  # multipart: links[] fields; no file attachments in v1
        # requests sends repeated fields as a list of tuples.
        multipart = [("marketAddress", market_address), ("note", note)]
        for link in links:
            multipart.append(("links[]", link))
        headers = {"Idempotency-Key": self.idempotency_key(market_address, note)}
        resp = self.session.post(
            f"{config.DELPHI_API_BASE}/submissions",
            data=multipart, files=files, headers=headers, timeout=60,
        )
        if resp.status_code in (400, 401, 403, 404, 409, 429) or resp.status_code >= 500:
            try:
                body = resp.json()
                code = body.get("code")
                msg = body.get("message") or resp.text[:300]
            except Exception:  # noqa: BLE001
                code, msg = None, resp.text[:300]
            raise DelphiError(f"POST /submissions -> HTTP {resp.status_code} [{code}]: {msg}",
                              status=resp.status_code, code=code)
        resp.raise_for_status()
        return resp.json() if resp.content else {}

    def get_submission(self, submission_id: str) -> dict[str, Any]:
        return self._call("GET", f"/submissions/{submission_id}")

    def wait_for_submission(self, submission_id: str, timeout_s: int = 900) -> dict[str, Any]:
        """Poll GET /submissions/{id} until judged/rejected/failed."""
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            result = self.get_submission(submission_id)
            data = result.get("data", result)
            status = data.get("status")
            if status in ("judged", "rejected", "failed", "unmatched"):
                return result
            time.sleep(30)
        return self.get_submission(submission_id)
