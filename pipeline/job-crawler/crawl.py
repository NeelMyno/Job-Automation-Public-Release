#!/usr/bin/env python3
"""
Job crawler.

Pulls REAL postings from three kinds of free source, for any role in any industry:
  1. companies' public ATS boards (Greenhouse, Lever US/EU, Ashby, Workday, SmartRecruiters,
     Workable, BambooHR, Rippling, Gem, Recruitee, Breezy, Pinpoint, Polymer, plus Eightfold, Oracle
     Recruiting Cloud and Phenom via discover.py --urls), listed in boards.yaml. You don't hand-list
     these: discover.py finds them (`discover.py --sweep` harvests thousands of boards and keeps
     the ones hiring for your titles);
  2. free job APIs (Himalayas, Jobicy, Remotive, Remote OK, USAJOBS with a free key, and optional
     HN Jobs), set up in sources.yaml, each fetched politely within its own terms (see sources.py);
  3. the monthly Hacker News "Ask HN: Who is hiring?" thread(s).
It filters all of them the same way, to your own target roles
(configured in filters.yaml), DROPS hard blockers you define (e.g. a license you don't hold or a
citizenship requirement, if any apply to you), FLAGS soft "won't sponsor" postings (kept, not dropped, by default;
edit filters.yaml if this doesn't apply to your situation), and returns the fresh matches. $0,
no API keys, no login, no scraping of any login-walled platform (no account-ban risk). The whole
point is to catch a posting the day it goes up, before it's buried under a week of new listings.

HONESTY: this script only SELECTS real postings and copies their real fields. It never invents,
edits, embellishes, or generates anything about a job.

Reads:   boards.yaml (company -> ats + slug), sources.yaml (job APIs), filters.yaml (what to keep/drop).
Sources: the public ATS JSON, the job APIs in sources.py, and HN "Who's Hiring" via the free
         Algolia API (see hn.py).
Prints:  JSON of fresh matches to stdout, plus a `sources` report: every source, whether it ran,
         how many jobs it returned, and why any was skipped.
--write also: rewrites ../job-feed.md (the review feed) and appends new, deduped `lead`
              rows to ../tracker.html's APPLICATIONS array (safely, with validation).

Usage:
  python3 crawl.py                  # fresh matches (last lookback_hours), JSON to stdout
  python3 crawl.py --write          # also update job-feed.md + tracker.html
  python3 crawl.py --hours 168      # widen the window to a week
  python3 crawl.py --company acme   # one company (also filters HN postings by that company)
  python3 crawl.py --all            # ignore the time window (still title/US/hard-wall filtered)
  python3 crawl.py --no-hn          # skip the HN "Who's Hiring" source
  python3 crawl.py --no-api         # skip the job APIs in sources.yaml
  python3 crawl.py --hide-no-sponsor# drop the "won't sponsor" postings too (default: keep + flag)
"""
import json, sys, argparse, inspect, re, html, threading, time, urllib.parse, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta
from pathlib import Path

from http_util import read_url, UA, OutOfTime, reset_cookies  # sibling module: gzip, retry, shared UA
import comp  # sibling module: honest pay extraction
import ats_more  # sibling module: BambooHR, Rippling, Gem, Recruitee, Breezy, Pinpoint, Polymer
import enterprise  # sibling module: Eightfold, Oracle Recruiting Cloud, Phenom (--urls only)
import hn  # sibling module: the HN "Who's Hiring" collector (same dir, on sys.path)
import sources as api_sources  # sibling module: the free job APIs configured in sources.yaml
import locations  # sibling module: the location rule crawl.py and discover.py share
import titles  # sibling module: the title rule crawl.py and discover.py share
import config_files  # sibling module: reads the settings files, with plain errors
from locations import _block_re, location_ok  # noqa: F401  (kept importable from crawl.py)

Postings = ats_more.Postings

HERE = Path(__file__).resolve().parent
FEED = HERE.parent / "job-feed.md"        # pipeline/job-feed.md
TRACKER = HERE.parent / "tracker.html"    # pipeline/tracker.html
CACHE_DIR = HERE / "cache"                # gitignored: source fetch times + discovery state
NO_TITLES = ("No job titles set: run /setup, or add your role titles under include_titles in "
             "pipeline/job-crawler/filters.yaml, then run the crawler again.")
NO_BOARDS_HINT = ("boards.yaml has no company boards yet (it ships empty), so no company boards were "
                  "searched. Run `python3 pipeline/job-crawler/discover.py --sweep` "
                  "to find company boards hiring for your titles (it stops after a few minutes and "
                  "continues on the next run), or add named companies with `discover.py --company "
                  "\"Name\"`, or job URLs with `discover.py --urls -`.")
RESTORE_BOARDS = "git checkout -- pipeline/job-crawler/boards.yaml"
MISSING_BOARDS_HINT = (f"boards.yaml is missing, so no company boards were searched. Get "
                       f"the starter file back with `{RESTORE_BOARDS}` (or, in a Download-ZIP copy, download that file again from the repo's GitHub page), then run `python3 "
                       f"pipeline/job-crawler/discover.py --sweep` to find company boards hiring for "
                       f"your titles.")
NOTHING_SEARCHED = ("Nothing was searched: there are no company boards in boards.yaml and the job feeds and "
                    "Hacker News were switched off (--no-api, --no-hn). Drop those flags, or add boards with "
                    "`python3 pipeline/job-crawler/discover.py --sweep`.")
NOT_DATA = "returned a web page or something else that isn't job data, it may be down or blocking requests"


def load_yaml(name):
    return config_files.read_yaml(HERE / name)


def plain_failure(reason):
    """A failure reason with the parser's raw JSONDecodeError text swapped for a plain sentence. A
    reason can list several failed searches split by semicolons, so each is handled on its own."""
    return re.sub(r"JSONDecodeError[^;]*", NOT_DATA, reason)


def fetch(url, timeout=25, deadline=None, retry_429=True, retry_5xx=True):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    return json.loads(read_url(req, timeout, deadline=deadline, retry_429=retry_429, retry_5xx=retry_5xx))


def fetch_post(url, body, timeout=25, deadline=None):
    """POST a JSON body, parse a JSON response. Workday's public jobs API is POST-only."""
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={
        "User-Agent": UA, "Accept": "application/json", "Content-Type": "application/json"})
    return json.loads(read_url(req, timeout, deadline=deadline, retry_429=True, retry_5xx=True))


def strip_html(s):
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", s)
    return html.unescape(re.sub(r"\s+", " ", s)).strip()


def parse_ts(v):
    """ISO-8601 string, or ms-epoch int/str (Lever). Returns tz-aware UTC datetime or None."""
    return ats_more.parse_ts(v)


def _posting(company, ats, board, ext_id, title, location, url, posted_at, remote, description,
             posted_approx=False, pay=None):
    return ats_more.make_posting(company, ats, board, ext_id, title, location, url, posted_at,
                                 remote, description, posted_approx=posted_approx, pay=pay)


GLOBAL_ID_ATS = {"greenhouse", "ashby", "lever", "smartrecruiters", "rippling", "hn",
                 "himalayas", "jobicy", "hn_jobs"}
AGGREGATOR_SOURCES = set(api_sources.LABELS) | {"hn"}
_UUID_RE = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_LOCALE_RE = re.compile(r"^[a-z]{2}(-[A-Za-z]{2,4})?$")


def role_key(p):
    """Stable identity across sources: '<ats>:<ext_id>' for global-id ATSes, else
    '<ats>:<board>:<ext_id>'. Falls back to URL when ext_id is absent."""
    ats = p.get("ats") or p.get("source") or "ats"
    ident = p.get("ext_id") or p.get("url") or ""
    if ats in GLOBAL_ID_ATS and p.get("ext_id"):
        return f"{ats}:{ident}"
    return f"{ats}:{p.get('board') or ''}:{ident}"


def employer_identity(url):
    """(ats, board, ext_id) for a public job URL on an ATS this crawler reads directly, else None."""
    try:
        u = urllib.parse.urlsplit((url or "").strip())
    except ValueError:
        return None
    host = (u.hostname or "").lower()
    segs = [x for x in u.path.split("/") if x]
    q = urllib.parse.parse_qs(u.query)
    if host == "greenhouse.io" or host.endswith(".greenhouse.io"):
        if len(segs) >= 3 and segs[-2] == "jobs" and segs[-1].isdigit():
            return ("greenhouse", segs[-3] if segs[-3] != "embed" else "", segs[-1])
        tok = (q.get("token") or [""])[0]
        if tok.isdigit():
            return ("greenhouse", (q.get("for") or [""])[0], tok)
    gh = (q.get("gh_jid") or [""])[0]
    if gh.isdigit():
        return ("greenhouse", "", gh)
    if host == "jobs.ashbyhq.com" and len(segs) >= 2 and re.fullmatch(_UUID_RE, segs[1]):
        return ("ashby", segs[0], segs[1])
    if host in ("jobs.lever.co", "jobs.eu.lever.co") and len(segs) >= 2 and re.fullmatch(_UUID_RE, segs[1]):
        board = f"eu/{segs[0]}" if host == "jobs.eu.lever.co" else segs[0]
        return ("lever", board, segs[1])
    if host == "apply.workable.com" and len(segs) >= 3 and segs[1] == "j":
        return ("workable", segs[0], segs[2])
    if host in ("jobs.smartrecruiters.com", "careers.smartrecruiters.com") and len(segs) >= 2:
        m = re.match(r"(\d+)", segs[1])
        if m:
            return ("smartrecruiters", segs[0], m.group(1))
    got = ats_more.identity(url) or enterprise.identity(url)
    if got:
        return got
    m = re.fullmatch(r"([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com", host)
    if m and not u.query:
        if segs and _LOCALE_RE.match(segs[0]) and len(segs) > 1 and segs[1] != "job":
            segs = segs[1:]
        if len(segs) >= 3 and segs[1] == "job":
            return ("workday", f"{m.group(1)}/{m.group(2)}/{segs[0]}", "/" + "/".join(segs[1:]))
    return None


def _company_key(name):
    return "".join(ch for ch in (name or "").lower() if ch.isalnum())


# per-provider fetch + normalize -> Postings of normalized posting dicts
def from_greenhouse(company, slug, F=None, deadline=None):
    """Two-step fetch: list with ?pay_transparency=true, then detail JSON only for title hits."""
    d = fetch(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?pay_transparency=true", deadline=deadline)
    out = Postings()
    jobs = [j for j in d.get("jobs", [])] if isinstance(d, dict) else []
    hits = [j.get("id") for j in jobs if j.get("id") is not None and ats_more.wanted(j.get("title"), F)]
    bodies = ats_more.fetch_details(
        hits, lambda jid: fetch(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{jid}", deadline=deadline),
        out, "greenhouse")
    for j in jobs:
        loc = j.get("location") or {}
        detail = bodies.get(j.get("id")) or {}
        body = strip_html(html.unescape(detail.get("content") or "")) if isinstance(detail, dict) else ""
        # first_published is the TRUE publish time. updated_at bumps on ANY edit.
        out.append(_posting(company, "greenhouse", slug, j.get("id"), j.get("title"),
                            (loc.get("name") if isinstance(loc, dict) else str(loc)) or "",
                            j.get("absolute_url", ""),
                            parse_ts(j.get("first_published") or j.get("updated_at")),
                            None, body, pay=comp.greenhouse_pay(j.get("pay_input_ranges"))))
    return out


def from_ashby(company, slug, F=None, deadline=None):
    d = fetch(f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true", deadline=deadline)
    out = Postings()
    for j in d.get("jobs", []):
        if j.get("isListed") is False:
            continue
        out.append(_posting(company, "ashby", slug, j.get("id"), j.get("title"),
                            j.get("location", "") or "",
                            j.get("jobUrl") or j.get("applyUrl", ""),
                            parse_ts(j.get("publishedAt")), j.get("isRemote"),
                            strip_html(j.get("descriptionHtml") or j.get("descriptionPlain", "")),
                            pay=comp.ashby_pay(j.get("compensation"))))
    return out


def lever_api(slug):
    """Lever runs US and EU hosts. EU boards are stored as 'eu/<slug>' (jobs.eu.lever.co/<slug>)."""
    if slug.startswith("eu/"):
        return f"https://api.eu.lever.co/v0/postings/{slug[3:]}?mode=json"
    return f"https://api.lever.co/v0/postings/{slug}?mode=json"


def from_lever(company, slug, F=None, deadline=None):
    d = fetch(lever_api(slug), deadline=deadline)
    out = Postings()
    for j in (d if isinstance(d, list) else []):
        cat = j.get("categories") or {}
        loc = cat.get("location", "") or ""
        out.append(_posting(company, "lever", slug, j.get("id"), j.get("text"), loc,
                            j.get("hostedUrl") or j.get("applyUrl", ""),
                            parse_ts(j.get("createdAt")), ("remote" in loc.lower()),
                            strip_html(j.get("descriptionPlain") or j.get("description", "")),
                            pay=comp.lever_pay(j.get("salaryRange"))))
    return out


# Workday host pacing (laptop-friendly shorter waits, one stderr line per pause)
WORKDAY_PAGE = 20
WORKDAY_MAX_PER_TERM = 2000
WORKDAY_ATTEMPTS = 3
WORKDAY_PACE = dict(in_flight=2, gap=0.5, min_gap=0.25, max_gap=15.0, cool=10.0, max_cool=60.0,
                    close_after=3, max_pauses=5, steady_gap=3.0)


class WorkdayBlocked(Exception):
    """A Workday host kept answering 429, or was closed for this run after repeated 429s."""


class HostPace:
    """Per-host Workday pacer: bounds concurrency, backs off and logs one line to stderr on each
    429 pause, and closes the host only when it refuses more requests than it answers."""

    def __init__(self, host, in_flight=2, gap=0.5, min_gap=0.25, max_gap=15.0, cool=10.0, max_cool=60.0,
                 close_after=3, max_pauses=5, steady_gap=3.0, clock=time.monotonic, on_pause=None):
        self.host, self.in_flight, self.gap = host, in_flight, gap
        self.min_gap, self.max_gap, self.cool0, self.cool, self.max_cool = min_gap, max_gap, cool, cool, max_cool
        self.steady_gap, self.floor = steady_gap, min_gap
        self.close_after, self.max_pauses, self.clock = close_after, max_pauses, clock
        self.on_pause = on_pause
        self.running, self.next_start, self.paused_until = 0, 0.0, 0.0
        self.blocks_in_a_row, self.closed = 0, False
        self.stats = dict(requests=0, answered=0, blocked=0)
        self._cv = threading.Condition()
        self._waiting = []
        self._seq = 0

    def _wait(self, timeout, deadline=None):
        if deadline is not None:
            left = deadline - self.clock()
            if left <= 0:
                raise OutOfTime("stopped at the crawl's time budget")
            timeout = min(timeout, left)
        self._cv.wait(timeout)

    def start(self, priority=0, deadline=None):
        with self._cv:
            self._seq += 1
            me = (priority, self._seq)
            self._waiting.append(me)
            try:
                while True:
                    if self.closed:
                        raise WorkdayBlocked(f"{self.host} closed for this run after repeated 429 responses")
                    now = self.clock()
                    ready_at = max(self.next_start, self.paused_until)
                    if min(self._waiting) == me and self.running < self.in_flight and now >= ready_at:
                        break
                    self._wait(max(0.05, ready_at - now) if now < ready_at else 1.0, deadline=deadline)
            finally:
                self._waiting.remove(me)
                self._cv.notify_all()
            self.running += 1
            self.stats["requests"] += 1
            self.next_start = self.clock() + self.gap

    def done(self, outcome):
        pause_msg = None
        with self._cv:
            self.running -= 1
            if outcome == "answered":
                self.stats["answered"] += 1
                self.blocks_in_a_row = 0
                self.cool = self.cool0
                self.gap = max(self.floor, self.gap * 0.9)
            elif outcome == "blocked" and self.clock() >= self.paused_until:
                first = self.stats["blocked"] == 0
                wait = self.cool
                self.stats["blocked"] += 1
                self.blocks_in_a_row += 1
                self.paused_until = self.clock() + wait
                self.cool = min(self.max_cool, self.cool * 2)
                self.floor = min(self.max_gap, max(self.min_gap, self.steady_gap if first else self.floor * 1.5))
                self.gap = min(self.max_gap, max(self.floor, self.gap * 2))
                answered, blocked = self.stats["answered"], self.stats["blocked"]
                if (answered == 0 and self.blocks_in_a_row >= self.close_after) or \
                        (blocked >= self.max_pauses and answered < blocked):
                    self.closed = True
                pause_msg = f"workday {self.host} rate-limited; pausing {wait:.0f}s"
            self._cv.notify_all()
        if pause_msg and self.on_pause:
            self.on_pause(pause_msg)


_workday_paces = {}
_workday_paces_lock = threading.Lock()


def _stderr_pause(msg):
    print(msg, file=sys.stderr, flush=True)


def workday_pace(host):
    with _workday_paces_lock:
        p = _workday_paces.get(host)
        if p is None:
            p = _workday_paces[host] = HostPace(host, on_pause=_stderr_pause, **WORKDAY_PACE)
        return p


def reset_workday_paces():
    """Fresh paces and an empty Workday cookie jar (a new crawl, or a test)."""
    with _workday_paces_lock:
        _workday_paces.clear()
    reset_cookies()


def workday_pace_report():
    """{host: stats} for every Workday host touched this run."""
    with _workday_paces_lock:
        return {h: dict(p.stats, closed=p.closed, gap=round(p.gap, 2), floor=round(p.floor, 2))
                for h, p in sorted(_workday_paces.items())}


def workday_call(host, fn, priority=0, deadline=None):
    """Run one Workday request `fn()` under its host's pace."""
    pace = workday_pace(host)
    for _ in range(WORKDAY_ATTEMPTS):
        pace.start(priority=priority, deadline=deadline)
        try:
            d = fn()
        except urllib.error.HTTPError as e:
            pace.done("blocked" if e.code == 429 else "answered")
            if e.code == 429:
                continue
            raise
        except BaseException:
            pace.done("failed")
            raise
        pace.done("answered")
        return d
    raise WorkdayBlocked(f"{host} answered 429 {WORKDAY_ATTEMPTS} times")


def _workday_posted(text):
    """Workday's list API gives only RELATIVE text ('Posted Today', 'Posted 3 Days Ago', 'Posted 30+
    Days Ago'). Convert to an APPROXIMATE tz-aware UTC datetime, or None if unparseable."""
    if not text:
        return None
    t = text.lower()
    now = datetime.now(timezone.utc)
    if "today" in t or "just posted" in t or "hour" in t:
        return now
    if "yesterday" in t:
        return now - timedelta(days=1)
    m = re.search(r"(\d+)\s*\+?\s*day", t)
    if m:
        return now - timedelta(days=int(m.group(1)))
    m = re.search(r"(\d+)\s*\+?\s*month", t)
    if m:
        return now - timedelta(days=30 * int(m.group(1)))
    return None


def from_workday(company, slug, terms, F=None, relevance_stop=True, deadline=None):
    """Workday. slug is 'tenant/host/site'. Paginates up to WORKDAY_MAX_PER_TERM per term with
    relevance stop, paces per host, and fetches detail pages for title hits (exact startDate and JD body)."""
    parts = [p for p in slug.split("/") if p]
    if len(parts) != 3:
        raise ValueError(f"workday slug must be 'tenant/host/site', got '{slug}'")
    tenant, host, site = parts
    base = f"https://{tenant}.{host}.myworkdayjobs.com"
    api = f"{base}/wday/cxs/{tenant}/{site}/jobs"
    out, seen = Postings(), set()
    answered, stopped_by = False, None

    def page(term, offset):
        d = workday_call(host, lambda: fetch_post(
            api, {"appliedFacets": {}, "limit": WORKDAY_PAGE, "offset": offset, "searchText": term},
            deadline=deadline), deadline=deadline)
        if not isinstance(d, dict):
            raise ValueError(f"workday '{term}' offset {offset}: not a JSON object")
        return d

    def hits(d):
        return sum(1 for j in d.get("jobPostings", []) if ats_more.wanted(j.get("title"), F))

    def keep(pages):
        for d in pages:
            for j in d.get("jobPostings", []):
                path = (j.get("externalPath") or "").strip()
                if not path or path in seen:
                    continue
                seen.add(path)
                out.append(_posting(company, "workday", slug, path, j.get("title"),
                                    (j.get("locationsText") or "").strip(), f"{base}/{site}{path}",
                                    _workday_posted(j.get("postedOn")), None, "", posted_approx=True))

    for term in terms:
        pages = []
        try:
            first = page(term, 0)
            pages.append(first)
            answered = True
            total = first.get("total") if isinstance(first.get("total"), int) else None
            if first.get("jobPostings") and relevance_stop and F is not None:
                offset, stopped = WORKDAY_PAGE, None
                end = min(total if total is not None else WORKDAY_MAX_PER_TERM, WORKDAY_MAX_PER_TERM)
                while offset < end:
                    pages.append(page(term, offset))
                    d = pages[-1]
                    if not d.get("jobPostings"):
                        break
                    if len(d["jobPostings"]) == WORKDAY_PAGE and hits(d) == 0:
                        stopped = offset + WORKDAY_PAGE
                        break
                    offset += WORKDAY_PAGE
                else:
                    if total is None or total > WORKDAY_MAX_PER_TERM:
                        stopped = end
                if stopped is not None and (total is None or stopped < total):
                    out.partial.append(f"relevance-stop: '{term}' read {stopped} of "
                                       f"{total if total is not None else 'unknown'} results")
            elif first.get("jobPostings"):
                end = min(total, WORKDAY_MAX_PER_TERM) if total is not None else WORKDAY_MAX_PER_TERM
                cut = total is None or total > WORKDAY_MAX_PER_TERM
                offset = WORKDAY_PAGE
                while offset < end:
                    pages.append(page(term, offset))
                    if total is None and not pages[-1].get("jobPostings"):
                        cut = False
                        break
                    offset += WORKDAY_PAGE
                if cut:
                    out.partial.append(f"'{term}': read {min(len(pages) * WORKDAY_PAGE, WORKDAY_MAX_PER_TERM)} of "
                                       f"{total if total is not None else 'unknown'} results")
        except (WorkdayBlocked, OutOfTime) as e:
            keep(pages)
            if not answered and not pages:
                raise
            out.partial.append(f"stopped during '{term}': {e}")
            stopped_by = e
            break
        keep(pages)

    if F is not None and stopped_by is not None:
        if any(ats_more.wanted(p["title"], F) for p in out):
            out.partial.append("job pages not read (descriptions and exact dates missing)")
    elif F is not None:
        wanted = [p for p in out if ats_more.wanted(p["title"], F)]

        def detail(path):
            return workday_call(host, lambda: fetch(f"{base}/wday/cxs/{tenant}/{site}{path}", deadline=deadline),
                                deadline=deadline)

        got = ats_more.fetch_details([p["ext_id"] for p in wanted], detail, out, "workday")
        for p in wanted:
            info = (got.get(p["ext_id"]) or {}).get("jobPostingInfo") or {}
            if info.get("jobDescription"):
                p["description"] = strip_html(info["jobDescription"])
            start = parse_ts(info.get("startDate")) if info.get("startDate") else None
            if start is not None:
                p.update(posted_at=start, posted_approx=False)
    return out


SR_PAGE = 100
SR_MAX = 10000


def from_smartrecruiters(company, slug, F=None, deadline=None):
    """SmartRecruiters public postings API (no auth). Paginated up to totalFound (guard SR_MAX)."""
    out = Postings()
    offset = 0
    while True:
        try:
            d = fetch(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit={SR_PAGE}&offset={offset}",
                      deadline=deadline)
        except OutOfTime:
            if not offset:
                raise
            out.partial.append(f"stopped at {offset} postings: the crawl's time limit was reached")
            break
        if not isinstance(d, dict):
            raise ValueError(f"smartrecruiters offset {offset}: not a JSON object")
        content = d.get("content") or []
        for j in content:
            loc = j.get("location") or {}
            locs = ", ".join(x for x in (loc.get("city") or "", loc.get("region") or "", loc.get("country") or "") if x) \
                or ("Remote" if loc.get("remote") else "")
            jid = j.get("id") or j.get("uuid") or ""
            out.append(_posting(company, "smartrecruiters", slug, jid, j.get("name"), locs,
                                f"https://jobs.smartrecruiters.com/{slug}/{jid}",
                                parse_ts(j.get("releasedDate") or j.get("createdOn")),
                                bool(loc.get("remote")), ""))
        total = d.get("totalFound") if isinstance(d.get("totalFound"), int) else None
        if not content and total is not None and offset < total:
            out.partial.append(f"stopped at {offset} of {total} postings (an empty page)")
            break
        offset += SR_PAGE
        if not content or (total is not None and offset >= total) or (total is None and len(content) < SR_PAGE):
            break
        if offset >= SR_MAX:
            out.partial.append(f"read {offset} of {total} postings")
            break
    return out


def from_workable(company, slug, F=None, deadline=None):
    """Workable public widget API (no auth). JD body included when present."""
    d = fetch(f"https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true", deadline=deadline)
    out = Postings()
    for j in (d.get("jobs", []) if isinstance(d, dict) else []):
        locs = ", ".join(x for x in (j.get("city") or "", j.get("country") or "") if x) \
            or ("Remote" if j.get("telecommuting") else "")
        code = j.get("shortcode") or ""
        url = j.get("url") or j.get("application_url") or f"https://apply.workable.com/{slug}/j/{code}/"
        out.append(_posting(company, "workable", slug, code, j.get("title"), locs, url,
                            parse_ts(j.get("published_on") or j.get("created_at")),
                            bool(j.get("telecommuting")), strip_html(j.get("description", ""))))
    return out


FETCHERS = {
    "greenhouse": from_greenhouse, "ashby": from_ashby, "lever": from_lever,
    "workday": from_workday, "smartrecruiters": from_smartrecruiters, "workable": from_workable,
    **ats_more.FETCHERS,
    **enterprise.FETCHERS,
}


def _call_fetcher(ats, fetcher, company, slug, F, deadline):
    """Call a board fetcher, passing F/deadline when the callable accepts them (so test stubs that
    take only (company, slug) continue to work)."""
    if ats == "workday":
        sig = inspect.signature(fetcher)
        kw = {}
        if "F" in sig.parameters:
            kw["F"] = F
        if "deadline" in sig.parameters:
            kw["deadline"] = deadline
        return fetcher(company, slug, F["include_titles"], **kw)
    sig = inspect.signature(fetcher)
    kw = {}
    if "F" in sig.parameters:
        kw["F"] = F
    if "deadline" in sig.parameters:
        kw["deadline"] = deadline
    return fetcher(company, slug, **kw)


FEW_MATCHES = 3  # a run with this many matches or fewer gets the "look beyond the feeds" hint
FEW_MATCHES_HINT = (
    "{n} match(es) this run. The default free feeds are mostly remote and tech jobs, and many "
    "employers (hospitals, schools, government, retailers and more) use hiring systems this crawler "
    "can't read, so a small count does not mean there are few jobs for you. ")
WEB_SEARCH_HINT = (
    "Search the web for \"{title} jobs{place}\" and for employers' own career pages (`python3 "
    "pipeline/job-crawler/discover.py --queries` prints ready-made searches), then {route}")
FEW_MATCHES_HINT += WEB_SEARCH_HINT
# The feed says what the hint says: boards are one source, never the only place jobs are.
EMPTY_FEED = "No fresh matches this run. Job boards are one source, not the only one. " + WEB_SEARCH_HINT
ROUTE_TRACKER = ("add each posting you find as a lead row in pipeline/tracker.html and apply there; "
                 "the agent fills those forms too.")
ROUTE_DIRECT = "open each posting you find and apply there."
LIST_KEYS = ("include_keywords", "exclude_patterns", "flag_patterns", "exclude_companies",
             "generic_titles", "generic_title_blockers")


def normalize_filters(F):
    """filters.yaml as crawl.py compares it: titles and every word list lowercased (job text is
    lowercased before matching, so "US Citizen" or "Acme" would otherwise never match), and an
    empty or null list read as no list, and a single value as a one-item list. A blank entry is
    dropped: it would match every posting. include_title_regex keeps its case."""
    F = config_files.listify(F)
    F["include_titles"] = [str(t).strip().lower() for t in F["include_titles"]
                           if t is not None and str(t).strip()]
    for k in LIST_KEYS:
        F[k] = [str(x).lower() for x in F[k] if x is not None and str(x).strip()]
    F["include_title_regex"] = [str(x) for x in F["include_title_regex"] if x is not None and str(x).strip()]
    return F


def read_sources():
    """sources.yaml as (settings, problems), each unusable value already swapped for its built-in
    one, so a bad number never reaches a fetcher or the interval arithmetic."""
    cfg, problems = api_sources.read_config()
    cfg, bad = config_files.clean_source_settings(cfg, api_sources.DEFAULTS)
    return cfg, problems + bad


ALL_FAILED_HINT = (
    "Every source failed this run (no connection, rate limits, or sites answering with errors), so "
    "this run says nothing about your titles or filters. Check your connection and run the crawler "
    "again in about an hour; `sources` and `errors` say what each one answered.")


def all_sources_failed(report):
    """True when at least one source was tried and none of them answered. A source that answered
    with no jobs did answer; so did one reusing its last good results inside its fetch interval."""
    tried = [r for r in report if r.get("status") != "skipped" and r.get("name") not in api_sources.NOT_SOURCES]

    def answered(r):
        return r["status"] == "ran" or (r["status"] == "cached"
                                        and (r.get("jobs") or not r.get("last_attempt_failed")))
    return bool(tried) and not any(answered(r) for r in tried)


BAD_BOARDS_HINT = (
    "None of the rows in boards.yaml could be used (`errors` names each one), so no company board was "
    "searched this run. Each row needs a company, an ats and a slug, like `- {company: Acme, ats: "
    "greenhouse, slug: acme}`. Fix those rows, or run `python3 pipeline/job-crawler/discover.py --sweep` "
    "to add working ones.")
BAD_BOARDS_REST_FAILED = (
    "The job APIs and Hacker News did not answer this run either; `sources` says what each one "
    "answered. Fix the boards.yaml rows and run the crawler again.")


def usable_boards(boards):
    """boards.yaml as (rows, errors). A row missing its company, ats or slug is left out and named
    in `errors`, so one bad row never stops the crawl."""
    rows = boards.get("boards") if isinstance(boards, dict) else boards
    if not rows:
        return [], []
    if not isinstance(rows, list):
        return [], ["boards.yaml: `boards:` is not a list, so no company boards were read. Each row "
                    "should look like `- {company: Acme, ats: greenhouse, slug: acme}`."]
    good, errors = [], []
    for n, b in enumerate(rows, 1):
        missing = [k for k in ("company", "ats", "slug") if not (isinstance(b, dict) and b.get(k))]
        if missing:
            name = f" ({b['company']})" if isinstance(b, dict) and b.get("company") else ""
            errors.append(f"boards.yaml row {n}{name}: no {' or '.join(missing)}, so it was skipped.")
            continue
        good.append(dict(company=str(b["company"]), ats=str(b["ats"]), slug=str(b["slug"])))
    return good, errors


def board_http_note(code):
    """What an HTTP error from a company board most likely means, for the report's `errors`."""
    if code == 429:
        return "HTTP 429 (rate limited; try again later)"
    if code >= 500:
        return f"HTTP {code} (the board's server had a problem; try again later)"
    return f"HTTP {code} (bad slug?)"


def search_hint(template, F, **kw):
    """`template` filled with your first title, your first home metro (if any) and where to put what
    you find. F may be None or carry no titles (the feed of a run that stopped early)."""
    F = F or {}
    try:
        _, onsite, metros = locations.settings(F)
    except ValueError:
        onsite, metros = "anywhere", ()
    place = f" {metros[0]}" if metros else ""
    title = (F.get("include_titles") or ["your job title"])[0]
    return template.format(title=title, place=place,
                           route=ROUTE_TRACKER if TRACKER.exists() else ROUTE_DIRECT, **kw)


def few_matches_hint(n, F):
    """The plain hint for a run that found little; None when it found enough."""
    if n > FEW_MATCHES:
        return None
    return search_hint(FEW_MATCHES_HINT, F, n=n)


def title_match(job, F):
    """The include_titles term this job's title matches, 'regex' when an optional
    include_title_regex matches, or None."""
    return titles.match_with_regex(F["include_titles"], F.get("include_title_regex") or (), job["title"])


def blocked(job, F):
    dl = (job["title"] + " " + job["description"]).lower()
    co = job["company"].lower()
    if any(x in co for x in F.get("exclude_companies") or []):
        return "excluded-company"
    hit = next((x for x in F.get("exclude_patterns") or [] if x in dl), None)
    return f"blocker:{hit.strip()}" if hit else None


def sponsorship_flagged(job, F):
    """SOFT sponsorship signal: does the posting SAY it will not sponsor a visa? Scans the SAME
    text blocked() does (title + description). Unlike blocked(), a hit here NEVER drops the
    posting on its own: whether that matters to you depends on your own work-authorization
    situation (see knowledge-base/02-work-authorization.md). The hard walls (anything you've put
    in exclude_patterns) live in blocked(), and a posting that trips BOTH is dropped by blocked()
    first (a wall always wins). Leave filters.yaml's flag_patterns empty to disable this feature
    entirely. Returns bool."""
    dl = (job["title"] + " " + job["description"]).lower()
    return any(p in dl for p in F.get("flag_patterns") or [])


def score(job, F):
    """Score = count of include_keywords hits in the title + description. Add your own bonus terms
    straight into filters.yaml's include_keywords rather than hardcoding a title bonus here: that
    keeps every scoring rule in one user-editable place. With no include_keywords set, every score
    is 0 and ranking falls back to title fit, then freshness (see RANKING)."""
    dl = (job["title"] + " " + job["description"]).lower()
    return sum(1 for k in F.get("include_keywords") or [] if str(k).lower() in dl)


def _norm_title(t):
    return " ".join(re.findall(r"[a-z0-9+#]+", (t or "").lower()))


def title_fit(job, F):
    """How closely the job title matches your include_titles, best over all of them:
    3 = the title IS one of yours (ignoring case and punctuation), 2 = it contains one as whole
    words, 1 = only as part of a longer word. 0 only when nothing matches (never kept)."""
    t = _norm_title(job["title"])
    best = 0
    for it in F.get("include_titles", []):
        n = _norm_title(it)
        if not n:
            continue
        if t == n:
            return 3
        if re.search(r"(?<![a-z0-9])" + re.escape(n) + r"(?![a-z0-9])", t):
            best = max(best, 2)
        elif titles.term_hits(it, job["title"]):
            best = max(best, 1)
    return best


def ranking_note(F):
    """The ranking rule, said plainly in the JSON output, so a 0 score is never mistaken for a signal."""
    kw = "keyword hits from your include_keywords (score)" if F.get("include_keywords") else \
        ("keyword hits (score), which is 0 for every match because include_keywords is empty, so it "
         "plays no part")
    return ("Matches are sorted by " + kw + ", then title fit (3 = the title is exactly one of your "
            "include_titles, 2 = it contains one as whole words, 1 = only as part of a word), then "
            "newest posting first (unknown dates last). Add include_keywords in filters.yaml to rank "
            "on the skills or terms you care about.")


def rank_key(m):
    return (m["score"], m.get("title_fit", 0), m["posted_at"] or "")


# Why consider() turned a posting away, in the order the gates run. Each count lands in the JSON
# `dropped`, so a run with few matches says which rule removed the rest.
DROP_REASONS = {
    "title": "the title matched none of your include_titles",
    "generic_blocker": "matched a generic title carrying a word from generic_title_blockers",
    "wall": "a hard wall: exclude_patterns or exclude_companies",
    "location": "the location rule (require_us, remote_ok, onsite_ok, home_metros)",
    "age": "posted before the lookback window",
    "no_sponsor_hidden": "flagged no-sponsorship and --hide-no-sponsor was set",
}


def _drop(stats, reason):
    d = stats.setdefault("dropped", {k: 0 for k in DROP_REASONS})
    d[reason] = d.get(reason, 0) + 1
    return None


def remote_only_hint(F, report, dropped):
    """A sentence for `hints` when remote_ok is false but the run's jobs came mostly from sources that
    list remote jobs only and no company board supplied any, so the location rule was bound to drop
    nearly everything; else None. (HN is one title-filtered thread a month, so a handful of HN jobs
    does not change the picture.)"""
    remote_ok, _, _ = locations.settings(F)
    if remote_ok:
        return None
    got = [r for r in report if r.get("status") in ("ran", "cached") and r.get("jobs")]
    remote = [r for r in got if r.get("name") in api_sources.REMOTE_ONLY]
    n_remote = sum(r["jobs"] for r in remote)
    n_other = sum(r["jobs"] for r in got if r not in remote)
    boards = sum(r["jobs"] for r in got if r.get("name") == "ats-boards")
    if not remote or boards or n_remote <= n_other:
        return None
    names = ", ".join(r.get("label") or r.get("name") for r in remote)
    return ("remote_ok is false in filters.yaml, but " + str(n_remote) + " of the " + str(n_remote + n_other)
            + " jobs fetched this run came from sources that list remote jobs only (" + names + ") and no "
            "company board was read, so the location rule dropped " + str(dropped.get("location", 0))
            + " postings. Onsite and hybrid postings come mostly from company boards: run "
            "`python3 pipeline/job-crawler/discover.py --sweep` to fill boards.yaml. Or set "
            "remote_ok: true if remote work suits you.")


def consider(j, F, args, cutoff, stats):
    """Run one normalized posting (from ANY source) through the shared gates (title match,
    generic title blocker, reject patterns, US-location, freshness) and return a match dict or None."""
    stats["raw_jobs"] += 1
    m = title_match(j, F)
    if not m:
        return _drop(stats, "title")
    stats["title_hits"] += 1
    if titles.is_blocked_generic(m, j["title"], F):
        return _drop(stats, "generic_blocker")
    if blocked(j, F):
        return _drop(stats, "wall")
    if not locations.location_ok(j, F):
        return _drop(stats, "location")
    fresh = j["posted_at"] is None or j["posted_at"] >= cutoff
    if not args.all and not fresh:
        return _drop(stats, "age")
    # SOFT no-sponsor flag: keep the posting, tag it. --hide-no-sponsor drops the flagged ones.
    no_sponsor = sponsorship_flagged(j, F)
    if no_sponsor and getattr(args, "hide_no_sponsor", False):
        return _drop(stats, "no_sponsor_hidden")
    comp_info = comp.parse(j.get("pay"), j.get("description"))
    return dict(company=j["company"], title=j["title"], location=j["location"], url=j["url"],
                posted_at=j["posted_at"].isoformat() if j["posted_at"] else None,
                remote=j["remote"], score=score(j, F), title_fit=title_fit(j, F), matched=m,
                source=j.get("source", "ats"), ats=j.get("ats") or j.get("source", "ats"),
                board=j.get("board") or "", ext_id=j.get("ext_id") or "",
                no_sponsor_flag=no_sponsor, posted_approx=bool(j.get("posted_approx")),
                fresh=fresh, **comp_info)


# outputs: the review feed + the tracker leads
def _md_esc(s):
    return (s or "").replace("|", "\\|").replace("\n", " ").strip()


_SRC_LABEL = dict({"hn": "HN Who's Hiring", "ats": "ATS board"}, **api_sources.LABELS)


def _src_label(m):
    return _SRC_LABEL.get(m.get("source", "ats"), m.get("source", "ats"))


def write_feed(matches, hours, keywords_on=True, all_failed=False, bad_boards=False, F=None):
    now = config_files.local_now().strftime("%Y-%m-%d %H:%M %Z")  # your own local time
    nflag = sum(1 for m in matches if m.get("no_sponsor_flag"))
    meta = (f"_Generated {now} · last {hours}h · {len(matches)} match(es)"
            + (f" · {nflag} ⚠ no-sponsor" if nflag else "") + " · via `pipeline/job-crawler/crawl.py`._")
    L = ["# Job feed: fresh roles from company job boards, free job APIs and HN Who's Hiring", "",
         meta, "",
         "Real postings only, pulled straight from the source. Sources: company ATS boards "
         "(boards.yaml), free job APIs (sources.yaml), and the monthly Hacker News \"Who is "
         "hiring?\" thread; the Source column names where each row came from. Filtered per "
         "`filters.yaml`'s title/keyword/location rules. HN posts are freeform, so verify company, "
         "role, and any sponsorship claim on the source before applying.", ""]
    used = [s for s in api_sources.ORDER if any(m.get("source") == s for m in matches)]
    if used:
        L += ["Job listings credited to their sources, each row linking to the original posting: "
              + ", ".join(f"[{api_sources.LABELS[s]}]({api_sources.HOMEPAGES[s]})" for s in used)
              + ". For your own use only; these terms forbid re-posting the jobs elsewhere.", ""]
    if nflag:
        L += ["**⚠ no-sponsor flag (Flag column):** the posting says it will not sponsor a visa. "
              "It is KEPT here, not dropped, by default; whether that matters depends on your own "
              "work-authorization situation (`knowledge-base/02-work-authorization.md`). Edit "
              "`filters.yaml`'s `flag_patterns` if you'd rather these were dropped outright, or run "
              "with `--hide-no-sponsor`.", ""]
    L += ["Rows are ranked by keyword hits (Keywords, from include_keywords), then title fit (Fit: 3 = "
          "exactly one of your titles, 2 = contains it as whole words, 1 = part of a word), then newest."
          + ("" if keywords_on else " include_keywords is empty, so Keywords shows n/a and plays no part."), ""]
    L += ["| Fit | Keywords | Company | Role | Location | Pay | Posted | Source | Flag | Apply |",
          "|:-:|:-:|---|---|---|---|---|---|:-:|---|"]
    for m in matches:
        src = _src_label(m)
        flag = "⚠ no-sponsor" if m.get("no_sponsor_flag") else "n/a"
        kw = m["score"] if keywords_on else "n/a"
        pay = _md_esc(m.get("comp_text")) or "n/a"
        L.append(f"| {m.get('title_fit', 'n/a')} | {kw} | **{_md_esc(m['company']) or 'n/a'}** | {_md_esc(m['title'])} | "
                 f"{_md_esc(m['location']) or 'n/a'} | {pay} | {(m['posted_at'] or '')[:10]} | {src} | {flag} | "
                 f"[open]({m['url']}) |")
    if not matches:
        empty = ("Every source failed this run, so nothing could be checked. Run the crawler again later."
                 if all_failed else _md_esc(search_hint(EMPTY_FEED, F)))
        if all_failed and bad_boards:
            empty = "No row in boards.yaml could be used and the other sources did not answer. Fix those rows and run it again."
        L.append(f"| n/a | n/a | n/a | _{empty}_ | n/a | n/a | n/a | n/a | n/a | n/a |")
    FEED.write_text("\n".join(L) + "\n")
    return str(FEED)


def _js_row(m):
    """One APPLICATIONS row in the exact shape of .claude/rules/records-format.md section 1 (when
    this crawler sits in the full release), so scripts/records_check.py accepts it: `posted` is
    YYYY-MM-DD or "unknown" (an approximate date goes into notes as "posted (as recorded): ..."),
    `folder` is "" (no dossier yet), `comp` is `comp_text` (or "") and `compK` is `comp_min_usd // 1000`
    (integer floor) or `null` when unknown, never a guessed zero, and a
    `lead` row carries no `applied` field (that is set the turn the row flips to applied)."""
    def q(s):
        return (s or "").replace("\\", "").replace('"', "'").replace("\n", " ")

    def qurl(u):
        return (u or "").replace("\\", "%5C").replace('"', "%22").replace("\n", "")
    posted_raw = (m["posted_at"] or "")[:10]
    approx = bool(m.get("posted_approx")) and bool(posted_raw)
    posted = "" if approx else posted_raw
    today = config_files.local_now().date().isoformat()  # your own local date
    flagged = bool(m.get("no_sponsor_flag"))
    spon = "no" if flagged else "ask"
    src_label = "the crawler" if m.get("source", "ats") == "ats" else _src_label(m)

    # A table cell holds a FACT, never a paragraph (docs/DESIGN.md's table law); `next` is a
    # short, verb-first imperative. Everything else goes in `notes`, revealed only when a row
    # expands.
    if flagged:
        nxt = "Apply anyway if your own work-authorization answer supports it. Check the form."
    elif m.get("source") == "hn":
        nxt = "Verify the post on the source, then apply. Then chase a referral."
    else:
        nxt = "Read the full JD, tailor, apply, then chase a referral."

    notes = (f"Found by {src_label} on {today}"
             + (f" (posted {posted})." if posted else ".")
             + (f" posted (as recorded): about {posted_raw}, from the board's relative date." if approx else "")
             + " Read the full JD before tailoring, never a summary."
             " A referral is generally the strongest lever on a callback; being early is a real"
             " but modest edge (CLAUDE.md §5).")
    if flagged:
        notes = ("This posting states it will not sponsor. Whether that rules it out depends on"
                 " your own work-authorization situation: see knowledge-base/02-work-authorization.md"
                 " and answer any form question exactly per knowledge-base/12-application-answers.md §3,"
                 " never by assumption. " + notes)
    if m.get("source") == "hn":
        notes = ("Freeform HN post, so the company, role, and location are unverified. Check them on"
                 " the source before applying. " + notes)

    url = qurl(m["url"])
    posted_js = f'"{posted}"' if posted else '"unknown"'
    comp_text = q(m.get("comp_text") or "")
    cmin = m.get("comp_min_usd")
    comp_k = str(cmin // 1000) if isinstance(cmin, int) and not isinstance(cmin, bool) else "null"
    # Full per-job record: fresh crawler rows carry the same schema as every other row. source is
    # always "crawl-jobs" here; jd/apply = the real posting URL; folder/refs start empty
    # (no dossier, no referral, never guessed). Missing values render as the no-data glyph in the
    # tracker, never a fake value.
    return (f'  {{co:"{q(m["company"])}", role:"{q(m["title"])}", loc:"{q(m["location"])}", '
            f'comp:"{comp_text}", compK:{comp_k}, status:"lead", fit:"watch", spon:"{spon}", posted:{posted_js},\n'
            f'   source:"crawl-jobs", jd:"{url}", apply:"{url}", folder:"", refs:0,\n'
            f'   next:"{q(nxt)}", notes:"{q(notes)}", link:"{url}"}},')


TRACKER_URL_FIELD = re.compile(r'\b(?:link|jd|apply):"([^"]+)"')
TRACKING_KEYS = {"gclid", "fbclid", "msclkid", "mc_cid", "mc_eid", "gh_src", "lever-source",
                 "lever-origin", "ref", "referrer", "src", "trk", "_hsenc", "_hsmi"}


def same_posting_key(url):
    """A URL reduced to what names the posting, so the same job read twice compares equal: no
    scheme, host lower-cased without `www.`, no trailing slash, no fragment, no tracking query keys
    (`utm_*` and TRACKING_KEYS), the other keys sorted. "" for a blank URL."""
    from urllib.parse import urlsplit, parse_qsl, urlencode
    u = (url or "").strip()
    if not u:
        return ""
    if "://" not in u:
        u = "//" + u.lstrip("/")
    p = urlsplit(u)
    host = p.netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    q = sorted((k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
               if not k.lower().startswith("utm_") and k.lower() not in TRACKING_KEYS)
    return host + (p.path.rstrip("/") or "") + ("?" + urlencode(q) if q else "")


def patch_tracker(matches):
    """Append new, deduped `lead` rows to tracker.html's APPLICATIONS array. Safe: validates
    the array structure survived before writing; aborts (writes nothing) if anything is off."""
    if not TRACKER.exists():
        return {"error": "tracker.html not found", "added": 0}
    src = TRACKER.read_text()
    marker = "const APPLICATIONS = ["
    i = src.find(marker)
    if i < 0:
        return {"error": "APPLICATIONS array marker not found; NOT patched", "added": 0}
    # One posting, one row (records-format.md section 1): a row added by hand from a web search
    # carries the URL in `jd`/`apply` and no `link`, so every URL field counts, compared normalised.
    # No role check here, on purpose: a crawler result's URL names one posting, so a row already
    # holding that exact URL is that posting, and a second row risks a second application.
    # (records_check adds the role check for rows written by hand, where `jd` can be a shared page.)
    existing = {same_posting_key(u) for u in TRACKER_URL_FIELD.findall(src)} - {""}
    new = []
    for m in matches:
        k = same_posting_key((m["url"] or "").replace('"', "%22"))
        if k and k not in existing:
            existing.add(k)  # two results for one posting in the same run add one row
            new.append(m)
    if not new:
        return {"added": 0}
    rows = "\n".join(_js_row(m) for m in new)
    at = i + len(marker)
    patched = src[:at] + "\n" + rows + src[at:]
    patched = re.sub(r'const UPDATED = "[^"]*";',
                     f'const UPDATED = "{config_files.local_now().date().isoformat()}";',
                     patched, count=1)
    # safety: exactly one array, closer present, and row count grew by exactly len(new)
    if (patched.count(marker) == 1 and "];" in patched
            and patched.count('co:"') == src.count('co:"') + len(new)):
        TRACKER.write_text(patched)
        return {"added": len(new), "companies": sorted({m["company"] for m in new})}
    return {"error": "post-patch validation failed; tracker NOT written", "added": 0}


def main():
    ap = argparse.ArgumentParser(
        description="Fetch fresh postings matching filters.yaml from company boards, free job APIs "
                    "and HN Who's Hiring.",
        epilog="Ranking: keyword hits (include_keywords), then title fit, then newest; the JSON "
               "`ranking` field says which applies. Location: filters.yaml's require_us gate plus "
               "remote_ok / onsite_ok / home_metros (see locations.py).")
    ap.add_argument("--hours", type=int, default=None, help="lookback window in hours (default: "
                    "filters.yaml lookback_hours, 72; set 2160 for 90 days)")
    ap.add_argument("--max-minutes", type=float, default=0,
                    help="stop starting new network requests after this many minutes (0 = no limit)")
    ap.add_argument("--company", default=None, help="only companies whose name contains this")
    ap.add_argument("--all", action="store_true", help="ignore the lookback window")
    ap.add_argument("--write", action="store_true",
                    help="write job-feed.md" + (" + patch tracker.html" if TRACKER.exists() else ""))
    ap.add_argument("--no-hn", action="store_true",
                    help="skip the HN 'Who's Hiring' source")
    ap.add_argument("--no-api", action="store_true",
                    help="skip the free job APIs configured in sources.yaml")
    ap.add_argument("--hide-no-sponsor", action="store_true",
                    help="exclude postings flagged 'no sponsorship' (default: include + flag them)")
    args = ap.parse_args()

    if not 0 <= args.max_minutes < float("inf"):
        print("--max-minutes must be 0 (no limit) or a positive number of minutes.", file=sys.stderr)
        sys.exit(2)
    try:
        F = normalize_filters(load_yaml("filters.yaml"))
        boards_missing = not (HERE / "boards.yaml").exists()
        boards = {} if boards_missing else load_yaml("boards.yaml")
    except config_files.ConfigError as e:
        print(str(e), file=sys.stderr)
        sys.exit(2)
    if not F["include_titles"]:
        print(NO_TITLES, file=sys.stderr)
        sys.exit(2)
    try:
        location_rule = locations.describe(F)
        hours = config_files.lookback_hours(F.get("lookback_hours", 72), args.hours)
    except (ValueError, config_files.ConfigError) as e:
        print(str(e), file=sys.stderr)
        sys.exit(2)
    reset_workday_paces()
    deadline = time.monotonic() + args.max_minutes * 60 if args.max_minutes and args.max_minutes > 0 else None
    board_list, errors = usable_boards(boards)
    bad_boards = bool(errors) and not board_list  # rows were there, and not one could be used
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)

    matches, hints, partial_boards = [], [], []
    seen_keys, rejected_keys, on_boards = set(), set(), set()
    failed_boards = unread = 0
    report = []  # one entry per source: what ran, what it returned, what was skipped and why
    stats = {"boards": 0, "raw_jobs": 0, "title_hits": 0, "dropped": {k: 0 for k in DROP_REASONS}}
    for b in board_list:
        company, ats, slug = b["company"], str(b["ats"]).strip().lower(), b["slug"]
        if args.company and args.company.lower() not in company.lower():
            continue
        fetcher = FETCHERS.get(ats)
        if not fetcher:
            tail = ", or add the posting as a lead row in pipeline/tracker.html" if TRACKER.exists() else ""
            errors.append(f"{company}: unknown ats '{ats}' (this crawler reads " + ", ".join(sorted(FETCHERS))
                          + "; for any other system pass the careers URL to `discover.py --urls -`" + tail + ")")
            continue
        if deadline is not None and time.monotonic() >= deadline:
            unread += 1
            continue
        try:
            jobs = _call_fetcher(ats, fetcher, company, slug, F, deadline)
        except OutOfTime:
            unread += 1
            continue
        except urllib.error.HTTPError as e:
            errors.append(f"{company} ({ats}:{slug}): {board_http_note(e.code)}")
            failed_boards += 1
            continue
        except Exception as e:
            errors.append(f"{company} ({ats}:{slug}): " + plain_failure(f"{type(e).__name__} {str(e)[:70]}"))
            failed_boards += 1
            continue
        stats["boards"] += 1
        partial = list(getattr(jobs, "partial", None) or ())
        if partial:
            partial_boards.append({"company": company, "ats": ats, "slug": slug, "notes": partial})
        for j in jobs:
            hits_before = stats["title_hits"]
            mm = consider(j, F, args, cutoff, stats)
            hit = stats["title_hits"] > hits_before
            ct = (_company_key(j.get("company")), _company_key(j.get("title")))
            rk = role_key(j) if j.get("ext_id") else ""
            if hit:
                if ct[0]:
                    on_boards.add(ct)
                if not mm and rk:
                    rejected_keys.add(rk)
            if mm:
                if rk and rk in seen_keys:
                    continue
                if rk:
                    seen_keys.add(rk)
                matches.append(mm)
    n_ats = len(matches)
    if unread:
        errors.append(f"{unread} board(s) not read: the crawl's time limit was reached. Run again, or raise --max-minutes")
    if board_list:
        entry = {"name": "ats-boards", "label": "Company ATS boards (boards.yaml)", "status": "ran",
                 "boards_listed": len(board_list), "boards_read": stats["boards"],
                 "jobs": stats["raw_jobs"], "matches": n_ats}
        if unread:
            entry["boards_unread"] = unread
        if failed_boards and not stats["boards"]:
            entry.update(status="error", reason="every board failed; `errors` says why")
        report.append(entry)
    else:
        report.append({"name": "ats-boards", "label": "Company ATS boards (boards.yaml)",
                       "status": "skipped", "jobs": 0, "matches": 0,
                       "reason": ("boards.yaml has no usable rows; `errors` says why" if errors else
                                  f"boards.yaml is missing (restore it with `{RESTORE_BOARDS}` (or, in a Download-ZIP copy, download that file again from the repo's GitHub page))" if boards_missing else
                                  "boards.yaml has no company boards yet (run discover.py --sweep)")})
        hints.append(BAD_BOARDS_HINT if errors else MISSING_BOARDS_HINT if boards_missing else NO_BOARDS_HINT)

    # free job APIs (sources.yaml). Each is fetched politely within its own terms; the same
    # job seen on an ATS board above is not listed twice. Failures are non-fatal.
    if args.no_api:
        report.append({"name": "job-apis", "label": "Free job APIs (sources.yaml)", "status": "skipped",
                       "jobs": 0, "matches": 0, "reason": "--no-api"})
    else:
        try:
            source_settings, problems = read_sources()
            api_jobs, api_report = api_sources.collect(F["include_titles"], source_settings, cache_dir=CACHE_DIR,
                                                       deadline=deadline)
            api_report += [{"name": api_sources.CONFIG_ENTRY, "label": "sources.yaml", "status": "error",
                            "jobs": 0, "reason": p} for p in problems]
        except Exception as e:  # a broken sources.yaml must never break the crawl
            api_jobs, api_report = [], [{"name": "job-apis", "label": "Free job APIs", "status": "error",
                                         "jobs": 0, "reason": f"{type(e).__name__} {str(e)[:80]}"}]
        seen_ct = {(_company_key(m["company"]), _company_key(m["title"])) for m in matches if m.get("company")}
        per = {}
        def _agg_dedupe_key(j):
            src = j.get("source") or ""
            ident = employer_identity(j.get("url")) if src not in ("himalayas", "jobicy") else None
            if ident:
                return role_key({"ats": ident[0], "board": ident[1], "ext_id": ident[2]})
            if j.get("ext_id"):
                return role_key(j)
            return None
        for j in api_jobs:
            if args.company and args.company.lower() not in (j.get("company") or "").lower():
                continue
            ct = (_company_key(j.get("company")), _company_key(j.get("title")))
            ek = _agg_dedupe_key(j)
            if ek is None and ct[0] and ct in on_boards:
                stats["raw_jobs"] += 1  # read, and already listed from the company's own board
                continue
            mm = consider(j, F, args, cutoff, stats)
            if not mm:
                continue
            if ek and (ek in rejected_keys or ek in seen_keys):
                continue
            if not ek and ct[0] and ct in seen_ct:
                continue
            if ek:
                seen_keys.add(ek)
            if ct[0]:
                seen_ct.add(ct)
            matches.append(mm)
            per[j["source"]] = per.get(j["source"], 0) + 1
        for r in api_report:
            r["matches"] = per.get(r["name"], 0)
            if r.get("reason"):
                r["reason"] = plain_failure(r["reason"])
        hints += [r["reason"] for r in api_report if r["name"] == api_sources.CONFIG_ENTRY]
        report += api_report

    # HN "Who's Hiring" source (on by default; --no-hn to skip). Failures are non-fatal.
    hn_meta = None
    if not args.no_hn:
        n_before = len(matches)
        try:
            hn_sig = inspect.signature(hn.collect)
            hn_kw = {}
            if "since" in hn_sig.parameters and not args.all:
                hn_kw["since"] = cutoff
            if "deadline" in hn_sig.parameters:
                hn_kw["deadline"] = deadline
            hn_jobs, hn_meta = hn.collect(F, **hn_kw)
            for j in hn_jobs:
                if args.company and args.company.lower() not in (j.get("company") or "").lower():
                    continue
                ct = (_company_key(j.get("company")), _company_key(j.get("title")))
                ident = employer_identity(j.get("url"))
                ek = role_key({"ats": ident[0], "board": ident[1], "ext_id": ident[2]}) if ident else (
                    role_key(j) if j.get("ext_id") else None)
                if not ident and ct[0] and ct in on_boards:
                    stats["raw_jobs"] += 1
                    continue
                mm = consider(j, F, args, cutoff, stats)
                if not mm:
                    continue
                if ek and (ek in rejected_keys or ek in seen_keys):
                    continue
                if not ek and ct[0] and ct in seen_ct:
                    continue
                if ek:
                    seen_keys.add(ek)
                if ct[0]:
                    seen_ct.add(ct)
                matches.append(mm)
            report.append({"name": "hn", "label": "HN Who's Hiring", "status": "ran",
                           "jobs": len(hn_jobs), "matches": len(matches) - n_before})
        except Exception as e:
            why = plain_failure(f"{type(e).__name__} {str(e)[:80]}")
            errors.append(f"hn (who's hiring): {why}")
            report.append({"name": "hn", "label": "HN Who's Hiring", "status": "error", "jobs": 0,
                           "matches": 0, "reason": why})
    else:
        report.append({"name": "hn", "label": "HN Who's Hiring", "status": "skipped", "jobs": 0,
                       "matches": 0, "reason": "--no-hn"})

    matches.sort(key=rank_key, reverse=True)
    failed_all = all_sources_failed(report)
    nothing_ran = bool(report) and all(r.get("status") == "skipped" for r in report)
    if nothing_ran:  # every source was off or empty: say so, and never report it as a run with no jobs
        hints[:] = [BAD_BOARDS_HINT + " The job feeds and Hacker News were also switched off (--no-api, --no-hn)."
                    if errors else NOTHING_SEARCHED]
        failed_all = True
    elif failed_all:  # the sources are the problem here, so no hint about titles or location
        board_errors = [e for e in errors if not e.startswith("hn ")]
        dead = [e for e in board_errors if "404" in e or "no board" in e.lower()]
        if board_errors and len(dead) == len(board_errors) and not any(r.get("status") in ("error", "cached") for r in report
                                                             if r.get("name") not in ("ats-boards",)):
            # every failure was a board that does not exist: the rows are wrong, and a retry will not fix them
            hints.append("Every company board in boards.yaml answered 404 (no board at that name), so the rows are "
                         "wrong, not your connection: " + "; ".join(dead[:5]) + ". Fix or remove those rows, or find "
                         "the right ones with `python3 pipeline/job-crawler/discover.py --company \"Name\"`.")
        else:
            hints.append(BAD_BOARDS_REST_FAILED if bad_boards else ALL_FAILED_HINT)
    else:
        ro_hint = remote_only_hint(F, report, stats["dropped"])
        if ro_hint:
            hints.append(ro_hint)
        # feeds that were not searched this run: say which and when, before any hint about your field
        held = [r for r in report if r.get("status") == "cached" and (r.get("last_attempt_failed") or r.get("stale_titles"))]
        if held:
            hints.append("Not searched this run: " + "; ".join(
                f"{r.get('label') or r['name']} ({'its last call failed' if r.get('last_attempt_failed') else 'its saved results are for your earlier titles'}, "
                f"next call in about {r.get('retry_in', '?')} min)" for r in held)
                + ". Run the crawler again after that; a small count before then says nothing about your field.")
        bad_rows = [e for e in errors if e and not e.startswith("hn ")]  # boards only; HN failures are named below
        if bad_rows and not bad_boards:
            hints.append(f"{len(bad_rows)} company board(s) could not be read this run: " + "; ".join(bad_rows[:5])
                         + ("; more in `errors`." if len(bad_rows) > 5 else "."))
        hn_down = [e for e in errors if e.startswith("hn ")]
        if hn_down:
            hints.append("Hacker News could not be read this run (" + hn_down[0].split(": ", 1)[-1]
                         + "); the other sources ran.")
        few = few_matches_hint(len(matches), F)
        fresh_feed = any(r.get("status") == "ran" for r in report if r.get("name") not in ("ats-boards", "hn"))
        if few and (fresh_feed or not held):
            hints.append(few)
        too_old = stats["dropped"].get("age", 0)
        wider = 720 if hours < 720 else 2160
        if few is not None and too_old and hours < wider:  # matching postings exist, just older than this run's window
            hints.append(f"{too_old} posting(s) match your titles but were posted before the last {hours} hours; "
                         f"run with `--hours {wider}` to see them.")

    out = dict(generated=config_files.local_now().isoformat(), lookback_hours=hours,
               boards=stats["boards"], raw_jobs=stats["raw_jobs"], title_hits=stats["title_hits"],
               count=len(matches),
               dropped=stats["dropped"], dropped_reasons=DROP_REASONS,
               count_by_source={s: sum(1 for m in matches if m["source"] == s)
                                for s in sorted({m["source"] for m in matches})},
               no_sponsor=sum(1 for m in matches if m.get("no_sponsor_flag")),
               ranking=ranking_note(F), location_rule=location_rule,
               sources=report,
               sources_note=("Sources are not a fixed set: company boards come from boards.yaml "
                             "(grow it with discover.py), job APIs from sources.yaml, plus HN. "
                             "`sources` lists each one, what it returned, and why any was skipped."),
               hints=hints, hn=hn_meta, matches=matches, errors=errors)
    wd_pace = workday_pace_report()
    if wd_pace:
        out["workday_pace"] = wd_pace
    if partial_boards:
        out["partial_boards"] = partial_boards
    if args.write:
        out["feed_written"] = write_feed(matches, hours, keywords_on=bool(F.get("include_keywords")),
                                         all_failed=failed_all, bad_boards=bad_boards, F=F)
        if TRACKER.exists():  # no tracker file -> feed only, no tracker key, no error
            out["tracker"] = patch_tracker(matches)
    for h in hints:
        print(h, file=sys.stderr)
    print(json.dumps(out, indent=2))
    if failed_all:
        sys.exit(3)  # nothing could be fetched: not a run with no matches, so never exit 0


if __name__ == "__main__":
    main()
