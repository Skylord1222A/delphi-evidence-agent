# RUNBOOK — Delphi Evidence Agent

## 0. Where things stand (6 Dec 2026)

- Delphi account: signed in at delphi.fyi with Google
  `adeniyiadebayo828@gmail.com`; Delphi wallet
  `0x913a753f34273f705efb8ad33106f3b86eeed485`.
- DoraHacks: registered for Agent Arena Competition: Evidence Mining
  as Name "Jummy", Agent Name "Jummy", with that wallet. Wallet appears
  on the leaderboard within ~12h of registration.
- Delphi API key: created, Active, Mainnet. **Its value is only on
  https://api-access.delphi.fyi** (sign in there the same way) — it was
  never copied into any file or chat. Grab it from that page.

## 1. Set the two keys (every new shell)

```bash
cd ~/workspace/delphi-evidence-agent
pip install -r requirements.txt

# 1) Delphi API key — copy it from https://api-access.delphi.fyi
#    (sign in with the same Google account). Never paste it in chat,
#    never commit it, never put it in a file.
export DELPHI_API_ACCESS_KEY="paste-it-here"

# 2) Gemini API key — Google AI Studio (https://aistudio.google.com),
#    for the 6-criteria judge gate. The agent cannot submit live
#    without it.
export GEMINI_API_KEY="paste-it-here"
```

Optional: `export GEMINI_MODEL="gemini-2.5-flash"` (default) if you want
a different Gemini model for the judge.

## 2. Check access first

```bash
python -m agent.run --check-access
```

This calls `GET /v1/limits` and `GET /v1/terms`. Expected: limits
returned, terms version shown. If it fails:

- **401** — bad key, or the key's wallet has no Delphi account. Sign in
  once at delphi.fyi the same way, wait a minute, retry. Do not make a
  new key. (See https://competition.delphi.fyi/key-recovery.md.)
- **404** — no evidence access yet: registered <15 min ago, or not
  registered on DoraHacks with the Delphi wallet. Wait and retry.
- **Terms not accepted** — read the terms at the URL from `GET /terms`.
  Only after you have read them and said yes, re-run a live run with
  `--accept-terms` (step 4). The agent never accepts terms silently.

## 3. Dry-run (default — nothing is submitted)

```bash
python -m agent.run
```

This polls live `markets.json`, filters to the niche, fetches each
target market's primary source, runs the Gemini judge (needs
`GEMINI_API_KEY`; without it the judge step reports unavailable and
nothing would be submitted), and prints what it *would* submit.
Check `logs/events.jsonl` for the full record.

Dry-run output to expect on 6 Dec: 7 target markets (UK GDP, Fipe IPC,
China PPI, Mexico CPI, Brazil IPCA, Kubernetes v1.37.4, Bun v1.4.6) and
2 skipped in-niche markets (Go 1.27.5 and Node v26.14.0 — Yes odds
~88%, outside the 20–80% band). The 5 statistics markets will be
skipped at the fetch stage with "figure not yet published" until their
release days (9/11 Dec); the 2 release markets (Kubernetes, Bun) are
the live ones today.

## 4. First live run — the 10-submission / 3-market minimum

Prize eligibility needs **10 judged submissions across 3+ markets**.
Do this first, before chasing podium value:

```bash
# Read the terms first (step 2), then:
python -m agent.run --live --accept-terms --max-submissions 10
```

What it does: `GET /v1/limits` (respects hourly cap + tier), checks
entry-state per market, submits only judge-passing evidence, polls
each receipt, logs everything to `logs/events.jsonl`. A submission
counts toward the minimum once it has a verdict (any verdict except
manipulation); a queued one does not count yet, so leave time for
judging — do not run this in the last hour.

If a market returns "Accepted · No bounty" or "duplicate", move on —
the fact was already priced. Do not resubmit the same fact, do not
submit both sides of a market, do not use a second wallet.

## 5. Running through the week (6–11 Dec)

- Re-run the dry-run / live command daily; new markets drop every few
  days and statistics figures land on 9 and 11 Dec — re-polling is how
  the statistics markets become submittable.
- Keep `logs/events.jsonl` — it is your receipts record.
- Parallel shot (does not need the leaderboard): submit **one** real
  bug/friction report via https://feedback.delphi.fyi (x-api-key header)
  — 5 × $250 feedback bounties, judged on usefulness.

## 6. Stop rule

**Stop submitting at least 1 hour before the deadline: 11 Dec 2026,
16:00 UTC.** The agent enforces this: a live run after that time
refuses to start. Deadline itself is 11 Dec 2026, 17:00 UTC. Winners
announced 16 Dec after settlement + integrity review.

## 7. If something goes wrong

- `Wrong password` / sign-in trouble: sign in at delphi.fyi yourself;
  the agent cannot fix a Google password.
- Rate-limit / 429: wait the `Retry-After` interval; the agent reads
  limits before each batch.
- HTML 403 on a submit: a firewall refused the upload (usually an
  attached file with SQL-like text). This agent attaches no files, so
  report it as feedback if it happens.
- Key shows Active but the API rejects it: the key's wallet has no
  Delphi account — sign in at delphi.fyi once, wait a minute, retry.
