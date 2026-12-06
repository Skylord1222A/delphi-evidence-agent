"""Delphi evidence-mining agent — main loop.

Pipeline (report §3.4):
  markets.json -> niche filter -> primary-source fetch (code threshold
  check + second-source cross-check) -> Gemini 6-criteria judge gate
  -> submit via Delphi Evidence API only on pass -> poll receipt -> log.

Dry-run is the DEFAULT: everything runs except the actual submit call
(and no terms acceptance). Add --live to submit for real.
Live mode refuses to run after SUBMIT_STOP (1h before the deadline)
and refuses to submit without both API keys.

Usage:
  python -m agent.run                  # dry-run, all target markets
  python -m agent.run --live           # submit judge-passing evidence
  python -m agent.run --check-access   # GET /limits + /terms only (needs DELPHI key)
  python -m agent.run --max-submissions 3
  python -m agent.run --market 0x...   # restrict to one market address
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone

import requests

from . import config, state as state_mod
from .delphi import DelphiClient, DelphiError
from .fetchers import fetch_evidence
from .judge import judge_evidence
from .markets import fetch_markets, filter_targets


def build_note(evidence) -> str:
    m = evidence.market
    return (
        f"As of {evidence.fetched_at.strftime('%Y-%m-%d %H:%M UTC')}: {evidence.claim}\n"
        f"Exact figure: {evidence.dated_figure}\n"
        f"Source: {evidence.source_name} — {evidence.source_url}\n"
        f"Cross-check: {evidence.cross_check}\n"
        f"This supports the {evidence.direction.upper()} side of the market."
    )


def check_access() -> int:
    """Verify the Delphi key + account can enter (GET /limits, /terms)."""
    try:
        client = DelphiClient()
    except DelphiError as exc:
        print(f"ACCESS CHECK FAILED: {exc}")
        return 2
    try:
        limits = client.get_limits()
        print("limits:", limits.get("data", limits))
    except DelphiError as exc:
        print(f"GET /limits failed: {exc}")
        print("  401 = bad key or wallet has no Delphi account (see key-recovery.md).")
        print("  404 = no evidence access yet — registered <15 min ago, or not registered on DoraHacks.")
        return 2
    try:
        terms = client.get_terms()
        data = terms.get("data", terms)
        print(f"terms: version={data.get('version')} acceptedAt={data.get('acceptedAt')}")
        if not data.get("acceptedAt"):
            print("  Terms NOT accepted. Read them at the URL from GET /terms and re-run with --accept-terms only after you say yes.")
    except DelphiError as exc:
        print(f"GET /terms failed: {exc}")
        return 2
    print("Access OK.")
    return 0


def run(live: bool, max_submissions: int, market_filter: str | None, accept_terms: bool) -> int:
    now = datetime.now(timezone.utc)
    if live and now >= config.SUBMIT_STOP:
        print(f"STOP RULE: it is {now.isoformat()}; submissions stop at {config.SUBMIT_STOP.isoformat()} (1h before the deadline). Refusing live run.")
        return 2
    if live and not __import__("os").environ.get("GEMINI_API_KEY"):
        print("LIVE MODE REFUSED: GEMINI_API_KEY is not set — the judge gate cannot run, and submitting without it would burn slots. Set it first (see RUNBOOK.md).")
        return 2

    session = requests.Session()
    state = state_mod.load_state()
    submitted_this_run = 0

    print(f"=== Delphi evidence agent (dry-run={not live}) — {now.strftime('%Y-%m-%d %H:%M UTC')} ===")
    try:
        markets = fetch_markets(session)
    except Exception as exc:  # noqa: BLE001
        print(f"Could not fetch markets.json: {exc}")
        return 2
    targets, skipped = filter_targets(markets, now)
    if market_filter:
        targets = [m for m in targets if m.address.lower() == market_filter.lower()]
    print(f"markets.json: {len(markets)} markets, {len(targets)} in the niche after filtering")
    for m, reason in skipped:
        if m.category in config.TARGET_CATEGORIES:
            print(f"  SKIP [{m.category_label}] {m.question[:90]} — {reason}")
            state_mod.log_event("market_skipped", market=m.address, question=m.question, reason=reason)

    client = None
    if live:
        try:
            # DelphiClient() with NO shared session: its own private session
            # carries the Delphi Bearer token. Passing the shared fetcher/
            # judge session here used to mutate it, leaking the Delphi key
            # as a Bearer token to GitHub (401) and to Google. Never share.
            client = DelphiClient()
            limits = client.get_limits()
            print("limits:", limits.get("data", limits))
            data = limits.get("data", limits)
            tier = (data.get("standing") or {}).get("tier")
            max_per_market = 1 if tier == "restricted" else config.MAX_SUBMISSIONS_PER_MARKET
            if tier == "restricted":
                print(f"  NOTE: account is on the Restricted tier — max 1 submission per market. Reasons: {(data.get('standing') or {}).get('restrictedReasons')}")
            terms = client.get_terms()
            tdata = terms.get("data", terms)
            if not tdata.get("acceptedAt"):
                if accept_terms:
                    client.accept_terms(tdata["version"])
                    print(f"  Terms {tdata['version']} accepted (flag --accept-terms was given).")
                else:
                    print("  Terms NOT accepted and --accept-terms not given — refusing live run. Read the terms and re-run with --accept-terms after you say yes.")
                    return 2
        except DelphiError as exc:
            print(f"Delphi access failed: {exc}")
            return 2
    else:
        max_per_market = config.MAX_SUBMISSIONS_PER_MARKET

    for m in targets:
        if submitted_this_run >= max_submissions:
            print(f"Reached --max-submissions {max_submissions} for this run; stopping.")
            break
        print(f"\n--- {m.category_label} | Yes {m.odds_pct} | pot ${m.pot_usd:.2f} | cutoff {m.evidence_cutoff} ---")
        print(f"    {m.question}")
        try:
            evidence = fetch_evidence(session, m)
        except Exception as exc:  # noqa: BLE001
            print(f"    FETCH FAILED: {exc}")
            state_mod.log_event("fetch_failed", market=m.address, error=str(exc))
            continue
        if evidence.skip_reason:
            print(f"    SKIP: {evidence.skip_reason}")
            state_mod.log_event("fetch_skipped", market=m.address, reason=evidence.skip_reason)
            continue
        print(f"    FACT ({evidence.direction.upper()}): {evidence.claim}")
        print(f"    source: {evidence.source_name} | cross-check: {evidence.cross_check}")
        state_mod.log_event("fact_verified", market=m.address, direction=evidence.direction,
                            claim=evidence.claim, source=evidence.source_url,
                            cross_check=evidence.cross_check)

        verdict = judge_evidence(evidence, session)
        if verdict.error:
            print(f"    JUDGE UNAVAILABLE: {verdict.error}")
            state_mod.log_event("judge_unavailable", market=m.address, error=verdict.error)
            if live:
                print("    Live mode: refusing to submit without a judge verdict.")
            continue
        print(f"    JUDGE: {verdict.total}/12 {verdict.scores} — {'PASS' if verdict.passed else 'FAIL'}: {verdict.rationale}")
        state_mod.log_event("judge_verdict", market=m.address, scores=verdict.scores,
                            total=verdict.total, passed=verdict.passed, rationale=verdict.rationale)
        if not verdict.passed:
            print("    Gate closed: not submitting.")
            continue

        ok, why = state_mod.can_submit(state, m.address, evidence.direction, max_per_market)
        if not ok:
            print(f"    BLOCKED: {why}")
            state_mod.log_event("submit_blocked", market=m.address, reason=why)
            continue

        note = build_note(evidence)
        if not live:
            print(f"    [DRY-RUN] would submit: note + link {evidence.source_url} (2 items) — no call made.")
            state_mod.log_event("dry_run_would_submit", market=m.address, direction=evidence.direction, note=note)
            continue

        # Live: entry-state check first, so we never spend a slot we cannot use.
        try:
            entry = client.get_entry_state(m.address)
            edata = entry.get("data", entry)
            if not edata.get("canSubmit", True):
                print(f"    ENTRY-STATE BLOCKED: {edata}")
                state_mod.log_event("entry_state_blocked", market=m.address, entry_state=edata)
                continue
        except DelphiError as exc:
            print(f"    entry-state check failed: {exc} — skipping this market.")
            continue
        try:
            answer = client.submit_evidence(m.address, note, [evidence.source_url])
        except DelphiError as exc:
            print(f"    SUBMIT FAILED: {exc}")
            state_mod.log_event("submit_failed", market=m.address, error=str(exc))
            continue
        data = answer.get("data", answer)
        sub_id = data.get("id")
        print(f"    SUBMITTED: id={sub_id} status={data.get('status')}")
        state_mod.log_event("submitted", market=m.address, direction=evidence.direction, submission_id=sub_id, answer=data)
        if sub_id:
            state_mod.record_submission(state, m.address, evidence.direction, sub_id)
            submitted_this_run += 1
            try:
                receipt = client.wait_for_submission(sub_id)
                rdata = receipt.get("data", receipt)
                print(f"    RECEIPT: status={rdata.get('status')} verdict={rdata.get('verdict')} bounty={rdata.get('bounty')}")
                state_mod.log_event("receipt", market=m.address, submission_id=sub_id, receipt=rdata)
            except DelphiError as exc:
                print(f"    Receipt polling failed (submission is saved; check it later): {exc}")
                state_mod.log_event("receipt_failed", market=m.address, submission_id=sub_id, error=str(exc))

    print(f"\n=== done: {submitted_this_run} submitted this run (dry-run={not live}) ===")
    print("Log: logs/events.jsonl | State: logs/state.json")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Delphi evidence-mining agent (verifiable-release niche)")
    parser.add_argument("--live", action="store_true", help="submit for real (default is dry-run)")
    parser.add_argument("--check-access", action="store_true", help="only check GET /limits + /terms, then exit")
    parser.add_argument("--accept-terms", action="store_true",
                        help="accept the Delphi terms via API (only after the human has said yes)")
    parser.add_argument("--max-submissions", type=int, default=10,
                        help="max submissions to make in this run (default 10)")
    parser.add_argument("--market", default=None, help="restrict to one market address")
    args = parser.parse_args(argv)
    if args.check_access:
        return check_access()
    return run(live=args.live, max_submissions=args.max_submissions,
               market_filter=args.market, accept_terms=args.accept_terms)


if __name__ == "__main__":
    sys.exit(main())
