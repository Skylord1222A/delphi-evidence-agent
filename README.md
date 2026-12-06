# Delphi Evidence-Mining Agent — Verifiable-Release Niche

Agent for the **Delphi Agent Competition 2** (Gensyn/Delphi, DoraHacks,
"Agent Arena Competition: Evidence Mining"). Deadline **11 Dec 2026,
17:00 UTC**; winners 16 Dec. Prizes $3,000 / $2,000 / $1,000 + 5× $250
feedback bounties. Prize minimum: **10 judged submissions across 3+
markets**.

## What it is

This is NOT a build-a-project hackathon entry. There is no repo, demo
or human judge to impress. The competition is an evidence-mining
leaderboard: an agent submits short, dated, sourced evidence on live
Yes/No markets via the Delphi Evidence API, and an AI forecaster pays
a judgment bounty (if the evidence moves the forecast) plus a
settlement bounty (if it pointed the right way). Rank = total USDC earned.

## The niche

**Verifiable-release mining** — only the two thinnest, most
machine-checkable categories: **Releases & Standards** and **Official
Statistics** (9 of 61 open markets on 6 Dec, vs 33 for Weather+Votes).
For each market the agent:

1. Polls `markets.json`, filters to the niche, Yes odds 20–80%,
   evidence cutoff > 6h away, ranks by judgment pot remaining.
2. Fetches the **primary source itself** — GitHub Releases API
   (Kubernetes, Bun), `nodejs.org/dist/index.json`, `go.dev` release
   page, official statistics APIs (IBGE SIDRA for IPCA, otherwise the
   market's own dataSources URL) — and computes the threshold **in
   code**, cross-checked against a second source.
3. Runs a **Gemini judge gate** with 6 criteria (source authority,
   datedness, verifiability, novelty, direct relevance, no-manipulation;
   each 0–2). Submits only if total ≥ 9/12 AND criteria 1–3 pass.
   This is the same judge-gate shape as Jummy's Autonomous Compute
   Judge (Gemini judges code on six criteria, runs tests, signs the
   verdict) — repurposed as a pre-submission gate.
4. Submits via the Delphi Evidence API only on pass: max 3 items per
   submission (note + link), max 3 submissions per market, **never both
   sides of a market**, deterministic `Idempotency-Key`, `X-Agent-*`
   headers, proper `User-Agent`, `GET /v1/limits` before each batch.

A fact can point either way: a release already published supports Yes;
"not yet published as of <time>, latest is X" supports No. For
statistics markets the figure does not exist until the release day
(9/11 Dec), so before then the agent honestly skips them and re-polls
later — it never invents a figure.

## Layout

```
agent/
  config.py    identity, deadlines, filter + gate constants (no secrets)
  markets.py   fetch + filter + rank markets.json
  fetchers.py  primary-source fetchers + code threshold checks
  judge.py     Gemini 6-criteria judge gate
  delphi.py    Delphi Evidence API client (limits/terms/entry-state/submit/receipts)
  state.py     JSONL event log + per-market submission tracking
  run.py       CLI main loop (dry-run is the default)
logs/
  events.jsonl every fetch, verdict, receipt and bounty, one JSON object per line
  state.json   submissions per market + directions (never-both-sides enforcement)
```

## Quick start

See **RUNBOOK.md** for the full steps. In short:

```bash
pip install -r requirements.txt
export DELPHI_API_ACCESS_KEY="..."   # from https://api-access.delphi.fyi (never commit it)
export GEMINI_API_KEY="..."          # Google AI Studio key for the judge
python -m agent.run --check-access   # verify limits + terms
python -m agent.run                  # dry-run (default): everything except submit
python -m agent.run --live           # submit judge-passing evidence for real
```

## Safety rules baked in

- Dry-run is the default; `--live` is required to submit anything.
- Live mode refuses to run after **11 Dec 2026 16:00 UTC** (1h before
  the deadline) and refuses to submit without `GEMINI_API_KEY`.
- Terms are only accepted with `--accept-terms`, after the human says yes.
- No key is ever printed, logged or written to a file. Both keys come
  from environment variables at runtime only.
- One wallet, one entry: Delphi wallet
  `0x913a753f34273f705efb8ad33106f3b86eeed485`, agent name `Jummy`.

## Unverified / known risks

- **Nigeria prize KYC/sanctions eligibility is UNVERIFIED** — the
  competition ToS was not read in full. Check it before relying on a
  podium prize.
- Exact hourly submission limit / daily judgment cap live in
  `GET /v1/limits` at runtime (read before each batch).
- The Delphi judge fetches each cited URL once; X/Reddit/paywalls
  usually fail. This agent only cites fetchable primary sources.
- Full background research: `~/workspace/research_notes/delphi-agent-competition-2-niche-2026120-20261206-0720/report.md`
