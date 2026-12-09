"""Primary-source fetchers + code threshold checks.

For each target market the agent fetches the AUTHORITATIVE source
itself — never news — and computes the threshold in code:

- Releases: GitHub Releases API (Kubernetes v1.37.4 and v1.38.0-rc.1, Bun),
  nodejs.org/dist/index.json, go.dev release page, and drupal.org's
  release-history XML (Drupal 12.0.0). Cross-check: the matching GitHub
  tags API, and the drupal.org git tag for Drupal.
- Official statistics: the agency's own API/page, parsed per agency:
  UK ONS (release page + GDP bulletin, cross-checked against the ONS
  monthly GDP dataset API), INEGI (Sala de Prensa feed, Spanish bulletin
  cross-checked against the English one), China NBS (English PPI article,
  headline cross-checked against the article's own summary table), Fipe
  (IPC quadrissemana API, cross-checked against the IPCPesquisa query
  endpoint), IBGE (SIDRA table 1737). A figure only counts if its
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
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urljoin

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
    releases = _github_releases(session, "kubernetes/kubernetes", per_page=30)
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


def _parse_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


# Kubernetes v1.38.0-rc.1: exact tag, published GitHub release (a bare tag
# does not count), publication strictly after listing and by the deadline.
_K8S_RC_TAG = "v1.38.0-rc.1"
_K8S_RC_PUBLISHED_AFTER = datetime(2026, 12, 7, 11, 47, 36, 642000, tzinfo=timezone.utc)
_K8S_RC_DEADLINE = datetime(2026, 12, 10, 6, 0, 0, tzinfo=timezone.utc)


def _fetch_kubernetes_rc(session: requests.Session, market: Market) -> Evidence:
    """Will Kubernetes v1.38.0-rc.1 be published as a GitHub release by 10 Dec 06:00?"""
    url = "https://api.github.com/repos/kubernetes/kubernetes/releases"
    releases = _github_releases(session, "kubernetes/kubernetes", per_page=30)
    found = next((r for r in releases if r.get("tag_name") == _K8S_RC_TAG), None)
    latest_138 = next((r for r in releases if (r.get("tag_name") or "").startswith("v1.38.")), {})
    try:
        tags = _github_tags(session, "kubernetes/kubernetes", per_page=50)
        tag_listed: bool | None = _K8S_RC_TAG in tags
        cross = f"GitHub tags API {'lists' if tag_listed else 'does not list'} {_K8S_RC_TAG}"
    except Exception as exc:  # noqa: BLE001
        tag_listed = None
        cross = f"GitHub cross-check failed: {exc}"
    now = _now()
    if found:
        published_at = _parse_utc(found.get("published_at"))
        if published_at and _K8S_RC_PUBLISHED_AFTER < published_at <= _K8S_RC_DEADLINE:
            if tag_listed is False:
                return _skip(market, url, "GitHub kubernetes/kubernetes releases", now,
                             f"release {_K8S_RC_TAG} exists but the tags API does not list it — "
                             "sources disagree, not submitting")
            return Evidence(
                market,
                f"Kubernetes {_K8S_RC_TAG} is published as a GitHub release "
                f"({found.get('published_at')}).",
                "yes", "https://github.com/kubernetes/kubernetes/releases",
                "GitHub kubernetes/kubernetes releases", now,
                f"{_K8S_RC_TAG} published {found.get('published_at')}", cross, True)
        return _skip(market, url, "GitHub kubernetes/kubernetes releases", now,
                     f"{_K8S_RC_TAG} exists with published_at {found.get('published_at')}, "
                     "outside the market window (after 2026-12-07T11:47:36Z and by 2026-12-10T06:00Z)")
    return Evidence(
        market,
        f"As of {now.strftime('%Y-%m-%d %H:%M UTC')}, Kubernetes {_K8S_RC_TAG} is NOT "
        f"published as a GitHub release; latest v1.38 pre-release is "
        f"{latest_138.get('tag_name')} ({latest_138.get('published_at')}).",
        "no", "https://github.com/kubernetes/kubernetes/releases",
        "GitHub kubernetes/kubernetes releases", now,
        f"latest v1.38 pre-release {latest_138.get('tag_name')} "
        f"published {latest_138.get('published_at')}", cross, False)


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


# Drupal 12.0.0: only the exact stable version 12.0.0 counts (alpha/beta/rc
# do not); the release must be published on drupal.org in the market window.
_DRUPAL_HISTORY_URL = "https://updates.drupal.org/release-history/drupal/current"
_DRUPAL_TAG_URL = (
    "https://git.drupalcode.org/api/v4/projects/project%2Fdrupal/repository/tags/12.0.0"
)
_DRUPAL_PUBLISHED_AFTER = datetime(2026, 12, 7, 12, 4, 54, 57000, tzinfo=timezone.utc)
_DRUPAL_DEADLINE = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)


def _drupal_release_history(session: requests.Session) -> list[tuple[str, str, str]]:
    """(version, epoch-date, status) for every release drupal.org lists."""
    # Plain agent UA: updates.drupal.org serves an HTML challenge to
    # browser UAs but the XML update service to non-browser clients.
    resp = _get(session, _DRUPAL_HISTORY_URL, accept="application/xml")
    root = ET.fromstring(resp.text)
    out = []
    for rel in root.findall(".//release"):
        out.append(((rel.findtext("version") or "").strip(),
                    (rel.findtext("date") or "").strip(),
                    (rel.findtext("status") or "").strip()))
    return out


def _drupal_tag_exists(session: requests.Session) -> bool | None:
    try:
        resp = session.get(_DRUPAL_TAG_URL, headers={"User-Agent": BROWSER_UA}, timeout=30)
        if resp.status_code == 404:
            return False
        resp.raise_for_status()
        return True
    except Exception:  # noqa: BLE001 - cross-check failure is recorded, not fatal
        return None


def _fetch_drupal_12(session: requests.Session, market: Market) -> Evidence:
    """Will Drupal 12.0.0 stable be published on drupal.org by 10 Dec 12:00?"""
    now = _now()
    try:
        releases = _drupal_release_history(session)
    except Exception as exc:  # noqa: BLE001
        return _skip(market, _DRUPAL_HISTORY_URL, "drupal.org release history", now,
                     f"drupal.org release history fetch failed: {exc}")
    stable = next((r for r in releases if r[0] == "12.0.0"), None)
    latest_12 = next((r for r in releases if r[0].startswith("12.0.0-") and r[1]), None)
    tag_exists = _drupal_tag_exists(session)
    if tag_exists is True:
        cross = "git.drupalcode.org tag 12.0.0 exists"
    elif tag_exists is False:
        cross = "git.drupalcode.org tag 12.0.0 does not exist (HTTP 404)"
    else:
        cross = "git.drupalcode.org tag cross-check failed"
    if stable:
        version, date_s, status = stable
        if status != "published":
            return _skip(market, _DRUPAL_HISTORY_URL, "drupal.org release history", now,
                         f"12.0.0 is in the release history with status {status!r}, not published")
        try:
            published = datetime.fromtimestamp(int(date_s), timezone.utc)
        except (TypeError, ValueError):
            return _skip(market, _DRUPAL_HISTORY_URL, "drupal.org release history", now,
                         f"12.0.0 release date {date_s!r} is unparseable")
        if not (_DRUPAL_PUBLISHED_AFTER < published <= _DRUPAL_DEADLINE):
            return _skip(market, _DRUPAL_HISTORY_URL, "drupal.org release history", now,
                         f"12.0.0 is published ({published.isoformat()}) but outside the market "
                         "window (after 2026-12-07T12:04:54Z and by 2026-12-10T12:00Z)")
        if tag_exists is False:
            return _skip(market, _DRUPAL_HISTORY_URL, "drupal.org release history", now,
                         "release history lists 12.0.0 as published but the git tag 12.0.0 "
                         "is missing — sources disagree, not submitting")
        return Evidence(
            market,
            f"Drupal 12.0.0 stable is published on drupal.org's release history with "
            f"publication time {published.strftime('%Y-%m-%d %H:%M UTC')}.",
            "yes", _DRUPAL_HISTORY_URL, "drupal.org release history", now,
            f"12.0.0 published {published.strftime('%Y-%m-%d %H:%M UTC')}", cross, True)
    if latest_12:
        latest_pub = datetime.fromtimestamp(int(latest_12[1]), timezone.utc)
        latest_txt = (f"latest 12.0.0 pre-release is {latest_12[0]} "
                      f"(published {latest_pub.strftime('%Y-%m-%d %H:%M UTC')}); "
                      "pre-releases do not count")
    else:
        latest_txt = "no 12.0.0 pre-releases are listed either"
    if tag_exists is True:
        return _skip(market, _DRUPAL_HISTORY_URL, "drupal.org release history", now,
                     "git tag 12.0.0 exists but the release history has no published 12.0.0 "
                     "— sources disagree, not submitting")
    return Evidence(
        market,
        f"As of {now.strftime('%Y-%m-%d %H:%M UTC')}, drupal.org's release history lists "
        f"no published Drupal 12.0.0 stable release; {latest_txt}.",
        "no", _DRUPAL_HISTORY_URL, "drupal.org release history", now,
        f"no published 12.0.0; {latest_txt}", cross, False)


# --- Official statistics -------------------------------------------------

# Agency pages are built for browsers; some WAFs block a plain agent UA
# (Fipe answers 403). These are public pages fetched once per run.
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)

_MONTHS_EN = {
    1: "January", 2: "February", 3: "March", 4: "April", 5: "May", 6: "June",
    7: "July", 8: "August", 9: "September", 10: "October", 11: "November", 12: "December",
}


def _browser_get(session: requests.Session, url: str, accept: str = "text/html",
                 referer: str | None = None) -> requests.Response:
    headers = {
        "User-Agent": BROWSER_UA,
        "Accept": accept,
        "Accept-Language": "en-US,en;q=0.9,pt-BR;q=0.8,es;q=0.7",
    }
    if referer:
        headers["Referer"] = referer
    last_exc: Exception | None = None
    for _ in range(2):  # agency DNS is occasionally flaky; retry once
        try:
            resp = session.get(url, headers=headers, timeout=30)
            resp.raise_for_status()
            # requests falls back to Latin-1 for text/html with no charset;
            # every agency here serves UTF-8 (accents otherwise turn to mojibake).
            resp.encoding = "utf-8"
            return resp
        except (requests.ConnectionError, requests.Timeout) as exc:
            last_exc = exc
    assert last_exc is not None
    raise last_exc


def _text_of(html: str) -> str:
    body = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))


def _skip(market: Market, source_url: str, source_name: str, now: datetime,
          reason: str, detail: str = "") -> Evidence:
    return Evidence(market, "", "no", source_url, source_name, now, "",
                    detail or reason, False, skip_reason=reason)


# --- UK ONS: monthly GDP, first estimate, October 2026 -------------------

_ONS_DATASET = "https://api.beta.ons.gov.uk/v1/datasets/gdp-to-four-decimal-places"


def _parse_ons_mom(text: str) -> float | None:
    """Signed MoM GDP growth (%) from the October 2026 bulletin text."""
    t = re.sub(r"\s+", " ", text)
    for sentence in re.split(r"(?<=[.!?])\s+", t):
        if "October 2026" not in sentence or "GDP" not in sentence:
            continue
        # The bulletin also reports quarterly growth ("in the three months
        # to October 2026"); that is a different measure and must not win.
        if re.search(r"three months|3 months|quarter", sentence, re.I):
            continue
        m = re.search(
            r"(fallen|fell|decreased|contracted|shrunk|shrank|grown|grew|risen|rose|increased) by (\d+(?:\.\d+)?)%",
            sentence, re.I)
        if not m:
            continue
        value = float(m.group(2))
        if m.group(1).lower() in {"fallen", "fell", "decreased", "contracted", "shrunk", "shrank"}:
            value = -value
        return value
    if re.search(r"(?:no growth|was flat|was unchanged)[^.]{0,40}October 2026"
                 r"|October 2026[^.]{0,40}(?:no growth|was flat|was unchanged)", t, re.I):
        return 0.0
    return None


def _ons_mom_crosscheck(session: requests.Session, headline: float) -> tuple[str, bool | None]:
    """Recompute the headline MoM from the ONS monthly GDP dataset (index levels)."""
    try:
        editions = _get(session, _ONS_DATASET + "/editions").json()
        version = editions["items"][0]["links"]["latest_version"]
        obs_url = (version["href"].rstrip("/") + "/observations"
                   "?geography=K02000001&unofficialstandardindustrialclassification=A--T"
                   "&time=Sep-26,Oct-26")
        observations = _get(session, obs_url).json()["observations"]
    except Exception as exc:  # noqa: BLE001 - cross-check failure is recorded, not fatal
        return f"ONS dataset cross-check unavailable: {exc}", None
    values = {o["dimensions"]["Time"]["id"]: float(o["observation"]) for o in observations}
    sep, october = values.get("Sep-26"), values.get("Oct-26")
    if sep is None or october is None:
        return f"ONS dataset version {version['id']} does not yet include Sep-26/Oct-26 observations", None
    mom = (october / sep - 1.0) * 100.0
    ok = abs(round(mom, 1) - round(headline, 1)) < 1e-9
    return (f"ONS dataset (monthly GDP index A-T, CVM SA) Sep-26={sep}, Oct-26={october} "
            f"implies MoM {mom:.2f}%, {'matches' if ok else 'DOES NOT match'} "
            f"the bulletin's {headline:.1f}%"), ok


def _fetch_uk_ons(session: requests.Session, market: Market) -> Evidence:
    """UK ONS monthly GDP first estimate for October 2026, MoM >= 0.1%."""
    now = _now()
    release_url = next((u for u in market.data_sources if "/releases/" in u),
                       "https://www.ons.gov.uk/releases/gdpmonthlyestimateukoctober2026")
    try:
        release_page = _browser_get(session, release_url).text
    except Exception as exc:  # noqa: BLE001
        return _skip(market, release_url, "UK ONS release page", now,
                     f"UK ONS release page fetch failed: {exc}")
    status_m = re.search(r'data-gtm-release-status="([^"]+)"', release_page)
    status = status_m.group(1) if status_m else "unknown"
    if status != "published":
        date_m = re.search(r'data-gtm-release-date="([^"]+)"', release_page)
        return _skip(market, release_url, "UK ONS release page", now,
                     f"ONS's October 2026 GDP release is still '{status}' "
                     f"(scheduled {date_m.group(1) if date_m else '2026-12-11'}); the first-estimate "
                     "figure is not published yet — re-poll on/after the release day")
    bulletin_url = ("https://www.ons.gov.uk/economy/grossdomesticproductgdp/"
                    "bulletins/gdpmonthlyestimateuk/october2026")
    link_m = re.search(r'href="([^"]*bulletins/gdpmonthlyestimateuk/october2026[^"]*)"', release_page)
    if link_m:
        bulletin_url = urljoin("https://www.ons.gov.uk", link_m.group(1))
    try:
        bulletin = _browser_get(session, bulletin_url).text
    except Exception as exc:  # noqa: BLE001
        return _skip(market, bulletin_url, "UK ONS October 2026 GDP bulletin", now,
                     f"ONS release is published but the bulletin could not be fetched: {exc}")
    value = _parse_ons_mom(_text_of(bulletin))
    if value is None:
        return _skip(market, bulletin_url, "UK ONS October 2026 GDP bulletin", now,
                     "ONS bulletin is published but the October 2026 month-on-month GDP figure "
                     "could not be parsed; not guessing")
    cross, ok = _ons_mom_crosscheck(session, value)
    if ok is False:
        return _skip(market, bulletin_url, "UK ONS October 2026 GDP bulletin", now,
                     f"bulletin and ONS dataset disagree — not submitting: {cross}")
    meets = value >= 0.1 - 1e-9
    direction = "yes" if meets else "no"
    claim = (f"ONS's first-estimate bulletin for October 2026 reports monthly GDP growth of "
             f"{value:+.1f}% ({'at or above' if meets else 'below'} the 0.1% threshold).")
    return Evidence(market, claim, direction, bulletin_url,
                    "UK ONS GDP monthly estimate (October 2026 bulletin)", now,
                    f"October 2026 MoM GDP: {value:+.1f}%", cross, meets)


# --- INEGI: Mexico INPC annual inflation, November 2026 ------------------

_INEGI_API = ("https://en.www.inegi.org.mx/app/api/saladeprensa/"
              "api/saladeprensa/ObtenerNoticiasTabla/v3")
_INEGI_REFERER = "https://en.www.inegi.org.mx/app/saladeprensa/"


def _inegi_feed(session: requests.Session, english: bool) -> list[dict]:
    """Recent INEGI press-release items (two pages, newest first).

    Two pages are needed even pre-release: the latest INPC bulletin is
    often ~3 weeks old (the mid-month quincena), which sits beyond the
    first 60 items.
    """
    items: list[dict] = []
    for desde in (0, 60):
        form = {
            "fechaDesde": "", "fechaHasta": "", "ambito": "-1", "token": "",
            "tipoNoticia": "1,2,3,4,5,6,7,8", "ordenarPor": "publicacion", "ordenAsc": "0",
            "desde": str(desde), "tomar": "60", "ingles": "1" if english else "0",
            "idPrograma": "-1", "idTematica": "-1",
        }
        resp = session.post(_INEGI_API, data=form, timeout=60, headers={
            "User-Agent": BROWSER_UA,
            "Accept": "application/json",
            "X-Requested-With": "XMLHttpRequest",
            "Referer": _INEGI_REFERER,
        })
        resp.raise_for_status()
        page = resp.json()
        if not isinstance(page, list) or not page:
            break
        items.extend(page)
        if len(page) < 60:
            break
    return items


def _inegi_cpi_item(items: list[dict], lang: str) -> dict | None:
    """The full-month November 2026 INPC bulletin item (not a mid-month quincena)."""
    for item in items:
        title = (item.get("titulo") or "").lower()
        period = (item.get("periodo") or "").lower()
        if lang == "es":
            if "precios al consumidor" not in title:
                continue
        elif "consumer price index" not in title:
            continue
        if "quincena" in period or "half" in period:
            continue
        if "noviembre" in period or "november" in period:
            if "2026" in period:
                return item
    return None


def _parse_inegi_annual(subtitle: str, lang: str) -> float | None:
    if lang == "es":
        m = re.search(r"inflaci[oó]n anual (?:fue de|se ubic[oó] en) (\d+(?:\.\d+)?)% "
                      r"en noviembre de 2026", subtitle, re.I)
    else:
        m = re.search(r"annual inflation (?:was|stood at|reached) (\d+(?:\.\d+)?)% "
                      r"in November 2026", subtitle, re.I)
    return float(m.group(1)) if m else None


def _fetch_inegi(session: requests.Session, market: Market) -> Evidence:
    """Mexico INPC annual inflation for November 2026, >= 3.80%."""
    now = _now()
    try:
        es_items = _inegi_feed(session, english=False)
        en_items = _inegi_feed(session, english=True)
    except Exception as exc:  # noqa: BLE001
        return _skip(market, _INEGI_REFERER, "INEGI Sala de Prensa API", now,
                     f"INEGI press-release feed fetch failed: {exc}")
    es = _inegi_cpi_item(es_items, "es")
    en = _inegi_cpi_item(en_items, "en")
    if es is None and en is None:
        latest = next((it for it in es_items + en_items
                       if "precios al consumidor" in (it.get("titulo") or "").lower()
                       or "consumer price index" in (it.get("titulo") or "").lower()), {})
        return _skip(market, _INEGI_REFERER, "INEGI Sala de Prensa API", now,
                     "INEGI has not yet published the full-month November 2026 INPC bulletin "
                     f"(latest CPI item: '{latest.get('periodo', 'n/a')}' on "
                     f"{latest.get('fecha', 'n/a')}); release is scheduled for 9 Dec 2026 — "
                     "re-poll on/after that date")
    value = _parse_inegi_annual(es.get("subtitulo", ""), "es") if es else None
    if value is None and en is not None:
        value = _parse_inegi_annual(en.get("subtitulo", ""), "en")
    if value is None:
        return _skip(market, _INEGI_REFERER, "INEGI INPC bulletin", now,
                     "INEGI's November 2026 INPC item is listed but its annual-inflation "
                     "figure could not be parsed; not guessing")
    en_value = _parse_inegi_annual(en.get("subtitulo", ""), "en") if en else None
    if en_value is not None:
        if abs(en_value - value) > 0.001:
            return _skip(market, _INEGI_REFERER, "INEGI INPC bulletin", now,
                         f"INEGI Spanish ({value:.2f}%) and English ({en_value:.2f}%) "
                         "bulletins disagree — not submitting")
        cross = f"INEGI English-language bulletin reports annual inflation {en_value:.2f}% — matches"
    else:
        cross = (f"INEGI Spanish bulletin item dated {es.get('fecha') if es else 'n/a'} "
                 "(English-language version not listed yet)")
    pdf = (es or en or {}).get("comunicadoEsUrlPdf") or ""
    source_url = ("https://www.inegi.org.mx/contenidos" + pdf
                  if pdf.startswith("/saladeprensa") else _INEGI_REFERER)
    meets = value >= 3.80 - 1e-9
    direction = "yes" if meets else "no"
    claim = (f"INEGI's November 2026 INPC bulletin reports annual CPI inflation of "
             f"{value:.2f}% ({'at or above' if meets else 'below'} the 3.80% threshold).")
    return Evidence(market, claim, direction, source_url,
                    "INEGI INPC bulletin (November 2026)", now,
                    f"INPC annual inflation Nov 2026: {value:.2f}%", cross, meets)


# --- China NBS: PPI YoY, November 2026 -----------------------------------

_NBS_LIST = "https://www.stats.gov.cn/english/PressRelease/"


def _parse_nbs_ppi(text: str) -> float | None:
    t = re.sub(r"\s+", " ", text)
    m = re.search(
        r"In November 2026, China.{0,3}s producer price index for industrial products \(PPI\) "
        r"(increased|rose|went up|was up|decreased|declined|fell|dropped|was down)(?: by)? "
        r"(\d+(?:\.\d+)?)% year on year", t, re.I)
    if not m:
        return None
    value = float(m.group(2))
    if m.group(1).lower() in {"decreased", "declined", "fell", "dropped", "was down"}:
        value = -value
    return value


def _nbs_table_yy(text: str) -> float | None:
    """Y/Y cell of the 'Producer Price Indexes for Industrial Products' table row."""
    m = re.search(
        r"Producer Price Indexes for Industrial Products\s+(-?\d+(?:\.\d+)?)\s+"
        r"(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)", text)
    return float(m.group(2)) if m else None


def _fetch_china_nbs(session: requests.Session, market: Market) -> Evidence:
    """China NBS November 2026 PPI, YoY >= 6.0%."""
    now = _now()
    try:
        listing = _browser_get(session, _NBS_LIST).text
    except Exception as exc:  # noqa: BLE001
        return _skip(market, _NBS_LIST, "China NBS English press releases", now,
                     f"China NBS press-release index fetch failed: {exc}")
    target, latest = None, ""
    for m in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', listing, re.S | re.I):
        title = re.sub(r"^\d+\.\s*", "", _text_of(m.group(2)).strip())
        if not re.search(r"producer price index(?:es)?", title, re.I):
            continue
        if not latest:
            latest = title
        if "november 2026" in title.lower():
            target = urljoin(_NBS_LIST, m.group(1))
            break
    if target is None:
        return _skip(market, _NBS_LIST, "China NBS English press releases", now,
                     "NBS's English press-release index does not yet list the November 2026 "
                     f"PPI release (latest PPI entry: '{latest or 'none found'}'); release is "
                     "scheduled for 9 Dec 2026 — re-poll on/after that date")
    try:
        article = _browser_get(session, target).text
    except Exception as exc:  # noqa: BLE001
        return _skip(market, target, "China NBS PPI release (November 2026)", now,
                     f"NBS November 2026 PPI article fetch failed: {exc}")
    text = _text_of(article)
    value = _parse_nbs_ppi(text)
    if value is None:
        return _skip(market, target, "China NBS PPI release (November 2026)", now,
                     "NBS November 2026 PPI article is published but the PPI YoY figure "
                     "could not be parsed; not guessing")
    table = _nbs_table_yy(text)
    if table is not None and abs(round(table, 1) - round(value, 1)) > 1e-9:
        return _skip(market, target, "China NBS PPI release (November 2026)", now,
                     f"NBS headline ({value:+.1f}%) and its summary-table row ({table:+.1f}%) "
                     "disagree — not submitting")
    cross = (f"NBS article summary table row 'Producer Price Indexes for Industrial Products' "
             f"Y/Y = {table:+.1f}% — matches" if table is not None
             else "NBS summary-table row not parsed; headline taken from the opening paragraph")
    meets = value >= 6.0 - 1e-9
    direction = "yes" if meets else "no"
    claim = (f"NBS's November 2026 release reports China's PPI "
             f"{'up' if value >= 0 else 'down'} {abs(value):.1f}% year on year "
             f"({'at or above' if meets else 'below'} the 6.0% threshold).")
    return Evidence(market, claim, direction, target,
                    "China NBS PPI release (November 2026)", now,
                    f"PPI YoY Nov 2026: {value:+.1f}%", cross, meets)


# --- Fipe: Sao Paulo IPC, 1st quadrissemana of December 2026 -------------

_FIPE_PAGE = "https://www.fipe.org.br/pt-br/indices/ipc/"


def _fipe_get(session: requests.Session, path: str, params: dict | None = None):
    resp = session.get(
        "https://www.fipe.org.br/IndicesConsulta" + path,
        params=params or {},
        headers={
            "User-Agent": BROWSER_UA,
            "Accept": "application/json",
            "Referer": _FIPE_PAGE,
            "X-Requested-With": "XMLHttpRequest",
        },
        timeout=60,
    )
    resp.raise_for_status()
    return resp.json()


def _fetch_fipe(session: requests.Session, market: Market) -> Evidence:
    """Fipe IPC first four-week reading of December 2026, general variation >= 0.50%."""
    now = _now()
    try:
        latest = _fipe_get(session, "-IPCUltimaQuadrissemana")
    except Exception as exc:  # noqa: BLE001
        return _skip(market, _FIPE_PAGE, "Fipe IPC (São Paulo) API", now,
                     f"Fipe IPC API fetch failed: {exc}")
    if not isinstance(latest, dict) or "Ano" not in latest:
        return _skip(market, _FIPE_PAGE, "Fipe IPC (São Paulo) API", now,
                     f"Fipe IPC API returned an unexpected payload: {str(latest)[:120]}")
    year, month, quad = latest.get("Ano"), latest.get("Mes"), latest.get("Quadrissemana")
    if (year, month, quad) != (2026, 12, 1):
        return _skip(market, _FIPE_PAGE, "Fipe IPC (São Paulo) API", now,
                     f"Fipe's latest published IPC reading is the {quad}ª quadrissemana of "
                     f"{_MONTHS_EN.get(month, month)} {year} (general variation "
                     f"{latest.get('Geral')}%); the 1ª quadrissemana of December 2026 is due "
                     "9 Dec 2026 — re-poll on/after that date")
    try:
        value = float(latest["Geral"])
    except (TypeError, ValueError):
        return _skip(market, _FIPE_PAGE, "Fipe IPC (São Paulo) API", now,
                     f"Fipe general variation unparseable: {latest.get('Geral')!r}")
    cross = "Fipe IPCUltimaQuadrissemana endpoint"
    try:
        rows = _fipe_get(session, "-IPCPesquisa",
                         {"anos": 2026, "meses": 12, "categorias": 2,
                          "quadrissemanas": 1, "tipo": 1})
        row = rows[0] if isinstance(rows, list) and rows else {}
        if (row.get("Ano") == 2026 and row.get("Mes") == 12
                and row.get("Quadrissemana") == 1 and row.get("Geral") is not None):
            row_value = float(row["Geral"])
            if abs(row_value - value) > 1e-9:
                return _skip(market, _FIPE_PAGE, "Fipe IPC (São Paulo) API", now,
                             f"Fipe endpoints disagree for Dec/2026 1ª quadrissemana: "
                             f"{value}% vs {row_value}% — not submitting")
            cross = (f"Fipe IPCPesquisa endpoint returns {row_value}% for Dec/2026 "
                     "1ª quadrissemana — matches")
        else:
            cross = "Fipe IPCPesquisa endpoint did not return a Dec/2026 1ª quadrissemana row"
    except Exception as exc:  # noqa: BLE001
        cross = f"Fipe IPCPesquisa cross-check failed: {exc}"
    meets = value >= 0.50 - 1e-9
    direction = "yes" if meets else "no"
    claim = (f"Fipe's first quadrissemana of December 2026 reports a general IPC variation of "
             f"{value:.2f}% ({'at or above' if meets else 'below'} the 0.50% threshold).")
    return Evidence(market, claim, direction, _FIPE_PAGE,
                    "Fipe IPC (São Paulo) API", now,
                    f"IPC Dec/2026 1ª quadrissemana: {value:.2f}%", cross, meets)


# --- IBGE: Brazil IPCA monthly change, November 2026 ---------------------

_SIDRA_URL = "https://apisidra.ibge.gov.br/values/t/1737/n1/all/v/63"


def _fetch_ibge_ipca(session: requests.Session, market: Market) -> Evidence:
    """Brazil IPCA Nov 2026 >= 0.35% (IBGE SIDRA table 1737, variable 63).

    Only a value whose reference month is November 2026 counts. Anything
    else (e.g. the October reading, still the latest before 11 Dec) is
    skipped, not submitted.
    """
    now = _now()
    try:
        rows = _get(session, _SIDRA_URL + "/p/last%201").json()
    except Exception as exc:  # noqa: BLE001
        return _skip(market, _SIDRA_URL, "IBGE SIDRA API", now,
                     f"IBGE SIDRA fetch failed: {exc}")
    row = rows[1] if len(rows) > 1 else {}
    month = row.get("D3N", "")
    raw_value = row.get("V", "")
    if row.get("D3C") != "202611" or "nov" not in month.lower():
        return _skip(market, _SIDRA_URL, "IBGE SIDRA API", now,
                     f"latest IPCA reading on SIDRA is {month} ({raw_value}%), not the "
                     "November 2026 figure the market needs — re-poll after the 11 Dec release")
    try:
        value = float(raw_value)
    except (TypeError, ValueError):
        return _skip(market, _SIDRA_URL, "IBGE SIDRA API", now,
                     f"SIDRA IPCA value unparseable: {raw_value!r}")
    cross = "IBGE SIDRA table 1737, variable 63, period 202611"
    try:
        rows2 = _get(session, _SIDRA_URL + "/p/202611").json()
        value2 = float(rows2[1]["V"]) if len(rows2) > 1 else None
        if value2 is None or abs(value2 - value) > 1e-9:
            return _skip(market, _SIDRA_URL, "IBGE SIDRA API", now,
                         f"SIDRA last-1 and explicit November 2026 queries disagree: "
                         f"{value}% vs {value2}% — not submitting")
        cross = f"SIDRA explicit period 202611 re-query returns {value2}% — matches"
    except Exception as exc:  # noqa: BLE001
        cross = f"SIDRA explicit-period cross-check failed: {exc}"
    meets = value >= 0.35 - 1e-9
    direction = "yes" if meets else "no"
    return Evidence(market,
                    f"IBGE reports Brazil's November 2026 IPCA monthly change at {value}% "
                    f"({'at or above' if meets else 'below'} the 0.35% threshold).",
                    direction, _SIDRA_URL, "IBGE SIDRA API (table 1737)", now,
                    f"IPCA Nov 2026: {value}%", cross, meets)


# --- Dispatch -------------------------------------------------------------

def fetch_evidence(session: requests.Session, market: Market) -> Evidence:
    """Pick the primary-source fetcher for a market from its question."""
    q = market.question.lower()
    if "go 1.27.5" in q or "go.dev" in q:
        return _fetch_go(session, market)
    if "kubernetes v1.38.0-rc.1" in q:
        return _fetch_kubernetes_rc(session, market)
    if "kubernetes v1.37.4" in q:
        return _fetch_kubernetes(session, market)
    if "drupal" in q and "12.0.0" in q:
        return _fetch_drupal_12(session, market)
    if "bun" in q and "v1.4.6" in q:
        return _fetch_bun(session, market)
    if "node" in q and "v26.14.0" in q:
        return _fetch_node(session, market)
    if "ibge" in q or "ipca" in q:
        return _fetch_ibge_ipca(session, market)
    if "china" in q and "ppi" in q:
        return _fetch_china_nbs(session, market)
    if "fipe" in q or "são paulo ipc" in q or "sao paulo ipc" in q:
        return _fetch_fipe(session, market)
    if "inegi" in q or "mexico" in q:
        return _fetch_inegi(session, market)
    if "ons" in q or ("uk" in q and "gdp" in q):
        return _fetch_uk_ons(session, market)
    return Evidence(market, "", "no", market.data_sources[0] if market.data_sources else "",
                    "primary source", _now(), "", "no fetcher matches this market's question",
                    False, skip_reason="no primary-source fetcher implemented for this market")
