#!/usr/bin/env python3
"""
Board discovery: finds company job boards for you and adds the checked ones to boards.yaml.

The crawler reads companies' public job boards on twelve sweepable ATS platforms (Greenhouse,
Lever US/EU, Ashby, SmartRecruiters, Workable, BambooHR, Rippling, Gem, Recruitee, Breezy, Pinpoint,
Polymer) plus four URL-only platforms (Workday, Eightfold, Oracle Recruiting Cloud, Phenom). Nobody
should have to hand-list those boards, so this script finds them, for any role, any industry, any
company:

  --sweep           Harvest company board names for the twelve sweepable ATSes from the free Common
                    Crawl URL index, then read each board's public API and add only the companies
                    with at least one open posting whose title matches your filters.yaml
                    include_titles AND whose location passes the same location rule crawl.py applies
                    (locations.py). Bounded: a run stops after --max-minutes (3 by default) and
                    continues where it stopped on the next run, page by page. This is the default
                    way to build a real board list.
  --urls FILE|-     Any job or careers URLs (a web search's results, a pasted list, anything): reads
                    the ATS and board name from each (all supported ATSes, including Workday,
                    Eightfold, Oracle and Phenom), checks the board is live, dedupes, and adds it.
  --company NAME..  Guesses each company's board name on the twelve guessable ATSes, checks each
                    guess, adds the hits, and reports the misses honestly.
  --queries         Prints web-search queries for your titles; feed the result URLs to --urls.

Options: --dry-run (change nothing), --json (machine-readable result), --limit N (most boards to
check against their APIs this run; it does not bound the index harvest), --max-minutes M (the sweep's
whole time budget, index harvest included; 0 = no limit), --workers N, --ats a,b (restrict the
sweep), --refresh-index, --selftest (offline).

How long a sweep takes: the first run is the slowest, because it reads the Common Crawl index before
it can check any board; on a slow day that harvest needs several 3-minute runs to finish (each run
continues it). Later runs reuse the harvest and spend their time checking boards: about 1 to 3
minutes for 150 boards. When the index is overloaded (HTTP 5xx), a domain is skipped after a few
failures in a row, the fallback advice is printed at once, and the run ends within its budget.

Rows this script adds carry `source: discover:<mode>` and an `added:` date, so they can always be
told apart from rows you wrote. It never removes or edits an existing row.

Politeness: a clear User-Agent, timeouts on every call, a few workers at most with a pause between
calls, retries with back-off on the index, and a cache under cache/ (gitignored) so no work is
repeated: the harvested index is reused for the same crawl, and a board already checked against the
same titles is not checked again for two weeks.

HONEST BY CONSTRUCTION: a board is added only after its own public API answered with real postings.
A guess that did not answer is reported as a miss, never added.
"""
import argparse, hashlib, json, random, re, sys, threading, time
import urllib.request, urllib.error, urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta
from pathlib import Path

from http_util import read_url, UA, OutOfTime  # sibling module: gzip, retry, time budget
import ats_more  # sibling module: BambooHR no-redirect helper
import locations  # sibling module: the location rule crawl.py applies, shared so both agree
import titles as title_rule  # sibling module: the title rule crawl.py applies, shared so both agree
import config_files  # sibling module: reads the settings files, with plain errors

HERE = Path(__file__).resolve().parent
TRACKER = HERE.parent / "tracker.html"   # present only in the full release, never in the crawler-only repo
BOARDS = HERE / "boards.yaml"
FILTERS = HERE / "filters.yaml"
CACHE_DIR = HERE / "cache"

SWEEP_ATSES = ("greenhouse", "lever", "ashby", "smartrecruiters", "workable",
               "bamboohr", "rippling", "gem", "recruitee", "breezy", "pinpoint", "polymer")
GUESS_ATSES = SWEEP_ATSES  # Workday/Eightfold/Oracle/Phenom need tenant/host/site (--urls only)
URLS_ONLY_ATSES = ("workday", "eightfold", "oracle", "phenom")
ATSES = SWEEP_ATSES + URLS_ONLY_ATSES

# Hosts that rate-limit aggressively get fewer parallel checks.
FAMILY_WORKERS = {"workable": 2}
RETRY_WORKERS = 4
MAX_FAILS = 2
UNCHECKED = "unchecked"

# Common Crawl URL index (CDX server). Newest crawl id: the first entry of collinfo.json.
# Pagination, as the live API answers it:
#   <cdx-api>?url=<domain>/*&output=json&showNumPages=true  ->  {"pages": N, "pageSize": 5, "blocks": B}
#   <cdx-api>?url=<domain>/*&output=json&fl=url&page=K      ->  one JSON object per line, K = 0..N-1
# The server answers some queries with HTTP 504; those are retried with back-off, then the next
# older crawl is tried.
COLLINFO = "https://index.commoncrawl.org/collinfo.json"
CDX_DOMAINS = {
    "greenhouse": ("boards.greenhouse.io", "job-boards.greenhouse.io"),
    "lever": ("jobs.lever.co", "jobs.eu.lever.co"),
    "ashby": ("jobs.ashbyhq.com",),
    "smartrecruiters": ("jobs.smartrecruiters.com", "careers.smartrecruiters.com"),
    "workable": ("apply.workable.com",),
    "bamboohr": ("*.bamboohr.com",),
    "rippling": ("ats.rippling.com",),
    "gem": ("jobs.gem.com",),
    "recruitee": ("*.recruitee.com",),
    "breezy": ("*.breezy.hr",),
    "pinpoint": ("*.pinpointhq.com",),
    "polymer": ("jobs.polymer.co",),
}
INDEX_MAX_PAGES = 20          # per domain: bounds one harvest
INDEX_MAX_5XX = 4             # consecutive 5xx / timeouts from the index for one domain: skip it this run
DEFAULT_MAX_MINUTES = 3.0     # a sweep's whole time budget (index harvest + board checks)
HARVEST_SHARE = 2 / 3         # the index harvest may use at most this share of the budget
WITHOUT_INDEX = ("To add boards without the index: discover.py --company \"Name\" \"Other Name\", "
                 "or discover.py --queries, run those searches, and pipe the result URLs into "
                 "discover.py --urls -")
FALLBACK_ADVICE = ("The Common Crawl index is not answering right now (it is often overloaded). "
                   "Boards already harvested are still checked, and the sweep tries the index again "
                   "next run. " + WITHOUT_INDEX)
INDEX_REUSE_DAYS = 45         # a harvested index is reused this long when collinfo is unreachable
RECHECK_DAYS = 14             # a board checked against the same titles is skipped this long
DEAD_RECHECK_DAYS = 45        # a board that 404'd or had no postings is skipped this long
DEFAULT_SWEEP_LIMIT = 150
DEFAULT_WORKERS = 4
PAUSE_SECONDS = 0.3           # each worker pauses this long after each call
SLOW_DOWN_SECONDS = 30        # wait at least this long after a 503 from the index (its FAQ: slow down)

GH_RESERVED = {"embed", "v1", "api", "job_app", "job_board", "jobs"}
WORKABLE_RESERVED = {"api", "j", "careers", "jobs"}
NAME_SUFFIXES = {"inc", "llc", "ltd", "corp", "corporation", "co", "company", "technologies",
                 "technology", "labs", "group", "holdings", "hq", "the", "plc", "gmbh"}


# HTTP (one small class, so the selftest can swap in a fake with no network)
class IndexDown(Exception):
    """The index failed INDEX_MAX_5XX times in a row for one domain."""


class HttpStatus(Exception):
    def __init__(self, code, url=""):
        super().__init__(f"HTTP {code}")
        self.code = code
        self.url = url


class Http:
    def __init__(self, timeout=20, clock=time.monotonic):
        self.timeout = timeout
        self.clock = clock
        self.deadline = None   # set by Ctx: every read, retry and curl fallback stops there

    def _open(self, req, timeout):
        try:
            return read_url(req, timeout or self.timeout, deadline=self.deadline, clock=self.clock)
        except urllib.error.HTTPError as e:
            raise HttpStatus(e.code, req.full_url)

    def get_text(self, url, timeout=None):
        return self._open(urllib.request.Request(url, headers={"User-Agent": UA}), timeout)

    def get_json(self, url, timeout=None):
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
        return json.loads(self._open(req, timeout))

    def get_json_no_redirect(self, url, timeout=None):
        try:
            return ats_more.get_json_here(url, timeout=timeout or self.timeout, deadline=self.deadline)
        except urllib.error.HTTPError as e:
            raise HttpStatus(e.code, url)

    def post_json(self, url, body, timeout=None):
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers={
            "User-Agent": UA, "Accept": "application/json", "Content-Type": "application/json"})
        return json.loads(self._open(req, timeout))


def log(msg):
    print(msg, file=sys.stderr, flush=True)


# URL -> (ats, slug).  The same parser serves --urls and the Common Crawl harvest.
_LOCALE = re.compile(r"^[a-z]{2}(-[A-Za-z]{2})?$")


def canon_slug(seg):
    """Percent-encoded, trimmed board name, or None if it can't be one. Kept percent-encoded so it
    drops straight into an API URL (crawl.py builds URLs from it with no further quoting)."""
    s = urllib.parse.unquote(seg or "").strip()
    if not s or len(s) > 100:
        return None
    q = urllib.parse.quote(s, safe="-._~")
    return q if re.fullmatch(r"[A-Za-z0-9%._~-]+", q) and not q.startswith(".") else None


_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._%-]*$")


def clean_slug(ats, slug):
    """Validate and normalize a board slug for `ats`, or return None."""
    if not isinstance(slug, str):
        return None
    slug = slug.strip()
    if ats == "lever" and slug.startswith("eu/"):
        return slug if _SLUG_RE.match(slug[3:]) else None
    if ats in ("eightfold", "oracle", "phenom"):
        return slug if slug and not re.search(r"\s|://|#", slug) else None
    if ats == "workday":
        parts = slug.replace("|", "/").split("/")
        if len(parts) != 3 or not all(_SLUG_RE.match(p or "") for p in parts):
            return None
        return "/".join(parts)
    return slug if _SLUG_RE.match(slug) else None


def board_from_url(url):
    """(ats, slug) for a public board URL, or None."""
    ats, slug, _ = parse_board_url(url)
    return (ats, slug) if ats and slug else None


def parse_board_url(url):
    """Returns (ats, slug, None) on success or (None, None, reason). Workday slugs are
    'tenant/host/site'; Lever EU slugs are 'eu/<slug>'; Eightfold/Oracle/Phenom use host|domain or
    host|site shapes."""
    u = (url or "").strip().strip("<>()[]\"'.,;")
    if not u:
        return None, None, "empty"
    if not re.match(r"^[a-z][a-z0-9+.-]*://", u, re.I):
        u = "https://" + u
    p = urllib.parse.urlparse(u)
    host = (p.hostname or "").lower()
    segs = [s for s in (p.path or "").split("/") if s]
    q = urllib.parse.parse_qs(p.query)

    def first(xs, reserved=()):
        return canon_slug(xs[0]) if xs and xs[0].lower() not in reserved else None

    if host == "greenhouse.io" or host.endswith(".greenhouse.io"):
        if q.get("for"):
            s = canon_slug(q["for"][0])
        elif host.startswith("boards-api."):
            s = canon_slug(segs[2]) if len(segs) >= 3 and segs[:2] == ["v1", "boards"] else None
        else:
            s = first(segs, GH_RESERVED)
        return ("greenhouse", s, None) if s else (None, None, "Greenhouse URL without a board name")
    if host in ("jobs.eu.lever.co", "api.eu.lever.co"):
        s = first(segs[2:] if host == "api.eu.lever.co" and segs[:2] == ["v0", "postings"] else segs)
        return ("lever", f"eu/{s}", None) if s else (None, None, "Lever EU URL without a board name")
    if host == "jobs.lever.co" or host == "api.lever.co":
        s = first(segs[2:] if host == "api.lever.co" and segs[:2] == ["v0", "postings"] else segs)
        return ("lever", s, None) if s else (None, None, "Lever URL without a board name")
    if host == "jobs.ashbyhq.com":
        s = first(segs, {"api"})
        return ("ashby", s, None) if s else (None, None, "Ashby URL without a board name")
    if host == "api.ashbyhq.com":
        s = canon_slug(segs[2]) if len(segs) >= 3 and segs[:2] == ["posting-api", "job-board"] else None
        return ("ashby", s, None) if s else (None, None, "Ashby API URL without a board name")
    if host in ("jobs.smartrecruiters.com", "careers.smartrecruiters.com"):
        s = first(segs)
        return ("smartrecruiters", s, None) if s else (None, None, "SmartRecruiters URL without a company")
    if host == "api.smartrecruiters.com":
        s = canon_slug(segs[2]) if len(segs) >= 3 and segs[:2] == ["v1", "companies"] else None
        return ("smartrecruiters", s, None) if s else (None, None, "SmartRecruiters API URL without a company")
    if host == "apply.workable.com":
        if segs[:1] == ["api"]:
            i = segs.index("accounts") + 1 if "accounts" in segs else len(segs)
            s = canon_slug(segs[i]) if i < len(segs) else None
        else:
            s = first(segs, WORKABLE_RESERVED)
        return ("workable", s, None) if s else (None, None, "Workable URL without an account")
    if host.endswith(".workable.com") and host.count(".") == 2 and host.split(".")[0] not in ("www", "apply", "jobs"):
        return "workable", canon_slug(host.split(".")[0]), None
    if host.endswith(".bamboohr.com") and host.count(".") == 2:
        sub = host.split(".")[0]
        if sub not in ("www", "app", "api"):
            s = canon_slug(sub)
            return ("bamboohr", s, None) if s else (None, None, "BambooHR URL without a company")
    if host == "ats.rippling.com":
        rest = segs[1:] if segs and _LOCALE.match(segs[0]) else segs
        s = first(rest, {"jobs", "api"})
        return ("rippling", s, None) if s else (None, None, "Rippling URL without a board name")
    if host == "jobs.gem.com":
        s = first(segs, {"api"})
        return ("gem", s, None) if s else (None, None, "Gem URL without a board name")
    if host.endswith(".recruitee.com") and host.count(".") == 2:
        sub = host.split(".")[0]
        if sub not in ("www", "app", "api"):
            s = canon_slug(sub)
            return ("recruitee", s, None) if s else (None, None, "Recruitee URL without a company")
    if host.endswith(".breezy.hr") and host.count(".") == 2:
        sub = host.split(".")[0]
        if sub not in ("www", "app", "api"):
            s = canon_slug(sub)
            return ("breezy", s, None) if s else (None, None, "Breezy URL without a company")
    if host.endswith(".pinpointhq.com") and host.count(".") == 2:
        sub = host.split(".")[0]
        if sub not in ("www", "app", "api"):
            s = canon_slug(sub)
            return ("pinpoint", s, None) if s else (None, None, "Pinpoint URL without a company")
    if host == "jobs.polymer.co":
        s = first(segs, {"api"})
        return ("polymer", s, None) if s else (None, None, "Polymer URL without an organization")
    if host.endswith(".myworkdayjobs.com"):
        parts = host.split(".")
        if len(parts) != 4:
            return None, None, "Workday host not in the tenant.wdN.myworkdayjobs.com shape"
        tenant, wd = parts[0], parts[1]
        if segs[:2] == ["wday", "cxs"] and len(segs) >= 4:
            site = segs[3]
        else:
            rest = segs[1:] if segs and _LOCALE.match(segs[0]) else segs
            site = rest[0] if rest else None
        site = canon_slug(site) if site else None
        return ("workday", f"{tenant}/{wd}/{site}", None) if site else (None, None, "Workday URL without a site name")
    if host.endswith(".myworkdaysite.com"):
        wd = host.split(".")[0]
        if len(segs) >= 3 and segs[0] == "recruiting":
            return "workday", f"{segs[1].lower()}/{wd}/{canon_slug(segs[2])}", None
        return None, None, "Workday site URL not in the /recruiting/<tenant>/<site> shape"
    if len(segs) >= 3 and segs[0] == "careers" and segs[1] == "job" and segs[2].isdigit():
        dom = (q.get("domain") or q.get("microsite") or [""])[0].strip().lower()
        if dom:
            return "eightfold", f"{host}|{dom}", None
    if ".oraclecloud.com" in host and len(segs) >= 5 and segs[:2] == ["hcmUI", "CandidateExperience"] and segs[3] == "sites":
        return "oracle", f"{host}|{segs[4]}", None
    if len(segs) >= 4 and segs[2] == "job" and re.fullmatch(r"[a-z]{2}", segs[0], re.I) and re.fullmatch(r"[a-z]{2}", segs[1], re.I):
        country, lang = segs[0].lower(), segs[1].lower()
        return "phenom", host if (country, lang) == ("us", "en") else f"{host}|{lang}_{country}|{country}", None
    if "gh_jid=" in (p.query or ""):
        return None, None, ("a company-hosted Greenhouse page: the board name is not in the URL, "
                            "so try --company with the company's name")
    return None, None, "not a URL on a supported ATS"


def extract_urls(text):
    """Every URL-ish token in free text (a search-result dump, a pasted list, JSON...)."""
    found = re.findall(r"https?://[^\s<>\"'()\[\]{}|,]+", text or "")
    hosts = (r"(?:[\w.-]+\.)?(?:greenhouse\.io|lever\.co|ashbyhq\.com|smartrecruiters\.com|"
             r"workable\.com|bamboohr\.com|rippling\.com|gem\.com|recruitee\.com|breezy\.hr|"
             r"pinpointhq\.com|polymer\.co|myworkdayjobs\.com|myworkdaysite\.com|oraclecloud\.com)")
    for m in re.finditer(r"(?<![\w/.:-])(" + hosts + r"/[^\s<>\"'()\[\]{}|,]*)", text or "", re.I):
        found.append(m.group(1))
    out, seen = [], set()
    for u in found:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


# Board probes: read one board's public API, return what is really there
def _pretty(slug):
    s = urllib.parse.unquote(slug.split("/")[0])
    s = re.sub(r"[-_]+", " ", s).strip()
    return s.title() if s == s.lower() else s


def probe(ats, slug, http, sleep=time.sleep, tries=3, left=None, F=None):
    """{status: live|empty|dead|error, count, titles, jobs, name, error}. `jobs` holds each posting's
    title, location and remote flag, so the location rule can be applied. `name` is the company name when
    the API gives one, else None. A transient failure (a cut-off read, a timeout, HTTP 429 or 5xx)
    is retried after a pause, so a flaky connection is not reported as a missing board. `left`, a
    function giving the seconds left in the run (None: no limit), stops the retries in time."""
    for k in range(tries):
        res = _probe_once(ats, slug, http, F=F)
        transient = res["status"] == "error" and not re.match(r"HTTP 4(?!29)", res["error"] or "")
        if not transient or k == tries - 1:
            return res
        lt = left() if left else None
        if lt is not None and lt <= 2.0 * (k + 1):
            return res
        sleep(2.0 * (k + 1))
    return res


def _probe_once(ats, slug, http, F=None):
    res = {"ats": ats, "slug": slug, "status": "error", "count": 0, "titles": [], "jobs": [], "name": None,
           "error": None}

    def J(title, location="", remote=None):
        return {"title": title or "", "location": location or "", "remote": remote}

    def _lever_fetch(s):
        url = (f"https://api.eu.lever.co/v0/postings/{s[3:]}?mode=json"
               if s.startswith("eu/") else f"https://api.lever.co/v0/postings/{s}?mode=json")
        return http.get_json(url)

    try:
        if ats == "greenhouse":
            d = http.get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")
            jobs = [J(j.get("title"), (j.get("location") or {}).get("name") if isinstance(j.get("location"), dict)
                      else j.get("location")) for j in d.get("jobs", [])]
        elif ats == "lever":
            try:
                d = _lever_fetch(slug)
            except HttpStatus as e:
                if e.code == 404 and not slug.startswith("eu/"):
                    d = _lever_fetch("eu/" + slug)
                    res["slug"] = "eu/" + slug
                else:
                    raise
            jobs = []
            for j in (d if isinstance(d, list) else []):
                loc = (j.get("categories") or {}).get("location") or ""
                jobs.append(J(j.get("text"), loc, "remote" in loc.lower() or None))
        elif ats == "ashby":
            d = http.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
            jobs = [J(j.get("title"), j.get("location"), j.get("isRemote"))
                    for j in d.get("jobs", []) if j.get("isListed") is not False]
        elif ats == "smartrecruiters":
            jobs, offset = [], 0
            while offset < 1000:
                d = http.get_json(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100&offset={offset}")
                content = d.get("content", []) if isinstance(d, dict) else []
                for j in content:
                    loc = j.get("location") or {}
                    place = ", ".join(x for x in (loc.get("city"), loc.get("region"), loc.get("country")) if x)
                    jobs.append(J(j.get("name"), place, True if loc.get("remote") else None))
                    res["name"] = res["name"] or ((j.get("company") or {}).get("name"))
                total = d.get("totalFound") if isinstance(d, dict) and isinstance(d.get("totalFound"), int) else None
                offset += 100
                if not content or (total is not None and offset >= total) or (total is None and len(content) < 100):
                    break
        elif ats == "workable":
            d = http.get_json(f"https://apply.workable.com/api/v1/widget/accounts/{slug}")
            jobs = [J(j.get("title"), ", ".join(x for x in (j.get("city"), j.get("country")) if x),
                      True if j.get("telecommuting") else None)
                    for j in (d.get("jobs", []) if isinstance(d, dict) else [])]
            res["name"] = d.get("name") if isinstance(d, dict) else None
        elif ats == "bamboohr":
            nr = getattr(http, "get_json_no_redirect", http.get_json)
            d = nr(f"https://{slug}.bamboohr.com/careers/list")
            if not isinstance(d, dict) or not isinstance(d.get("result"), list):
                res["status"] = "dead"
                res["error"] = "not a BambooHR board"
                return res
            jobs = [J(j.get("jobOpeningName"),
                      ", ".join(x for x in ((j.get("location") or {}).get("city"), (j.get("location") or {}).get("state")) if x),
                      bool(j.get("isRemote")) if j.get("isRemote") is not None else None)
                    for j in d["result"] if isinstance(j, dict)]
        elif ats == "rippling":
            d = http.get_json(f"https://api.rippling.com/platform/api/ats/v1/board/{slug}/jobs")
            if not isinstance(d, list):
                res["status"] = "dead"
                res["error"] = "unexpected body"
                return res
            jobs = [J(j.get("name"), (j.get("workLocation") or {}).get("label") or "")
                    for j in d if isinstance(j, dict)]
        elif ats == "gem":
            d = http.get_json(f"https://api.gem.com/job_board/v0/{slug}/job_posts/")
            rows = d if isinstance(d, list) else []
            jobs = [J(j.get("title"), (j.get("location") or {}).get("name") or "",
                      True if (j.get("location_type") or "").lower() == "remote" else None)
                    for j in rows if isinstance(j, dict)]
        elif ats == "recruitee":
            d = http.get_json(f"https://{slug}.recruitee.com/api/offers/")
            rows = (d.get("offers") or []) if isinstance(d, dict) else []
            jobs = [J(j.get("title"), j.get("location") or "",
                      bool(j.get("remote")) if j.get("remote") is not None else None)
                    for j in rows if isinstance(j, dict)]
        elif ats == "breezy":
            d = http.get_json(f"https://{slug}.breezy.hr/json")
            rows = d if isinstance(d, list) else []
            jobs = [J(j.get("name"), ", ".join(x.get("name") or "" for x in (j.get("locations") or []) if isinstance(x, dict)))
                    for j in rows if isinstance(j, dict)]
        elif ats == "pinpoint":
            d = http.get_json(f"https://{slug}.pinpointhq.com/postings.json")
            rows = (d.get("data") or []) if isinstance(d, dict) else []
            jobs = [J(j.get("title"), (j.get("location") or {}).get("name") or "",
                      True if (j.get("workplace_type") or "").lower() == "remote" else None)
                    for j in rows if isinstance(j, dict)]
        elif ats == "polymer":
            d = http.get_json(f"https://api.polymer.co/v1/hire/organizations/{slug}/jobs?page=1")
            meta = d.get("meta") if isinstance(d, dict) else None
            if not isinstance(meta, dict) or not isinstance(d.get("items"), list):
                res["status"] = "dead"
                res["error"] = "unexpected body"
                return res
            items, page = list(d["items"]), 1
            while meta.get("is_last") is False and page < 10:
                page += 1
                d = http.get_json(f"https://api.polymer.co/v1/hire/organizations/{slug}/jobs?page={page}")
                more = d.get("items") if isinstance(d, dict) else None
                if not more:
                    break
                items += more
                meta = d.get("meta") if isinstance(d.get("meta"), dict) else {}
            jobs = [J(j.get("title"), j.get("display_location") or "",
                      True if "remote" in (j.get("remoteness_pretty") or "").lower() and "no remote" not in (j.get("remoteness_pretty") or "").lower() else None)
                    for j in items if isinstance(j, dict)]
            if isinstance(meta.get("count"), int):
                res["count_total"] = meta["count"]
        elif ats == "workday":
            tenant, host, site = slug.split("/")
            d = http.post_json(f"https://{tenant}.{host}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs",
                               {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""})
            jobs = [J(j.get("title"), j.get("locationsText")) for j in (d.get("jobPostings") or [])]
            res["count_total"] = d.get("total") or len(jobs)
        elif ats == "eightfold":
            parts = slug.split("|")
            host, domain = parts[0], parts[1]

            def one(term):
                q = urllib.parse.urlencode({"domain": domain, "query": term, "start": 0, "num": 10})
                d = http.get_json(f"https://{host}/api/pcsx/search?{q}")
                data = (d.get("data") if isinstance(d, dict) else None) or {}
                return ([J(j.get("name") or j.get("posting_name"), ", ".join(j.get("locations") or []))
                         for j in data.get("positions") or [] if isinstance(j, dict)], data.get("count"))
            jobs, res["count_total"] = _search_titles(one, F)
        elif ats == "oracle":
            host, site = slug.split("|")

            def one(term):
                finder = f"findReqs;siteNumber={site},keyword={urllib.parse.quote(term)},limit=20,offset=0"
                d = http.get_json(f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true&finder={finder}")
                items = d.get("items") if isinstance(d, dict) else []
                first = (items[0] if isinstance(items, list) and items else None) or {}
                return ([J(r.get("Title"), r.get("PrimaryLocation") or "")
                         for r in first.get("requisitionList") or [] if isinstance(r, dict)], first.get("TotalJobsCount"))
            jobs, res["count_total"] = _search_titles(one, F)
        elif ats == "phenom":
            parts = slug.split("|")
            host = parts[0]
            locale = parts[1].lower() if len(parts) == 3 else "en_us"
            country = parts[2].lower() if len(parts) == 3 else "us"

            def one(term):
                d = http.post_json(f"https://{host}/widgets", {
                    "lang": locale, "deviceType": "desktop", "country": country, "pageName": "search-results",
                    "ddoKey": "refineSearch", "from": 0, "jobs": True, "counts": True, "size": 20,
                    "siteType": "external", "keywords": term, "global": True, "selected_fields": {}, "locationData": {}})
                rs = (d.get("refineSearch") if isinstance(d, dict) else None) or {}
                return ([J(j.get("title"), j.get("location") or j.get("cityStateCountry") or "")
                         for j in (rs.get("data") or {}).get("jobs") or [] if isinstance(j, dict)], rs.get("totalHits"))
            jobs, res["count_total"] = _search_titles(one, F)
        else:
            res["error"] = f"unknown ats '{ats}'"
            return res
    except HttpStatus as e:
        res["status"] = "dead" if e.code in (301, 302, 303, 307, 308, 400, 404, 410, 422) else "error"
        res["error"] = f"HTTP {e.code}"
        return res
    except ValueError as e:
        res["status"] = "dead"
        res["error"] = str(e)[:70]
        return res
    except Exception as e:
        res["error"] = f"{type(e).__name__} {str(e)[:70]}"
        return res
    jobs = [dict(j, title=j["title"].strip()) for j in jobs if j["title"].strip()]
    titles = [j["title"] for j in jobs]
    res.update(titles=titles, jobs=jobs, count=res.pop("count_total", None) or len(titles))
    res["status"] = "live" if res["count"] else "empty"
    return res


MAX_SEARCH_TITLES = 8


def _search_titles(one, F):
    """For a site that is read by keyword search: ask for each of your titles until one brings back a
    posting you would keep. With nothing for any of them, one search with no keyword tells an empty site
    from one that has other jobs. `one(term)` gives (jobs, the site's own count). Returns (jobs, count)."""
    terms = list((F or {}).get("include_titles") or [])[:MAX_SEARCH_TITLES]
    jobs, total = [], 0
    for term in terms + [""]:
        if term == "" and jobs:
            break
        got, count = one(term)
        jobs += [j for j in got if j not in jobs]
        total = max(total, count if isinstance(count, int) else 0)
        if term and matching_jobs(got, F)[0]:
            break
    return jobs, total


def board_name(ats, slug, http):
    """Greenhouse gives the company's display name on a separate endpoint; one call, hits only."""
    if ats != "greenhouse":
        return None
    try:
        return (http.get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}") or {}).get("name")
    except Exception:
        return None


def board_url(ats, slug):
    """The public page a person opens to see this board."""
    if ats == "workday":
        tenant, host, site = slug.split("/")
        return f"https://{tenant}.{host}.myworkdayjobs.com/{site}"
    if ats == "lever" and slug.startswith("eu/"):
        return f"https://jobs.eu.lever.co/{slug[3:]}"
    if ats == "eightfold":
        host, dom = slug.split("|")[:2]
        return f"https://{host}/careers?domain={dom}"
    if ats == "oracle":
        host, site = slug.split("|")[:2]
        return f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/requisitions"
    if ats == "phenom":
        return f"https://{slug.split('|')[0]}/"
    return {
        "greenhouse": "https://boards.greenhouse.io/{}",
        "lever": "https://jobs.lever.co/{}",
        "ashby": "https://jobs.ashbyhq.com/{}",
        "smartrecruiters": "https://jobs.smartrecruiters.com/{}",
        "workable": "https://apply.workable.com/{}",
        "bamboohr": "https://{}.bamboohr.com/careers",
        "rippling": "https://ats.rippling.com/{}",
        "gem": "https://jobs.gem.com/{}",
        "recruitee": "https://{}.recruitee.com",
        "breezy": "https://{}.breezy.hr",
        "pinpoint": "https://{}.pinpointhq.com",
        "polymer": "https://jobs.polymer.co/{}",
    }[ats].format(slug)


_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)


def page_name(ats, slug, http):
    """The company name from the board page's <title>, for the ATSes whose API gives no name
    (Lever: '<title>Acme Inc</title>'; Ashby: '<title>Acme Jobs</title>'). None if unreadable."""
    if ats not in ("lever", "ashby"):
        return None
    try:
        m = _TITLE.search(http.get_text(board_url(ats, slug)) or "")
    except Exception:
        return None
    if not m:
        return None
    import html as _html
    t = " ".join(_html.unescape(m.group(1)).split())
    t = re.sub(r"^(jobs|careers)\s+at\s+|\s+(jobs|careers)$", "", t, flags=re.I).strip(" -|")
    return t if t and t.lower() not in ("jobs", "careers", "lever", "ashby") else None


def matching_titles(job_titles, F):
    """The titles crawl.py would keep: your terms and patterns, minus the generic titles you blocked."""
    out = []
    for t in job_titles:
        hit = title_rule.match_with_regex(F["include_titles"], F.get("include_title_regex"), t)
        if hit is not None and not title_rule.is_blocked_generic(hit, t, F):
            out.append(t)
    return out


def matching_jobs(jobs, F):
    """(titles of postings that match your titles AND pass the location rule, count of title
    matches the location rule turned away)."""
    hit = [j for j in jobs if matching_titles([j["title"]], F)]
    ok = [j["title"] for j in hit if locations.location_ok(j, F)]
    return ok, len(hit) - len(ok)


def excluded_company(name, F):
    n = (name or "").lower()
    return any(x and str(x).lower() in n for x in (F.get("exclude_companies") or []))


# boards.yaml: read, and append only (never rewrite a row the user wrote)
def read_boards(path):
    text = path.read_text() if path.exists() else "boards:\n"
    data = config_files.parse_yaml(text, path) or {}
    rows = data.get("boards") if isinstance(data, dict) else data
    return text, [r for r in (rows or []) if isinstance(r, dict)]


def board_key(ats, slug):
    return f"{ats}:{urllib.parse.unquote(str(slug)).lower()}"


def existing_keys(rows):
    return {board_key(r.get("ats"), r.get("slug")) for r in rows if r.get("ats") and r.get("slug")}


def _row_line(r):
    line = ("  - {company: %s, ats: %s, slug: %s, source: %s, added: %s}"
            % (json.dumps(r["company"]), r["ats"], json.dumps(r["slug"]),
               json.dumps(r["source"]), json.dumps(r["added"])))
    if r.get("note"):
        line += "  # " + " ".join(str(r["note"]).split())
    return line


def append_rows(path, new_rows):
    """Append rows under `boards:`. Safe: the file is re-parsed after the edit and written only if
    every old row is unchanged and exactly len(new_rows) rows were added. Returns (ok, message)."""
    import yaml
    if not new_rows:
        return True, "nothing to add"
    text, old = read_boards(path)
    lines = text.splitlines()
    keys = [i for i, ln in enumerate(lines) if re.match(r"^[A-Za-z_][\w-]*\s*:", ln)]
    if not keys or not lines[keys[-1]].startswith("boards"):
        return False, ("boards.yaml: `boards:` is not the last top-level key, so rows can't be appended "
                       "safely. Move `boards:` to the end of the file and run again.")
    i = keys[-1]
    if re.match(r"^boards\s*:\s*\[\s*\]\s*(#.*)?$", lines[i]):
        lines[i] = "boards:"
    elif not re.match(r"^boards\s*:\s*(#.*)?$", lines[i]):
        return False, "boards.yaml: `boards:` must be a block list (one `- {...}` line per company)."
    patched = "\n".join(lines).rstrip("\n") + "\n" + "\n".join(_row_line(r) for r in new_rows) + "\n"
    data = yaml.safe_load(patched) or {}
    rows = [r for r in (data.get("boards") or []) if isinstance(r, dict)]
    if rows[:len(old)] != old or len(rows) != len(old) + len(new_rows):
        return False, "post-edit check failed; boards.yaml NOT written"
    path.write_text(patched)
    return True, f"added {len(new_rows)} row(s) to {path.name}"


# Config + cache
def load_filters(path=FILTERS):
    F = config_files.listify(config_files.read_yaml(path))
    F["include_titles"] = [str(t).strip().lower() for t in F["include_titles"]
                           if t is not None and str(t).strip()]
    patterns = []
    for x in F.get("include_title_regex") or []:
        try:
            if x is not None and str(x).strip():
                re.compile(str(x))
                patterns.append(str(x))
        except re.error:
            pass  # crawl.py names the broken pattern; the rest still count here
    F["include_title_regex"] = patterns
    return F


def titles_key(F):
    """Changes whenever your titles or location settings change, so 'no match' verdicts are redone."""
    text = "\n".join(sorted(F["include_titles"]))
    for k in ("include_title_regex", "generic_titles", "generic_title_blockers"):
        if F.get(k):
            text += f"\n{k}:" + "\n".join(sorted(str(x) for x in F[k]))
    try:
        loc = locations.settings_key(F)
    except ValueError:
        loc = ""
    if loc != locations.settings_key({}):
        text += "\nloc:" + loc
    return hashlib.sha1(text.encode()).hexdigest()[:12]


def _jload(p, default):
    try:
        return json.loads(Path(p).read_text())
    except Exception:
        return default


def _jsave(p, obj):
    try:
        Path(p).parent.mkdir(parents=True, exist_ok=True)
        Path(p).write_text(json.dumps(obj, indent=1))
    except Exception as e:
        log(f"[discover] could not write cache {p}: {e}")


class Ctx:
    def __init__(self, boards=BOARDS, filters=FILTERS, cache=CACHE_DIR, http=None, sleep=time.sleep,
                 now=None, F=None, clock=time.monotonic):
        self.boards, self.filters, self.cache = Path(boards), Path(filters), Path(cache)
        self.http = http or Http(clock=clock)
        self.sleep = sleep
        self.clock = clock
        self.deadline = None          # clock() value at which the whole run stops (None: no limit)
        self.advised = False          # FALLBACK_ADVICE already printed this run
        self.now = now or datetime.now(timezone.utc)
        self.F = F
        self.today = config_files.local_now().date().isoformat()  # the user's own local date

    @property
    def deadline(self):
        return self._deadline

    @deadline.setter
    def deadline(self, value):
        """The run's deadline also bounds every HTTP read (http_util.read_url)."""
        self._deadline = value
        if hasattr(self.http, "deadline"):
            self.http.deadline = value

    def out_of_time(self):
        left = self.left()
        return left is not None and left <= 0

    def left(self, until=None):
        """Seconds left before `until` (default: the run's deadline), or None when unbounded."""
        d = self.deadline if until is None else until
        return None if d is None else d - self.clock()

    def cap(self, timeout, until=None):
        """A network timeout that never runs past the deadline."""
        left = self.left(until)
        return timeout if left is None else max(1.0, min(timeout, left))

    def advise(self):
        if not self.advised:
            self.advised = True
            log("[sweep] " + FALLBACK_ADVICE)

    def filters_loaded(self):
        if self.F is None:
            self.F = load_filters(self.filters)
        return self.F


def _retry(ctx, fn, tries=3, waits=(5, 20), until=None, strikes=None):
    """Call fn, retrying a 429/5xx or a network error with back-off. Raises OutOfTime when `until`
    (or the run's deadline) has passed, and IndexDown when `strikes` (a one-item list shared by
    every call for one index domain) reaches INDEX_MAX_5XX failures in a row."""
    last = None
    for k in range(tries):
        left = ctx.left(until)
        if left is not None and left <= 0:
            raise OutOfTime()
        try:
            r = fn()
            if strikes is not None:
                strikes[0] = 0
            return r
        except OutOfTime:
            raise
        except HttpStatus as e:
            last = e
            if e.code not in (429, 500, 502, 503, 504):
                raise
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last = e
        if strikes is not None:
            strikes[0] += 1
            if len(strikes) > 1:
                strikes[1] += 1  # every failure this run, for the summary
            if strikes[0] >= INDEX_MAX_5XX:
                raise IndexDown(f"{last} ({strikes[0]} failures in a row)")
        if k < tries - 1:
            wait = waits[min(k, len(waits) - 1)]
            if isinstance(last, HttpStatus) and last.code == 503:
                wait = max(wait, SLOW_DOWN_SECONDS)  # Common Crawl: 503 means slow down
            left = ctx.left(until)
            if left is not None and left <= wait:
                raise OutOfTime()  # no time to wait and try again inside the budget
            ctx.sleep(wait if left is None else max(0.0, min(wait, left)))
    raise last


# --sweep: Common Crawl harvest -> probe -> add matches
def _best_case(found):
    """One board, several spellings of case: keep the most common one (ties: the lowercase one)."""
    best = {}
    for s, n in found.items():
        k = urllib.parse.unquote(s).lower()
        if k not in best or (n, s == s.lower()) > (found[best[k]], best[k] == best[k].lower()):
            best[k] = s
    return best


def _slugs_from(state, atses):
    """{ats: [slug, ...]}: every board name harvested so far for that ATS, including the names a
    previous crawl's harvest found (kept while a new crawl is being read)."""
    out = {}
    for ats in atses:
        found = {}
        for d in CDX_DOMAINS[ats]:
            for s, n in ((state.get("domains") or {}).get(d, {}).get("found") or {}).items():
                found[s] = found.get(s, 0) + n
        best = _best_case(found)
        for s in (state.get("carried") or {}).get(ats, []):
            best.setdefault(urllib.parse.unquote(s).lower(), s)
        out[ats] = sorted(best.values(), key=str.lower)
    return out


def _domain_done(st):
    return bool(st) and "pages" in st and st.get("next", 0) >= st["pages"]


def harvest(ctx, atses, refresh=False, crawl_id=None, until=None):
    """Board names from the Common Crawl index, cached in cache/cc-index.json PAGE BY PAGE, so a run
    that stops (its time budget, an index failure) continues from the same page next time. Returns
    (slugs_by_ats, notes, progress). Stops reading the index at `until`."""
    path = ctx.cache / "cc-index.json"
    cached = _jload(path, {})
    if "domains" not in cached:  # first run, or a cache from before page-level resume
        cached = {"domains": {}, "carried": cached.get("slugs") or {}}
    state = cached
    notes = []
    progress = {"pages_read": 0, "pages_total": 0, "complete": False, "stopped_for_time": False,
                "domains_down": [], "index_errors": 0}

    def save():
        _jsave(path, state)
    try:
        cstrikes = [0, 0]
        ids = [crawl_id] if crawl_id else [c["id"] for c in _retry(
            ctx, lambda: ctx.http.get_json(COLLINFO, timeout=ctx.cap(60, until)), tries=2, waits=(3,),
            until=until, strikes=cstrikes)[:3]]
    except OutOfTime:
        progress["stopped_for_time"] = True
        progress["index_errors"] += cstrikes[1]
        notes.append("the time budget ran out before the index answered; used the boards already harvested")
        return _slugs_from(state, atses), notes, progress
    except Exception as e:
        ctx.advise()
        progress["domains_down"].append("index.commoncrawl.org")
        notes.append(f"Common Crawl index list unreachable ({e}); used the boards already harvested")
        return _slugs_from(state, atses), notes, progress
    if not ids:
        ctx.advise()
        progress["domains_down"].append("index.commoncrawl.org")
        notes.append("the Common Crawl index list came back empty; used the boards already harvested")
        return _slugs_from(state, atses), notes, progress
    newest = ids[0]
    if state.get("crawl_id") != newest or refresh:
        # a new crawl (or --refresh-index): read it from the start, keep the names found so far
        state = {"crawl_id": newest, "fetched": ctx.now.isoformat(), "domains": {},
                 "carried": _slugs_from(state, SWEEP_ATSES)}
        save()
    for ats in atses:
        for domain in CDX_DOMAINS[ats]:
            st = state["domains"].setdefault(domain, {})
            if _domain_done(st) or progress["stopped_for_time"]:
                continue
            strikes = [0, 0]  # failures in a row, failures in all
            order = ([st["cid"]] if st.get("cid") in ids else []) + [c for c in ids if c != st.get("cid")]
            for cid in order:
                try:
                    _harvest_domain(ctx, cid, domain, ats, st, until, strikes, save)
                    if cid != newest:
                        notes.append(f"{domain}: newest crawl failed, used {cid}")
                    break
                except OutOfTime:
                    progress["stopped_for_time"] = True
                    break
                except IndexDown as e:
                    log(f"[sweep] index {domain}: {e}; skipping it this run")
                    break
                except Exception as e:
                    log(f"[sweep] index {cid} {domain}: {e}")
            progress["index_errors"] += strikes[1]
            if not _domain_done(st) and not progress["stopped_for_time"]:
                progress["domains_down"].append(domain)
                notes.append(f"{domain}: the Common Crawl index did not answer (it is often overloaded); "
                             f"skipped this run, tried again next run")
                ctx.advise()
    for st in state["domains"].values():
        progress["pages_read"] += st.get("next", 0)
        progress["pages_total"] += st.get("pages", 0)
    wanted = [d for a in atses for d in CDX_DOMAINS[a]]
    progress["complete"] = all(_domain_done(state["domains"].get(d)) for d in wanted)
    if progress["stopped_for_time"]:
        notes.append(f"the index harvest stopped at its share of the time budget ({progress['pages_read']} "
                     f"index pages read so far); the next run continues from there")
    elif progress["complete"]:
        notes.append(f"index harvest of {newest} is complete")
    save()
    out = _slugs_from(state, atses)
    for a in atses:
        log(f"[sweep] index: {len(out[a])} {a} boards so far")
    return out, notes, progress


def _index_errors_note(progress):
    """" (the index returned N errors along the way)" when it did, else ""."""
    k = progress.get("index_errors", 0)
    return f" (the index returned {k} error{'s' if k != 1 else ''} along the way)" if k else ""


def _harvest_domain(ctx, cid, domain, want_ats, st, until, strikes, save):
    """Read one domain's index pages from st['next'] on, updating st and saving after every page."""
    base = f"https://index.commoncrawl.org/{cid}-index?url={domain}/*&output=json"
    if st.get("cid") != cid or "pages" not in st:
        info = json.loads(_retry(ctx, lambda: ctx.http.get_text(base + "&showNumPages=true",
                                                                timeout=ctx.cap(120, until)),
                                 tries=2, waits=(3, 10), until=until, strikes=strikes))
        st.clear()
        st.update(cid=cid, pages=min(int(info.get("pages") or 0), INDEX_MAX_PAGES), next=0, found={})
        save()
    while st["next"] < st["pages"]:
        page = st["next"]
        log(f"[sweep] index {cid} {domain} page {page + 1}/{st['pages']}")
        text = _retry(ctx, lambda: ctx.http.get_text(f"{base}&fl=url&page={page}", timeout=ctx.cap(180, until)),
                      tries=2, waits=(3, 10), until=until, strikes=strikes)
        for line in text.splitlines():
            try:
                u = json.loads(line).get("url", "")
            except ValueError:
                continue
            ats, slug, _ = parse_board_url(u)
            if ats == want_ats and slug:
                st["found"][slug] = st["found"].get(slug, 0) + 1
        st["next"] = page + 1
        save()
        ctx.sleep(1.0)


def run_pool(ctx, jobs, workers, label, probe_fn=None):
    """Probe (ats, slug) pairs with bounded concurrency and per-ATS caps (FAMILY_WORKERS), then
    retry transient failures once in a slower second pass (RETRY_WORKERS). Once the run's deadline
    passes, boards not yet checked come back as status 'skipped' (unchecked)."""
    probe_fn = probe_fn or (lambda a, s: probe(a, s, ctx.http, sleep=ctx.sleep, left=ctx.left, F=ctx.F))
    sems = {a: threading.Semaphore(cap) for a, cap in FAMILY_WORKERS.items()}

    def skipped(ats, slug):
        return {"ats": ats, "slug": slug, "status": "skipped", "count": 0, "titles": [], "jobs": [],
                "name": None, "error": "time budget spent"}

    def task(ats, slug):
        if ctx.out_of_time():
            return skipped(ats, slug)
        sem = sems.get(ats)
        if sem is not None:
            sem.acquire()
        try:
            if ctx.out_of_time():
                return skipped(ats, slug)
            r = probe_fn(ats, slug)
        finally:
            if sem is not None:
                sem.release()
        if r["status"] == "error" and ctx.out_of_time():
            return skipped(ats, slug)
        if not ctx.out_of_time():
            ctx.sleep(PAUSE_SECONDS)
        return r

    retry = []
    done = 0
    total = len(jobs)
    with ThreadPoolExecutor(max_workers=max(1, min(workers, 8))) as ex:
        futs = [ex.submit(task, a, s) for a, s in jobs]
        for f in as_completed(futs):
            r = f.result()
            if r["status"] == "error":
                retry.append((r["ats"], r["slug"]))
                continue
            done += 1
            if done % 10 == 0 or done == total:
                log(f"[{label}] checked {done}/{total}")
            yield r

    if retry:
        log(f"[{label}] retrying {len(retry)} transient failure(s) at reduced concurrency")
        with ThreadPoolExecutor(max_workers=max(1, min(RETRY_WORKERS, workers))) as ex:
            futs = [ex.submit(task, a, s) for a, s in retry]
            for f in as_completed(futs):
                done += 1
                if done % 10 == 0 or done == total:
                    log(f"[{label}] checked {done}/{total}")
                yield f.result()


def sweep(ctx, args):
    F = ctx.filters_loaded()
    t0 = ctx.clock()
    minutes = getattr(args, "max_minutes", None)
    if minutes and minutes > 0:
        ctx.deadline = t0 + minutes * 60
        harvest_until = t0 + minutes * 60 * HARVEST_SHARE
    else:
        harvest_until = None
    atses = [a for a in (args.ats.split(",") if args.ats else SWEEP_ATSES) if a in SWEEP_ATSES]
    slugs, notes, progress = harvest(ctx, atses, refresh=args.refresh_index, crawl_id=args.crawl_id,
                                     until=harvest_until)
    _, rows = read_boards(ctx.boards)
    have = existing_keys(rows)
    pfile = ctx.cache / "sweep-checked.json"
    checked = _jload(pfile, {})
    tk = titles_key(F)
    if checked.get("titles_key") != tk:  # titles or location changed: "no match" verdicts are stale
        checked = {"titles_key": tk, "boards": {k: v for k, v in checked.get("boards", {}).items()
                                                if v.get("result") in ("dead", "empty")}}
    checked.setdefault("boards", {})

    def due(key):
        v = checked["boards"].get(key)
        if not v:
            return True
        age = ctx.now - datetime.fromisoformat(v["at"])
        if v["result"] in ("dead", "empty"):
            return age > timedelta(days=DEAD_RECHECK_DAYS)
        if v["result"] == "nomatch":
            return age > timedelta(days=RECHECK_DAYS)
        return v["result"] in ("error", UNCHECKED)

    queues = {}
    for ats in atses:
        q = [s for s in slugs.get(ats, []) if board_key(ats, s) not in have and due(board_key(ats, s))]
        random.Random(f"{ats}:{len(slugs.get(ats, []))}").shuffle(q)  # stable order between runs
        queues[ats] = q
    pending = sum(len(q) for q in queues.values())
    order = []
    while len(order) < args.limit and any(queues.values()):
        for ats in atses:
            if queues[ats] and len(order) < args.limit:
                order.append((ats, queues[ats].pop(0)))
    log(f"[sweep] {pending} boards not yet checked; checking up to {len(order)} this run")

    hits = []
    counts = {"match": 0, "nomatch": 0, "location": 0, "dead": 0, "empty": 0, "error": 0, "skipped": 0}
    n = 0
    for r in run_pool(ctx, order, args.workers, "sweep"):
        key = board_key(r["ats"], r["slug"])
        if r["status"] == "skipped":  # the time budget ran out first: stays due for the next run
            counts["skipped"] += 1
            checked["boards"].setdefault(key, {"at": ctx.now.isoformat(), "result": UNCHECKED})
            continue
        n += 1
        if r["status"] == "live":
            m, turned_away = matching_jobs(r["jobs"], F)
            verdict = "match" if m else "nomatch"
            if m:
                hits.append(dict(r, matching=m))
            elif turned_away:
                counts["location"] += 1
        else:
            verdict = r["status"]
        counts[verdict] += 1
        prev = checked["boards"].get(key) or {}
        fails = (int(prev.get("fails") or 0) + 1) if verdict == "error" else 0
        checked["boards"][key] = {"at": ctx.now.isoformat(), "result": verdict, "fails": fails}
        if n % 25 == 0 and not args.dry_run:
            _jsave(pfile, checked)

    new_rows, skipped = [], []
    for h in sorted(hits, key=lambda x: (x["ats"], x["slug"].lower())):
        name = h["name"] or (None if ctx.out_of_time() else board_name(h["ats"], h["slug"], ctx.http)) \
            or _pretty(h["slug"])
        if excluded_company(name, F):
            skipped.append(f"{name}: in your exclude_companies")
            continue
        new_rows.append({"company": " ".join(str(name).split())[:80], "ats": h["ats"], "slug": h["slug"],
                         "source": "discover:sweep", "added": ctx.today,
                         "_matching": h["matching"][:3], "_open": h["count"]})
    write = (True, "dry run: boards.yaml not changed") if args.dry_run else \
        append_rows(ctx.boards, [{k: v for k, v in r.items() if not k.startswith("_")} for r in new_rows])
    if not args.dry_run:
        _jsave(pfile, checked)
    checked_n = len(order) - counts["skipped"]
    remaining = pending - checked_n
    elapsed = round(ctx.clock() - t0)
    if not any(slugs.get(a) for a in atses):
        if progress["domains_down"]:
            summary = ("The Common Crawl index did not answer this run, so no boards were checked. "
                       + FALLBACK_ADVICE + ".")
        else:
            summary = ("The index harvest used this run's time budget before any board names came in"
                       + _index_errors_note(progress) + ". Run --sweep again to continue it (the first "
                       "run is the slowest), or raise --max-minutes. " + WITHOUT_INDEX + ".")
    else:
        summary = (f"Checked {checked_n} boards: {len(new_rows)} had postings matching your titles in a "
                   f"place you can work and {'would be' if args.dry_run else 'were'} added to boards.yaml, "
                   f"{counts['nomatch']} had none ({counts['location']} of those only in places your "
                   f"location settings rule out), {counts['dead'] + counts['empty']} were closed or empty, "
                   f"{counts['error']} failed. {remaining} boards are left to check; run --sweep again "
                   f"to continue.")
        if counts["skipped"]:
            summary += (f" {counts['skipped']} boards were not reached before the time budget ran out "
                        f"(--max-minutes).")
        if progress["domains_down"]:
            summary += " Part of the index did not answer: " + FALLBACK_ADVICE + "."
        elif progress["stopped_for_time"] or counts["skipped"]:
            # the sweep ended early: point past the index, as the not-answering message does
            summary += (" The sweep ended early" + _index_errors_note(progress) + ". "
                        + WITHOUT_INDEX + ".")
    summary += f" ({elapsed}s.)"
    return {
        "mode": "sweep", "index_notes": notes,
        "index_boards": {a: len(slugs.get(a, [])) for a in atses},
        "index_progress": progress, "elapsed_seconds": elapsed,
        "checked": checked_n, "results": counts, "added": [
            {"company": r["company"], "ats": r["ats"], "slug": r["slug"], "open_postings": r["_open"],
             "matching_titles": r["_matching"]} for r in new_rows],
        "skipped": skipped, "remaining_unchecked": remaining, "boards_yaml": write[1], "ok": write[0],
        "nothing_checked": not any(slugs.get(a) for a in atses), "summary": summary,
    }


# --urls and --company: check specific boards and add the live ones
def _add_checked(ctx, args, candidates, mode, F):
    """candidates: [(ats, slug, origin, expected_name_or_None)]. Probes each unique board once."""
    _, rows = read_boards(ctx.boards)
    have = existing_keys(rows)
    uniq, already = {}, []
    for ats, slug, origin, expect in candidates:
        k = board_key(ats, slug)
        if k in have:
            already.append({"origin": origin, "ats": ats, "slug": slug})
        elif k not in uniq:
            uniq[k] = (ats, slug, origin, expect)
    order = [(a, s) for a, s, _, _ in uniq.values()][:args.limit]
    results = {}
    for r in run_pool(ctx, order, args.workers, mode):
        results[board_key(r["ats"], r["slug"])] = r
        if r["ats"] == "lever" and r["slug"].startswith("eu/"):
            results[board_key("lever", r["slug"][3:])] = r
    added, misses = [], []
    for k, (ats, slug, origin, expect) in uniq.items():
        r = results.get(k)
        if not r:
            misses.append({"origin": origin, "ats": ats, "slug": slug, "why": "not checked: over --limit"})
            continue
        slug = r["slug"]  # preserves Lever US->EU fallback ("eu/<slug>")
        if r["status"] != "live":
            why = {"dead": "no board there", "empty": "board exists but has no open postings"}.get(r["status"], r["error"] or "error")
            misses.append({"origin": origin, "ats": ats, "slug": slug, "why": why})
            continue
        name = r["name"] or board_name(ats, slug, ctx.http) or page_name(ats, slug, ctx.http)
        if expect and name and not _same_company(expect, name):
            misses.append({"origin": origin, "ats": ats, "slug": slug,
                           "why": f"that board belongs to '{name}', not '{expect}'; not added"})
            continue
        company = expect or name or _pretty(slug)
        if excluded_company(company, F):
            misses.append({"origin": origin, "ats": ats, "slug": slug, "why": "in your exclude_companies"})
            continue
        added.append({"company": " ".join(str(company).split())[:80], "ats": ats, "slug": slug,
                      "source": f"discover:{mode}", "added": ctx.today, "_open": r["count"],
                      "_matching": matching_jobs(r["jobs"], F)[0][:3] if F["include_titles"] else [],
                      "_name_confirmed": bool(name), "_url": board_url(ats, slug)})
    for r in added:
        if not r["_name_confirmed"]:
            r["note"] = f"name not confirmed by the board: check {r['_url']}"
    write = (True, "dry run: boards.yaml not changed") if args.dry_run else \
        append_rows(ctx.boards, [{k: v for k, v in r.items() if not k.startswith("_")} for r in added])
    return {"mode": mode, "ok": write[0], "boards_yaml": write[1], "already_listed": already,
            "added": [{"company": r["company"], "ats": r["ats"], "slug": r["slug"], "open_postings": r["_open"],
                       "matching_titles": r["_matching"], "board_url": r["_url"],
                       "name_confirmed": r["_name_confirmed"]} for r in added],
            "misses": misses,
            "summary": (f"{len(added)} board(s) {'would be' if args.dry_run else ''} added, "
                        f"{len(already)} already listed, {len(misses)} not added (see misses).").replace("  ", " ")}


def _norm_words(s):
    return [w for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if w not in NAME_SUFFIXES]


def _same_company(a, b):
    wa, wb = _norm_words(a), _norm_words(b)
    if not wa or not wb:
        return True
    n = min(len(wa), len(wb))
    return "".join(wa) == "".join(wb) or wa[:n] == wb[:n]  # equal, or one name starts the other


def slug_candidates(name):
    words = re.findall(r"[a-z0-9]+", name.lower().replace("&", " and "))
    core = list(words)
    while core and core[-1] in NAME_SUFFIXES:
        core.pop()
    if core and core[0] == "the" and len(core) > 1:
        core = core[1:]
    out = []
    for ws in (words, core):
        for c in ("".join(ws), "-".join(ws)):
            if c and c not in out:
                out.append(c)
    return out[:4]


def company_mode(ctx, args):
    F = ctx.filters_loaded()
    cands = []
    for name in args.company:
        for s in slug_candidates(name):
            for ats in GUESS_ATSES:
                slug = s
                if ats == "smartrecruiters":  # its company ids are usually CamelCase
                    slug = "".join(w.capitalize() for w in re.split(r"-", s)) if "-" in s else s.capitalize()
                cands.append((ats, slug, name, name))
    # keep only the first hit per (company, ats): probe all, then filter
    res = _add_checked(ctx, argparse.Namespace(**dict(vars(args), dry_run=True)), cands, "company", F)
    firsts, seen = [], set()
    for r in res["added"]:
        key = (r["company"].lower(), r["ats"])
        if key not in seen:
            seen.add(key)
            firsts.append(r)
    found = {r["company"].lower() for r in firsts}
    failed = [m for m in res["misses"] if m["why"] not in ("no board there", "board exists but has no open postings")
              and "belongs to" not in m["why"]]
    # a company already in boards.yaml (by a guessed slug, or by name from an earlier --urls) is listed, not missing
    _, have_rows = read_boards(ctx.boards)
    have_names = {" ".join(str(r.get("company") or "").split()).lower() for r in have_rows if isinstance(r, dict)}
    listed = [n for n in args.company if n in {a["origin"] for a in res["already_listed"]}
              or " ".join(n.split())[:80].lower() in have_names]
    not_found = [n for n in args.company if " ".join(n.split())[:80].lower() not in found and n not in listed]
    unsure = sorted({m["origin"] for m in failed if m["origin"] in not_found})
    rows = [dict({"company": r["company"], "ats": r["ats"], "slug": r["slug"], "source": "discover:company",
                  "added": ctx.today},
                 **({} if r["name_confirmed"] else
                    {"note": f"name not confirmed by the board: check {r['board_url']}"})) for r in firsts]
    write = (True, "dry run: boards.yaml not changed") if args.dry_run else append_rows(ctx.boards, rows)
    wrong = [m for m in res["misses"] if "belongs to" in m["why"]]
    return {"mode": "company", "ok": write[0], "boards_yaml": write[1], "added": firsts,
            "already_listed": res["already_listed"], "wrong_company_boards": wrong,
            "not_found": not_found, "check_failed": failed,
            "summary": (f"{len(firsts)} board(s) found for {len(args.company) - len(not_found) - len(listed)} of "
                        f"{len(args.company)} companies. "
                        + (f"{len(listed)} already listed in boards.yaml: {', '.join(listed)}. " if listed else "")
                        + "Not found on any guessable ATS: "
                        f"{', '.join(not_found) or 'none'}"
                        + (f" (some checks for {', '.join(unsure)} failed on the network, so run again "
                           f"before concluding)" if unsure else "")
                        + ("." if not not_found else ". A company may use Workday, another ATS, or a "
                           "board name that can't be guessed: search for its careers page and pass that "
                           "URL to --urls."))}


def off_ats_advice(tracker=None):
    """What to do with a posting this crawler can't read: depends on whether a tracker exists."""
    if (TRACKER if tracker is None else tracker).exists():
        return ("nothing was added to boards.yaml, because this crawler does not read that system. "
                "The posting is still worth applying to: record it as a lead row in "
                "pipeline/tracker.html and apply there; the agent fills that form too.")
    return ("nothing was added to boards.yaml, because this crawler does not read that system. "
            "The posting is still worth applying to: open it and apply there.")


def urls_mode(ctx, args):
    F = ctx.filters_loaded()
    try:
        text = sys.stdin.read() if args.urls == "-" else Path(args.urls).read_text()
    except (OSError, UnicodeDecodeError) as e:
        why = getattr(e, "strerror", None) or "it is not a text file"
        raise config_files.ConfigError(f"Can't read the URL list {args.urls}: {why}. Give a text file of "
                                       f"job URLs, or - to read them from standard input.") from e
    cands, unresolved = [], []
    for u in extract_urls(text):
        ats, slug, why = parse_board_url(u)
        if ats:
            cands.append((ats, slug, u, None))
        else:
            unresolved.append({"url": u, "why": why})
    for line in text.splitlines():
        # one bare word on its own line was meant as a URL; other text around the links is ignored
        if len(line.split()) == 1 and not line.lstrip().startswith("#") and not extract_urls(line):
            unresolved.append({"url": line.strip()[:200], "why": "no job URL on this line"})
    res = _add_checked(ctx, args, cands, "urls", F)
    res["unresolved"] = unresolved
    res["summary"] += f" {len(unresolved)} line(s) were not a job URL on a supported ATS."
    if unresolved:
        res["what_to_do_with_unresolved"] = off_ats_advice()
        res["summary"] += " For those, " + res["what_to_do_with_unresolved"]
    return res


# --queries
QUERY_SITES = ("boards.greenhouse.io", "job-boards.greenhouse.io", "jobs.lever.co", "jobs.eu.lever.co",
               "jobs.ashbyhq.com", "jobs.smartrecruiters.com", "apply.workable.com", "bamboohr.com/careers",
               "ats.rippling.com", "jobs.gem.com", "recruitee.com", "breezy.hr", "pinpointhq.com",
               "jobs.polymer.co", "myworkdayjobs.com")


def search_places(F):
    """Where to point a plain web search: your home_metros when onsite work is limited to them,
    else 'remote' when remote work is fine. Empty when neither says where."""
    try:
        remote_ok, onsite, metros = locations.settings(F)
    except ValueError:
        remote_ok, onsite, metros = True, "anywhere", ()
    places = list(metros) if metros else []
    if remote_ok:
        places.append("remote")
    return places


def queries_mode(ctx, args):
    F = ctx.filters_loaded()
    qs, plain = [], []
    places = search_places(F)
    for t in F["include_titles"]:
        qs += [f'site:{s} "{t}"' for s in QUERY_SITES]
        qs.append(f'"{t}" jobs careers greenhouse OR lever OR ashbyhq OR workable OR myworkdayjobs')
        qs += [f'"{t}" jobs {c} careers' for c in (args.company or [])]
        for p in places:
            plain += [f'{t} jobs {p}', f'{t} careers {p}']
        if not places or places == ["remote"]:
            plain.append(f"{t} jobs near me")
    note = ("Run these with your web search tool. The site: lines find boards this crawler reads: "
            "collect every result URL and pipe them in: python3 pipeline/job-crawler/discover.py "
            "--urls - . Some search tools ignore `site:`; if results come back off-site, run the "
            "plain '<title> jobs <company> careers' form instead (pass company names with --company "
            "to --queries to get those lines). The plain lines at the end find jobs anywhere, "
            "including employers whose systems this crawler can't read (many hospitals, schools, "
            "governments and retailers). Feed those URLs to --urls too; for any it can't add, "
            + off_ats_advice())
    return {"mode": "queries", "note": note, "queries": qs + plain, "plain_queries": plain}


# Output + CLI
def print_human(res):
    if res["mode"] == "queries":
        print("# " + res["note"])
        print("\n".join(res["queries"]))
        return
    print(res["summary"])
    for r in res.get("added", []):
        extra = f", e.g. {r['matching_titles'][0]}" if r.get("matching_titles") else ""
        print(f"  + {r['company']} ({r['ats']}: {r['slug']}): {r['open_postings']} open{extra}")
        if r.get("name_confirmed") is False:
            print(f"    WARNING: name not confirmed. This board did not say which company it belongs to, "
                  f"so it may be a different employer. Open {r['board_url']} and check; if it is not "
                  f"{r['company']}, delete its line from boards.yaml.")
    shown = res.get("wrong_company_boards", []) + res.get("check_failed", []) if res["mode"] == "company" \
        else res.get("misses", [])
    for m in shown:
        print(f"  - {m['ats']}: {m['slug']}: {m['why']}")
    for u in res.get("unresolved", []):
        print(f"  ? {u['url']}: {u['why']}")
    for s in res.get("skipped", []):
        print(f"  - {s}")
    for n in res.get("index_notes", []):
        print(f"  note: {n}")
    print(res.get("boards_yaml", ""))


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Find company job boards and add the checked ones to boards.yaml.",
        epilog="A --sweep run stops after --max-minutes (3 by default) and continues where it stopped "
               "on the next run. The first run is the slowest: it reads the Common Crawl index before "
               "checking boards, which can take a few runs when the index is slow. Later runs take 1 to "
               "3 minutes. If the index is down, use --company or --queries plus --urls instead.")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--sweep", action="store_true", help="harvest boards from Common Crawl and add those hiring for your titles")
    g.add_argument("--urls", metavar="FILE|-", help="job/careers URLs to resolve, check and add")
    g.add_argument("--queries", action="store_true", help="print web-search queries for your titles")
    g.add_argument("--selftest", action="store_true", help="offline selftest (no network)")
    ap.add_argument("--company", nargs="+", metavar="NAME", help="guess, check and add these companies' boards")
    ap.add_argument("--limit", type=int, default=None,
                    help=f"most boards to check against their APIs this run (sweep default "
                         f"{DEFAULT_SWEEP_LIMIT}); it does not bound the index harvest, --max-minutes does")
    ap.add_argument("--max-minutes", type=float, default=DEFAULT_MAX_MINUTES,
                    help=f"--sweep's whole time budget in minutes, index harvest included (default "
                         f"{DEFAULT_MAX_MINUTES:g}; 0 = no limit). The run stops there and the next run "
                         f"continues where it stopped. The first run is the slowest")
    ap.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    ap.add_argument("--ats", default=None, help="sweep only these ATSes, comma-separated")
    ap.add_argument("--dry-run", action="store_true", help="report what would be added; change nothing")
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    ap.add_argument("--refresh-index", action="store_true", help="re-harvest the Common Crawl index")
    ap.add_argument("--crawl-id", default=None, help="use this Common Crawl id instead of the newest")
    args = ap.parse_args(argv)
    # --company is a mode on its own, or adds company-specific lines to --queries
    mode = ("selftest" if args.selftest else "sweep" if args.sweep else "urls" if args.urls
            else "queries" if args.queries else "company" if args.company else None)
    if mode is None:
        ap.error("choose one of --sweep, --urls, --company, --queries, --selftest")
    if mode in ("sweep", "urls") and args.company:
        ap.error("--company is its own mode (or a modifier of --queries)")
    if mode == "selftest":
        try:
            return _selftest()
        except config_files.ConfigError as e:
            print(f"discover: {e}", file=sys.stderr)
            return 2
    if not 0 <= args.max_minutes < float("inf"):
        print("discover: --max-minutes must be 0 (no limit) or a positive number of minutes, like "
              "--max-minutes 3.", file=sys.stderr)
        return 2
    if args.limit is None:
        args.limit = DEFAULT_SWEEP_LIMIT if mode == "sweep" else max(200, 60 * len(args.company or ()))
    ctx = Ctx()
    try:
        F = ctx.filters_loaded()
    except config_files.ConfigError as e:
        print(f"discover: {e}", file=sys.stderr)
        return 2
    try:
        locations.settings(F)
    except ValueError as e:
        print(f"discover: {e}", file=sys.stderr)
        return 2
    if not F["include_titles"] and mode in ("sweep", "queries"):
        print("No job titles set: add your role titles under include_titles in "
              "pipeline/job-crawler/filters.yaml first (discovery matches boards against them).", file=sys.stderr)
        return 2
    try:
        res = {"sweep": sweep, "urls": urls_mode, "company": company_mode, "queries": queries_mode}[mode](ctx, args)
    except config_files.ConfigError as e:
        print(f"discover: {e}", file=sys.stderr)
        return 2
    except RuntimeError as e:
        print(f"discover: {e}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print_human(res)
    if res.get("nothing_checked"):
        return 3  # no board could be checked this run (the index did not answer): never exit 0, like crawl.py
    return 0 if res.get("ok", True) else 1


# Offline selftest: synthetic fixtures, a fake HTTP layer, a temp boards.yaml. No network.
class FakeHttp:
    """url-substring -> response (dict/list/str) or an int HTTP status. Any URL not listed is a 404.
    Real network is never touched."""
    def __init__(self, routes, clock=None, step=0.0):
        self.routes = routes
        self.calls = []
        self.clock, self.step = clock, step   # a FakeClock advanced by `step` seconds per call

    def _find(self, url):
        self.calls.append(url)
        if self.clock:
            self.clock.t += self.step
        for key, val in self.routes.items():
            if key in url:
                if isinstance(val, int):
                    raise HttpStatus(val, url)
                return val
        raise HttpStatus(404, url)

    def get_json(self, url, timeout=None):
        v = self._find(url)
        return json.loads(v) if isinstance(v, str) else v

    def get_json_no_redirect(self, url, timeout=None):
        return self.get_json(url, timeout=timeout)

    def get_text(self, url, timeout=None):
        v = self._find(url)
        return v if isinstance(v, str) else json.dumps(v)

    def post_json(self, url, body, timeout=None):
        return self.get_json(url)


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


FIXTURE_BOARDS = """# header comment the user wrote
boards:
  # Add your own companies below.
  - {company: "Acme", ats: greenhouse, slug: "acme"}
"""


def _fixture_routes():
    cdx_page = "\n".join(json.dumps({"url": u}) for u in [
        "https://boards.greenhouse.io/globex/jobs/123", "https://boards.greenhouse.io/acme/jobs/9",
        "https://boards.greenhouse.io/embed/job_app?for=initech", "https://boards.greenhouse.io/deadco",
        "https://jobs.lever.co/northwind/abc-def", "https://jobs.lever.co/Northwind/zzz"])
    return {
        "collinfo.json": [{"id": "CC-MAIN-2099-01"}, {"id": "CC-MAIN-2098-52"}],
        "showNumPages=true": {"pages": 1, "pageSize": 5, "blocks": 1},
        "&fl=url&page=0": cdx_page,
        "boards-api.greenhouse.io/v1/boards/globex/jobs": {"jobs": [{"title": "Senior Data Analyst"}, {"title": "Chef"}]},
        "boards-api.greenhouse.io/v1/boards/globex": {"name": "Globex Corporation"},
        "boards-api.greenhouse.io/v1/boards/initech/jobs": {"jobs": [{"title": "Welder"}]},
        "boards-api.greenhouse.io/v1/boards/deadco/jobs": 404,
        "api.lever.co/v0/postings/northwind": [{"text": "Data Analyst II"}],
        "apply.workable.com/api/v1/widget/accounts/mirror": {"name": "Mirror", "jobs": [{"title": "Nurse"}]},
        "fathom.wd5.myworkdayjobs.com/wday/cxs/fathom/External/jobs": {"total": 3, "jobPostings": [{"title": "Data Analyst"}]},
        "api.ashbyhq.com/posting-api/job-board/mirror": {"jobs": []},
    }


def _selftest():
    import contextlib, io, tempfile
    # never touch the network, even by mistake
    def _no_net(*a, **k):
        raise AssertionError("selftest tried to use the network")
    real_urlopen, urllib.request.urlopen = urllib.request.urlopen, _no_net
    try:
        # 1) URL parsing, one ATS after another
        P = lambda u: parse_board_url(u)[:2]
        assert P("https://boards.greenhouse.io/acme/jobs/123") == ("greenhouse", "acme")
        assert P("https://job-boards.greenhouse.io/acme/jobs/1?gh_jid=1") == ("greenhouse", "acme")
        assert P("boards.greenhouse.io/embed/job_app?for=initech&token=5") == ("greenhouse", "initech")
        assert P("https://boards-api.greenhouse.io/v1/boards/globex/jobs") == ("greenhouse", "globex")
        assert P("https://jobs.lever.co/northwind/0b15-uuid/apply") == ("lever", "northwind")
        assert P("https://jobs.ashbyhq.com/Anthos%20Capital/uuid") == ("ashby", "Anthos%20Capital")
        assert P("https://jobs.smartrecruiters.com/AcmeCorp/7443") == ("smartrecruiters", "AcmeCorp")
        assert P("https://apply.workable.com/mirror/j/ABC123/") == ("workable", "mirror")
        assert P("https://apply.workable.com/api/v1/widget/accounts/mirror") == ("workable", "mirror")
        assert P("https://fathom.wd5.myworkdayjobs.com/en-US/External/job/Denver/Analyst_R1") == ("workday", "fathom/wd5/External")
        assert P("https://fathom.wd5.myworkdayjobs.com/External") == ("workday", "fathom/wd5/External")
        assert P("https://wd1.myworkdaysite.com/recruiting/fathom/Careers/job/x") == ("workday", "fathom/wd1/Careers")
        assert parse_board_url("https://www.example.com/careers?gh_jid=55")[0] is None
        assert parse_board_url("https://evilgreenhouse.io/acme/jobs/1")[0] is None
        assert P("https://jobs.eu.lever.co/acme/uuid") == ("lever", "eu/acme")
        assert P("https://acme.bamboohr.com/careers/12") == ("bamboohr", "acme")
        assert P("https://ats.rippling.com/acme/jobs/uuid") == ("rippling", "acme")
        assert P("https://jobs.gem.com/acme/123") == ("gem", "acme")
        assert P("https://acme.recruitee.com/o/nurse") == ("recruitee", "acme")
        assert P("https://acme.breezy.hr/p/abc123def456-nurse") == ("breezy", "acme")
        assert P("https://acme.pinpointhq.com/en/postings/uuid") == ("pinpoint", "acme")
        assert P("https://jobs.polymer.co/acme/123") == ("polymer", "acme")
        assert P("https://jobs.harbor.example/careers/job/9001001?domain=harbor.example") == ("eightfold", "jobs.harbor.example|harbor.example")
        assert P("https://hh.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_100/job/55") == ("oracle", "hh.fa.oraclecloud.com|CX_100")
        assert P("https://careers.harbor.example/us/en/job/P-1") == ("phenom", "careers.harbor.example")
        assert parse_board_url("https://example.com/jobs")[0] is None
        assert extract_urls("see jobs.lever.co/northwind and https://apply.workable.com/mirror/ ok") == [
            "https://apply.workable.com/mirror/", "jobs.lever.co/northwind"]
        assert slug_candidates("The Globex Corporation") == ["theglobexcorporation", "the-globex-corporation", "globex"]
        assert _same_company("Globex", "Globex Corporation") and not _same_company("Globex", "Initech")

        tmp = Path(tempfile.mkdtemp())
        F = {"include_titles": ["data analyst"], "exclude_companies": []}

        def ctx_for(routes):
            b = tmp / "boards.yaml"
            b.write_text(FIXTURE_BOARDS)
            return Ctx(boards=b, cache=tmp / "cache", http=FakeHttp(routes), sleep=lambda s: None,
                       now=datetime(2099, 1, 2, tzinfo=timezone.utc), F=dict(F))

        def ns(**kw):
            base = dict(limit=50, workers=2, ats=None, dry_run=False, refresh_index=False, crawl_id=None, company=None)
            base.update(kw)
            return argparse.Namespace(**base)

        # 2) sweep: harvest -> probe -> add only title matches; never touch the user's row
        ctx = ctx_for(_fixture_routes())
        res = sweep(ctx, ns(ats="greenhouse,lever"))
        added = {(r["ats"], r["slug"]) for r in res["added"]}
        assert added == {("greenhouse", "globex"), ("lever", "northwind")}, res
        assert res["results"]["nomatch"] == 1 and res["results"]["dead"] == 1, res["results"]
        text = ctx.boards.read_text()
        assert text.startswith(FIXTURE_BOARDS), "the user's file must be kept byte for byte"
        assert 'company: "Globex Corporation", ats: greenhouse, slug: "globex", source: "discover:sweep"' in text
        _, rows = read_boards(ctx.boards)
        assert rows[0] == {"company": "Acme", "ats": "greenhouse", "slug": "acme"} and len(rows) == 3
        # 3) resumable: a second sweep re-checks nothing and adds nothing
        calls_before = len(ctx.http.calls)
        res2 = sweep(ctx, ns(ats="greenhouse,lever"))
        assert res2["checked"] == 0 and not res2["added"], res2
        assert not any("boards-api" in c or "api.lever" in c for c in ctx.http.calls[calls_before:])
        assert len(read_boards(ctx.boards)[1]) == 3
        # 3b) an index that keeps failing is reported, and not cached as "no boards"
        routes = _fixture_routes()
        routes["showNumPages=true"] = 504
        ctx = ctx_for(routes)
        res = sweep(ctx, ns(ats="ashby"))
        assert res["checked"] == 0 and "did not answer" in res["summary"] and res["nothing_checked"], res
        assert not _jload(ctx.cache / "cc-index.json", {})["domains"]["jobs.ashbyhq.com"].get("pages")
        # 3c) fail fast: a domain is given up after INDEX_MAX_5XX failures in a row, across crawl
        #     ids, and the fallback advice is printed the moment the index fails, not at the end
        index_calls = [c for c in ctx.http.calls if "jobs.ashbyhq.com" in c and "showNumPages" in c]
        assert len(index_calls) == INDEX_MAX_5XX, index_calls
        assert ctx.advised and "--company" in res["summary"] and "--urls" in res["summary"]
        assert res["index_progress"]["domains_down"] == ["jobs.ashbyhq.com"]
        # 3d) the time budget: a slow index stops the harvest at its share of --max-minutes, the
        #     run ends inside the budget, and the next run continues from the same index page
        routes = _fixture_routes()
        routes["showNumPages=true"] = {"pages": 6, "pageSize": 5, "blocks": 6}
        for k in range(6):
            routes[f"&fl=url&page={k}"] = json.dumps({"url": f"https://jobs.lever.co/board{k}/x"})
        clock = FakeClock()
        b = tmp / "boards.yaml"
        b.write_text(FIXTURE_BOARDS)
        ctx = Ctx(boards=b, cache=tmp / "cache-slow", http=FakeHttp(routes, clock, 40.0), sleep=lambda s: None,
                  now=datetime(2099, 1, 2, tzinfo=timezone.utc), F=dict(F), clock=clock)
        res = sweep(ctx, ns(ats="lever", max_minutes=3))
        prog = res["index_progress"]
        assert prog["stopped_for_time"] and 0 < prog["pages_read"] < 6, prog
        assert clock.t <= 3 * 60 + 40, clock.t   # at most one call past the budget
        read_first = prog["pages_read"]
        ctx2 = Ctx(boards=b, cache=tmp / "cache-slow", http=FakeHttp(routes), sleep=lambda s: None,
                   now=datetime(2099, 1, 2, tzinfo=timezone.utc), F=dict(F))
        res = sweep(ctx2, ns(ats="lever", max_minutes=0))
        assert res["index_progress"]["complete"], res["index_progress"]
        again = [c for c in ctx2.http.calls if "&fl=url&page=" in c]
        total = 6 * len(CDX_DOMAINS["lever"])                # six pages for each Lever host
        assert len(again) == total - read_first, again    # resumed, no page read twice
        assert res["index_boards"]["lever"] == 6
        # 3d2) an index error, then the budget runs out (fewer than INDEX_MAX_5XX failures): the
        #      summary still points at --company / --queries / --urls, not only "run it again"
        routes = _fixture_routes()
        routes["showNumPages=true"] = 503
        clock = FakeClock()
        b.write_text(FIXTURE_BOARDS)
        ctx = Ctx(boards=b, cache=tmp / "cache-err", http=FakeHttp(routes, clock, 10.0), sleep=lambda s: None,
                  now=datetime(2099, 1, 2, tzinfo=timezone.utc), F=dict(F), clock=clock)
        res = sweep(ctx, ns(ats="lever", max_minutes=1))
        prog = res["index_progress"]
        assert prog["stopped_for_time"] and not prog["domains_down"] and prog["index_errors"] >= 1, prog
        assert "--queries" in res["summary"] and "--urls" in res["summary"], res["summary"]
        assert "returned 1 error along the way" in res["summary"], res["summary"]
        # 3e) the location rule: a board whose only matching postings are somewhere you can't work
        #     is not added (and is counted as such); the same rule crawl.py applies
        routes = _fixture_routes()
        routes["boards-api.greenhouse.io/v1/boards/globex/jobs"] = {"jobs": [
            {"title": "Data Analyst", "location": {"name": "Dublin, Ireland"}}]}
        ctx = ctx_for(routes)
        ctx.F.update(require_us=True, us_markers=["united states"], location_block=["ireland", "dublin"])
        res = sweep(ctx, ns(ats="greenhouse,lever"))
        assert {(r["ats"], r["slug"]) for r in res["added"]} == {("lever", "northwind")}, res
        assert res["results"]["location"] == 1, res["results"]
        ctx = ctx_for(_fixture_routes())
        ctx.F.update(remote_ok=True, onsite_ok="home_metros", home_metros=["denver"])
        routes = ctx.http.routes
        routes["boards-api.greenhouse.io/v1/boards/globex/jobs"] = {"jobs": [
            {"title": "Data Analyst", "location": {"name": "Denver, CO"}}]}
        routes["api.lever.co/v0/postings/northwind"] = [{"text": "Data Analyst", "categories": {"location": "Austin, TX"}}]
        res = sweep(ctx, ns(ats="greenhouse,lever"))
        assert {(r["ats"], r["slug"]) for r in res["added"]} == {("greenhouse", "globex")}, res
        # 4) dry run changes nothing
        ctx = ctx_for(_fixture_routes())
        sweep(ctx, ns(ats="greenhouse", dry_run=True))
        assert ctx.boards.read_text() == FIXTURE_BOARDS
        # 5) --urls: resolve, verify, dedupe, add; report the rest honestly
        ctx = ctx_for(_fixture_routes())
        src = tmp / "urls.txt"
        src.write_text("https://boards.greenhouse.io/acme/jobs/1\nhttps://jobs.lever.co/northwind/x\n"
                       "https://jobs.lever.co/northwind/y\nhttps://fathom.wd5.myworkdayjobs.com/en-US/External/job/1\n"
                       "https://jobs.ashbyhq.com/mirror\nhttps://www.example.com/careers?gh_jid=5\n")
        res = urls_mode(ctx, ns(urls=str(src)))
        assert {(r["ats"], r["slug"]) for r in res["added"]} == {("lever", "northwind"), ("workday", "fathom/wd5/External")}, res
        assert len(res["already_listed"]) == 1 and len(res["unresolved"]) == 1
        assert any(m["slug"] == "mirror" and "no open postings" in m["why"] for m in res["misses"])
        assert 'slug: "fathom/wd5/External", source: "discover:urls"' in ctx.boards.read_text()
        # 6) --company: guesses, first hit per ATS, honest misses, wrong-company guard
        routes = _fixture_routes()
        routes["apply.workable.com/api/v1/widget/accounts/globex"] = {"name": "Northwind Traders", "jobs": [{"title": "Data Analyst"}]}
        ctx = ctx_for(routes)
        res = company_mode(ctx, ns(company=["Globex", "Nonexistent Widgets"]))
        assert [(r["ats"], r["slug"]) for r in res["added"]] == [("greenhouse", "globex")], res
        assert res["not_found"] == ["Nonexistent Widgets"]
        assert any("belongs to" in m["why"] for m in res["wrong_company_boards"])
        # 6b) a second run: a company already in boards.yaml is listed, not "not found" (Acme by name, Globex by slug)
        again = company_mode(ctx, ns(company=["Globex", "Acme", "Nonexistent Widgets"]))
        assert again["not_found"] == ["Nonexistent Widgets"], again
        assert "2 already listed in boards.yaml: Globex, Acme" in again["summary"], again["summary"]
        # 7) a file whose boards: is not last is refused, untouched
        bad = tmp / "bad.yaml"
        bad.write_text("boards:\n  - {company: A, ats: lever, slug: a}\nother: 1\n")
        ok, _ = append_rows(bad, [{"company": "B", "ats": "lever", "slug": "b", "source": "x", "added": "d"}])
        assert not ok and bad.read_text().endswith("other: 1\n")
        empty = tmp / "empty.yaml"
        empty.write_text("# only comments\nboards: []\n")
        ok, _ = append_rows(empty, [{"company": "B", "ats": "lever", "slug": "b", "source": "x", "added": "d"}])
        assert ok and len(read_boards(empty)[1]) == 1
        # 8) queries carry the plain-search fallback note
        q = queries_mode(ctx_for({}), ns(company=["Globex"]))
        assert any(x.startswith("site:jobs.lever.co") for x in q["queries"]) and "ignore" in q["note"]
        assert '"data analyst" jobs Globex careers' in q["queries"]
        # 9) plain, location-aware searches for jobs anywhere, beside the site: ones
        qctx = ctx_for({})
        qctx.F.update(include_titles=["registered nurse"], remote_ok=False, onsite_ok="home_metros",
                      home_metros=["columbus"])
        q = queries_mode(qctx, ns())
        assert "registered nurse jobs columbus" in q["queries"], q["queries"]
        assert "registered nurse careers columbus" in q["plain_queries"]
        assert "hospitals" in q["note"] and any(x.startswith("site:") for x in q["queries"])
        # 10) a URL off every supported ATS says what to do, tracker or not
        assert "open it and apply there" in off_ats_advice(tmp / "no-tracker.html")
        (tmp / "tracker.html").write_text("<script></script>")
        assert "lead row in pipeline/tracker.html" in off_ats_advice(tmp / "tracker.html")
        res = urls_mode(ctx_for(_fixture_routes()), ns(urls=str(src)))
        assert "apply there" in res["summary"] and res["what_to_do_with_unresolved"]
        # 11) --company on Lever/Ashby: the board page's title confirms or rejects the name; an
        #     unreadable one is added with a warning and a comment in boards.yaml
        routes = _fixture_routes()
        routes["api.lever.co/v0/postings/horizon"] = [{"text": "Data Analyst"}]
        routes["jobs.lever.co/horizon"] = "<html><title>Horizon Research Lab</title></html>"
        routes["api.lever.co/v0/postings/umbrella"] = [{"text": "Data Analyst"}]
        routes["jobs.lever.co/umbrella"] = "<html><title>Hooli Systems</title></html>"
        routes["api.ashbyhq.com/posting-api/job-board/initech"] = {"jobs": [{"title": "Data Analyst"}]}
        routes["boards-api.greenhouse.io/v1/boards/initech/jobs"] = 404
        ctx = ctx_for(routes)
        res = company_mode(ctx, ns(company=["Horizon", "Umbrella", "Initech"]))
        got = {r["slug"]: r for r in res["added"]}
        assert got["horizon"]["name_confirmed"] is True, res
        assert "umbrella" not in got and any("Hooli" in m["why"] for m in res["wrong_company_boards"]), res
        assert got["initech"]["name_confirmed"] is False
        text = ctx.boards.read_text()
        assert "# name not confirmed by the board: check https://jobs.ashbyhq.com/initech" in text, text
        assert len(read_boards(ctx.boards)[1]) == 1 + len(res["added"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            print_human(res)
        assert "WARNING: name not confirmed" in out.getvalue() and "jobs.ashbyhq.com/initech" in out.getvalue()
    finally:
        urllib.request.urlopen = real_urlopen
    print("discover.py selftest: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
