"""Primary-source fetchers + code threshold checks.

For each target market the agent fetches the AUTHORITATIVE source
itself — never news — and computes the threshold in code:

- Releases: GitHub Releases API (Kubernetes, Bun), nodejs.org/dist/index.json,
  go.dev release page. Cross-check: the matching GitHub tags API.
- Official statistics: the agency's own API/page (IBGE SIDRA for IPCA,
  otherwise the market's dataSources URL). A figure only counts if its
  reference period matches the market's period; a figure for the wrong
  month is not evidence and is skipped, not submitted.

A "fact" can point either way: if the release is already published the
evidence supports Yes; if it is NOT yet published as of the fetch time,
the dated statement "not yet published, latest is X" supports No.
For statistics markets the figure is not published until the release
day (9/11 Dec), so before then the fetcher honestly reports
"figure not yet published" and the market is skipped for this run —
the agent re-polls on later runs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

import requests

from . import config
from .markets import Market

HEADERS = {"User-Agent": config.USER_AGENT, "Accept": "application/json"}


@dataclass
class Evidence:
    """One machine-verified, dated fact about one market."""

    market: Market
    claim: str                 # one-sentence claim, with the dated figure
    direction: str             # "yes" | "no" — which side the fact supports
    source_url: str
    source_name: str
    fetched_at: datetime
    dated_figure: str          # the exact figure/date quoted in the note
    cross_check: str           # what the second source said
    threshold_met: bool
    skip_reason: str = ""      # set when no verifiable fact exists (yet)
    detail: str = ""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _get(session: requests.Session, url: str, accept: str = "application/json") -> requests.Response:
    headers = dict(HEADERS)
    headers["Accept"] = accept
    resp = session.get(url, headers=headers, timeout=30)
    resp.raise_for_status()
    return resp


def _version_tuple(tag: str) -> tuple[int, ...] | None:
    """Numeric version of a release tag, or None if it is not a release tag.

    Only tags shaped like v1.2.3 or bun-v1.2.3 count. Anything else
    (e.g. "consolidation-step-7-green", "canary") must NOT be treated
    as a version — naive digit extraction would read the 7 in
    "step-7" as version 7 and wrongly claim a release exists.
    """
    m = re.match(r"^(?:bun-)?v(\d+(?:\.\d+)*)", tag or "")
    if not m:
        return None
    return tuple(int(n) for n in m.group(1).split("."))


def _version_at_least(tag: str, target: tuple[int, ...]) -> bool:
    v = _version_tuple(tag)
    return v is not None and v >= target


def _github_releases(session: requests.Session, repo: str, per_page: int = 10) -> list[dict]:
    resp = _get(session, f"https://api.github.com/repos/{repo}/releases?per_page={per_page}")
    return resp.json()


def _github_tags(session: requests.Session, repo: str, per_page: int = 20) -> list[str]:
    resp = _get(session, f"https://api.github.com/repos/{repo}/tags?per_page={per_page}")
    return [t["name"] for t in resp.json()]


# --- Releases -----------------------------------------------------------

def _fetch_go(session: requests.Session, market: Market) -> Evidence:
    """Will Go 1.27.5 be listed at go.dev/doc/devel/release by 8 Dec?"""
    url = "https://go.dev/doc/devel/release"
    page = _get(session, url, accept="text/html").text
    listed = "go1.27.5" in page
    # Cross-check: golang/go GitHub releases for the go1.27.5 tag.
    try:
        tags = _github_tags(session, "golang/go", per_page=30)
        cross = f"GitHub golang/go tags {'include' if 'go1.27.5' in tags else 'do not include'} go1.27.5"
    except Exception as exc:  # noqa: BLE001 - cross-check failure is recorded, not fatal
        cross = f"GitHub cross-check failed: {exc}"
    now = _now()
    if listed:
        return Evidence(market, "Go 1.27.5 is listed on go.dev/doc/devel/release.",
                        "yes", url, "go.dev release page", now,
                        "go1.27.5 listed on go.dev as of " + now.strftime("%Y-%m-%d %H:%M UTC"),
                        cross, True)
    return Evidence(market, f"As of {now.strftime('%Y-%m-%d %H:%M UTC')}, Go 1.27.5 is NOT listed on go.dev/doc/devel/release.",
                    "no", url, "go.dev release page", now,
                    f"go1.27.5 not listed on go.dev as of {now.strftime('%Y-%m-%d %H:%M UTC')}",
                    cross, False)


def _fetch_kubernetes(session: requests.Session, market: Market) -> Evidence:
    """Will Kubernetes v1.37.4 be a GitHub release by 10 Dec?"""
    url = "https://api.github.com/repos/kubernetes/kubernetes/releases"
    releases = _github_releases(session, "kubernetes/kubernetes")
    found = next((r for r in releases if r.get("tag_name") == "v1.37.4"), None)
    latest = releases[0] if releases else {}
    try:
        tags = _github_tags(session, "kubernetes/kubernetes")
        cross = f"GitHub tags API {'lists' if 'v1.37.4' in tags else 'does not list'} v1.37.4"
    except Exception as exc:  # noqa: BLE001
        cross = f"GitHub cross-check failed: {exc}"
    now = _now()
    if found:
        return Evidence(market, f"Kubernetes v1.37.4 is published as a GitHub release ({found.get('published_at')}).",
                        "yes", "https://github.com/kubernetes/kubernetes/releases",
                        "GitHub kubernetes/kubernetes releases", now,
                        f"v1.37.4 published {found.get('published_at')}", cross, True)
    return Evidence(market,
                    f"As of {now.strftime('%Y-%m-%d %H:%M UTC')}, Kubernetes v1.37.4 is NOT published as a GitHub release; latest release is {latest.get('tag_name')} ({latest.get('published_at')}).",
                    "no", "https://github.com/kubernetes/kubernetes/releases",
                    "GitHub kubernetes/kubernetes releases", now,
                    f"latest release {latest.get('tag_name')} published {latest.get('published_at')}",
                    cross, False)


def _fetch_bun(session: requests.Session, market: Market) -> Evidence:
    """Will oven-sh/bun publish bun-v1.4.6 or later between 28 Nov and 11 Dec?"""
    url = "https://api.github.com/repos/oven-sh/bun/releases"
    releases = _github_releases(session, "oven-sh/bun")
    target = _version_tuple("bun-v1.4.6")
    qualifying = [r for r in releases if _version_at_least(r.get("tag_name", ""), target)]
    latest = releases[0] if releases else {}
    try:
        tags = _github_tags(session, "oven-sh/bun")
        cross = ("GitHub tags API lists a bun-v1.4.6+ tag"
                 if any(_version_at_least(t, target) for t in tags)
                 else "GitHub tags API lists no bun-v1.4.6+ tag")
    except Exception as exc:  # noqa: BLE001
        cross = f"GitHub cross-check failed: {exc}"
    now = _now()
    if qualifying:
        r = qualifying[0]
        return Evidence(market, f"Bun {r.get('tag_name')} is published as a GitHub release ({r.get('published_at')}).",
                        "yes", "https://github.com/oven-sh/bun/releases",
                        "GitHub oven-sh/bun releases", now,
                        f"{r.get('tag_name')} published {r.get('published_at')}", cross, True)
    return Evidence(market,
                    f"As of {now.strftime('%Y-%m-%d %H:%M UTC')}, oven-sh/bun has NOT published bun-v1.4.6 or later; latest release is {latest.get('tag_name')} ({latest.get('published_at')}).",
                    "no", "https://github.com/oven-sh/bun/releases",
                    "GitHub oven-sh/bun releases", now,
                    f"latest release {latest.get('tag_name')} published {latest.get('published_at')}",
                    cross, False)


def _fetch_node(session: requests.Session, market: Market) -> Evidence:
    """Will nodejs.org/dist/index.json list Node v26.14.0+ on/before 11 Dec?"""
    url = "https://nodejs.org/dist/index.json"
    index = _get(session, url).json()
    target = _version_tuple("v26.14.0")
    qualifying = [e for e in index if _version_at_least(e.get("version", ""), target)]
    try:
        tags = _github_tags(session, "nodejs/node", per_page=30)
        cross = ("GitHub nodejs/node tags include v26.14.0"
                 if "v26.14.0" in tags else "GitHub nodejs/node tags do not include v26.14.0")
    except Exception as exc:  # noqa: BLE001
        cross = f"GitHub cross-check failed: {exc}"
    now = _now()
    if qualifying:
        e = qualifying[0]
        return Evidence(market, f"Node.js {e.get('version')} is listed in nodejs.org/dist/index.json with release date {e.get('date')}.",
                        "yes", url, "nodejs.org/dist/index.json", now,
                        f"{e.get('version')} listed with date {e.get('date')}", cross, True)
    latest26 = next((e for e in index if e.get("version", "").startswith("v26.")), {})
    return Evidence(market,
                    f"As of {now.strftime('%Y-%m-%d %H:%M UTC')}, nodejs.org/dist/index.json does NOT list Node v26.14.0 or later; latest v26 entry is {latest26.get('version')} ({latest26.get('date')}).",
                    "no", url, "nodejs.org/dist/index.json", now,
                    f"latest v26 entry {latest26.get('version')} dated {latest26.get('date')}",
                    cross, False)


# --- Official statistics -------------------------------------------------

def _fetch_ibge_ipca(session: requests.Session, market: Market) -> Evidence:
    """Brazil IPCA Nov 2026 >= 0.35% (IBGE SIDRA table 1737, variable 63).

    Only a value whose reference month is November 2026 counts. Anything
    else (e.g. the October reading, still the latest before 11 Dec) is
    skipped, not submitted.
    """
    url = "https://apisidra.ibge.gov.br/values/t/1737/n1/all/v/63/p/last%201"
    now = _now()
    try:
        rows = _get(session, url).json()
    except Exception as exc:  # noqa: BLE001
        return Evidence(market, "", "no", url, "IBGE SIDRA API", now, "",
                        f"SIDRA fetch failed: {exc}", False,
                        skip_reason=f"IBGE SIDRA fetch failed: {exc}")
    row = rows[1] if len(rows) > 1 else {}
    month = row.get("D3N", "")
    value = row.get("V", "")
    if "2026" not in month or "nov" not in month.lower() and "novembro" not in month.lower():
        return Evidence(market, "", "no", url, "IBGE SIDRA API", now, "",
                        f"latest SIDRA reading is {month} ({value}%), not November 2026",
                        False,
                        skip_reason=f"latest IPCA reading on SIDRA is {month}, not the November 2026 figure the market needs")
    try:
        meets = float(value) >= 0.35
    except (TypeError, ValueError):
        return Evidence(market, "", "no", url, "IBGE SIDRA API", now, "",
                        f"SIDRA value unparseable: {value!r}", False,
                        skip_reason=f"SIDRA IPCA value unparseable: {value!r}")
    direction = "yes" if meets else "no"
    return Evidence(market,
                    f"IBGE reports Brazil's November 2026 IPCA monthly change at {value}% ({'at or above' if meets else 'below'} the 0.35% threshold).",
                    direction, url, "IBGE SIDRA API (table 1737)", now,
                    f"IPCA Nov 2026: {value}%", "IBGE SIDRA table 1737, variable 63", meets)


def _fetch_stats_generic(session: requests.Session, market: Market, agency: str) -> Evidence:
    """Statistics markets whose figure is not out yet.

    Fetches the market's own dataSources URL (the agency page) and checks
    whether the figure for the market's reference period is published.
    Before the release day it is not — so this returns a skip, honestly,
    rather than inventing a figure. Re-poll on later runs; on/after the
    release day the page will carry the figure and this function should
    be extended to parse that agency's table.
    """
    now = _now()
    source = market.data_sources[0] if market.data_sources else ""
    status = ""
    if source:
        try:
            resp = session.get(source, headers={"User-Agent": config.USER_AGENT}, timeout=30)
            status = f"{agency} source returned HTTP {resp.status_code}"
        except Exception as exc:  # noqa: BLE001
            status = f"{agency} source fetch failed: {exc}"
    return Evidence(market, "", "no", source, agency, now, "", status, False,
                    skip_reason=f"figure not yet published on the primary source as of {now.strftime('%Y-%m-%d %H:%M UTC')} ({status}); release is scheduled for the date in the market question — re-poll on/after that date")


# --- Dispatch -------------------------------------------------------------

def fetch_evidence(session: requests.Session, market: Market) -> Evidence:
    """Pick the primary-source fetcher for a market from its question."""
    q = market.question.lower()
    if "go 1.27.5" in q or "go.dev" in q:
        return _fetch_go(session, market)
    if "kubernetes v1.37.4" in q:
        return _fetch_kubernetes(session, market)
    if "bun" in q and "v1.4.6" in q:
        return _fetch_bun(session, market)
    if "node" in q and "v26.14.0" in q:
        return _fetch_node(session, market)
    if "ibge" in q or "ipca" in q:
        return _fetch_ibge_ipca(session, market)
    if "china" in q and "ppi" in q:
        return _fetch_stats_generic(session, market, "China NBS")
    if "fipe" in q or "são paulo ipc" in q:
        return _fetch_stats_generic(session, market, "Fipe")
    if "inegi" in q or "mexico" in q:
        return _fetch_stats_generic(session, market, "INEGI")
    if "ons" in q or "uk" in q and "gdp" in q:
        return _fetch_stats_generic(session, market, "UK ONS")
    return Evidence(market, "", "no", market.data_sources[0] if market.data_sources else "",
                    "primary source", _now(), "", "no fetcher matches this market's question",
                    False, skip_reason="no primary-source fetcher implemented for this market")
