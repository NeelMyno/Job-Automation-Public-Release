#!/usr/bin/env python3
"""More per-company job boards: BambooHR, Rippling, Gem, Recruitee, Breezy HR, Pinpoint and Polymer.

Each reader has the signature `from_<ats>(company, slug, F=None)` and returns a `Postings` list
(a `list` subclass carrying `.partial` notes) of normalized posting dicts:
  company, title, location, url, posted_at (tz-aware UTC datetime or None), posted_approx,
  remote (bool or None), description, source ("ats"), ats, board, ext_id, pay

Every endpoint is public JSON with no key and no login:
  bamboohr   GET https://<slug>.bamboohr.com/careers/list                    (no redirects; detail per hit)
  rippling   GET https://api.rippling.com/platform/api/ats/v1/board/<slug>/jobs (merges locations by uuid)
  gem        GET https://api.gem.com/job_board/v0/<slug>/job_posts/          bare list, body included
  recruitee  GET https://<slug>.recruitee.com/api/offers/                    {"offers": [...]}, body included
  breezy     GET https://<slug>.breezy.hr/json                               bare list, no body
  pinpoint   GET https://<slug>.pinpointhq.com/postings.json                 {"data": [...]}, body, no date
  polymer    GET https://api.polymer.co/v1/hire/organizations/<slug>/jobs    paged {"items", "meta"}, detail per hit

HONESTY: only real fields are copied. A field the board does not give stays "" or None. LinkedIn
URLs are skipped. Stdlib only.

Run:  python3 ats_more.py --selftest
"""
import html
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import http_util
import titles

FETCH_TIMEOUT = 25
DETAIL_PARALLEL = 4
POLYMER_MAX_PAGES = 50
BLOCKED_HOSTS = ("linkedin.com", "lnkd.in", "licdn.com")
_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_LOCALE = re.compile(r"^[a-z]{2}(-[A-Za-z]{2,4})?$")


class Postings(list):
    """A fetcher's result list carrying `.partial` notes for anything that could not be read in full."""

    def __init__(self, *a):
        super().__init__(*a)
        self.partial = []


def strip_html(s):
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", str(s))
    return html.unescape(re.sub(r"\s+", " ", s)).strip()


def parse_ts(v):
    """ISO-8601 string (including 'YYYY-MM-DD HH:MM:SS UTC' and '+0000' offsets), or ms-epoch int/str.
    Returns tz-aware UTC datetime or None."""
    if v is None or v == "":
        return None
    try:
        if isinstance(v, bool):
            return None
        if isinstance(v, (int, float)) or (isinstance(v, str) and v.isdigit()):
            return datetime.fromtimestamp(int(v) / 1000, tz=timezone.utc)
        s = str(v).strip()
        if s.endswith(" UTC"):
            s = s[:-4].replace(" ", "T") + "+00:00"
        s = s.replace("Z", "+00:00")
        if len(s) > 5 and s[-5] in "+-" and s[-4:].isdigit():
            s = s[:-2] + ":" + s[-2:]
        # Python 3.9's fromisoformat takes only 0, 3 or 6 fractional digits.
        s = re.sub(r"\.(\d+)", lambda m: "." + (m.group(1) + "000000")[:6], s, count=1)
        d = datetime.fromisoformat(s)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _blocked(url):
    host = (urllib.parse.urlsplit(url or "").hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in BLOCKED_HOSTS)


def _join(*parts):
    out = []
    for x in parts:
        x = (x or "").strip() if isinstance(x, str) else ""
        if x and x not in out:
            out.append(x)
    return ", ".join(out)


def _text(*parts):
    return " ".join(x for x in (strip_html(p) for p in parts if isinstance(p, str)) if x)


def make_posting(company, ats, board, ext_id, title, location, url, posted_at, remote, description,
                 posted_approx=False, pay=None):
    return dict(company=company, title=(title or "").strip(), location=location or "", url=url or "",
                posted_at=posted_at, posted_approx=bool(posted_approx), remote=remote,
                description=description or "", source="ats", ats=ats, board=board,
                ext_id=str(ext_id) if ext_id not in (None, "") else "", pay=pay)


def wanted(title, F):
    """True when a job's detail is worth fetching: F is None, or the title passes filters.yaml."""
    if F is None:
        return True
    terms = F.get("include_titles") or []
    regexes = F.get("include_title_regex") or []
    if not terms and not regexes:
        return True
    return titles.match_with_regex(terms, regexes, title or "") is not None


def fetch_details(items, fetch, out, label):
    """Fetch details for `items` (bounded concurrency). Failed items are recorded in `out.partial`."""
    if not items:
        return {}

    def one(it):
        try:
            return fetch(it)
        except Exception as e:
            return e

    with ThreadPoolExecutor(max_workers=DETAIL_PARALLEL) as pool:
        res = list(pool.map(one, items))
    late = sum(isinstance(r, http_util.OutOfTime) for r in res)
    if late:
        out.partial.append(f"{label} detail not read for {late} job(s): the crawl's time limit was reached")
    failed = [str(it) for it, r in zip(items, res) if isinstance(r, Exception) and not isinstance(r, http_util.OutOfTime)]
    if failed:
        out.partial.append(f"{label} detail unreadable for {len(failed)} job(s): {', '.join(failed[:5])}")
    return {it: (None if isinstance(r, Exception) else r) for it, r in zip(items, res)}


def _get_json(url, timeout=FETCH_TIMEOUT, deadline=None):
    req = urllib.request.Request(url, headers={"User-Agent": http_util.UA, "Accept": "application/json"})
    return json.loads(http_util.read_url(req, timeout=timeout, deadline=deadline, retry_429=True, retry_5xx=True))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects: a missing BambooHR company answers 302 to a marketing HTML page, which must
    fail loudly as HTTP 302 instead of being followed and parsed."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_NOREDIRECT = urllib.request.build_opener(_NoRedirect)


def get_json_here(url, timeout=FETCH_TIMEOUT, deadline=None, opener=None):
    """GET JSON from `url` without following redirects. Rejects non-JSON responses loudly."""
    op = opener or _NOREDIRECT.open
    req = urllib.request.Request(url, headers={"User-Agent": http_util.UA, "Accept": "application/json"})

    def _open(r, timeout):
        resp = op(r, timeout=timeout)
        ctype = (resp.headers.get("Content-Type") or "").lower()
        final = resp.geturl()
        if "json" not in ctype or urllib.parse.urlsplit(final).netloc != urllib.parse.urlsplit(url).netloc:
            raise ValueError(f"{url} answered {ctype or 'no content type'} from {final}, not JSON")
        return resp

    return json.loads(http_util.read_url(req, timeout=timeout, deadline=deadline, opener=_open,
                                         retry_429=True, retry_5xx=True))


def _rows(d, key, label):
    rows = d if key is None else (d.get(key) if isinstance(d, dict) else None)
    if not isinstance(rows, list):
        raise ValueError(f"{label}: expected a list{'' if key is None else ' under ' + repr(key)}")
    bad = [r for r in rows if not isinstance(r, dict)]
    if bad:
        raise ValueError(f"{label}: {len(bad)} list item(s) are not JSON objects")
    return rows


def _note_skipped(out, label, no_id, linkedin):
    if no_id:
        out.partial.append(f"{label}: {no_id} job(s) without an id skipped")
    if linkedin:
        out.partial.append(f"{label}: {linkedin} job(s) skipped (URL on LinkedIn)")


# Readers

def from_bamboohr(company, slug, F=None, deadline=None):
    """slug = the BambooHR subdomain (<slug>.bamboohr.com/careers). Refuses 302 redirects."""
    base = f"https://{slug}.bamboohr.com/careers"
    d = get_json_here(f"{base}/list", deadline=deadline)
    if not isinstance(d, dict) or not isinstance(d.get("result"), list):
        raise ValueError(f"bamboohr {slug}: no result list")
    out = Postings()
    jobs = [j for j in d["result"] if isinstance(j, dict) and j.get("id") not in (None, "")]
    hits = [str(j["id"]) for j in jobs if wanted(j.get("jobOpeningName"), F)]
    details = fetch_details(hits, lambda jid: get_json_here(f"{base}/{jid}/detail", deadline=deadline), out, "bamboohr")
    li = 0
    for j in jobs:
        jid = str(j["id"])
        url = f"{base}/{jid}"
        if _blocked(url):
            li += 1
            continue
        det = details.get(jid) or {}
        res = det.get("result") if isinstance(det, dict) else None
        jo = res.get("jobOpening") if isinstance(res, dict) else None
        jo = jo if isinstance(jo, dict) else {}
        loc = jo.get("location") if isinstance(jo.get("location"), dict) else j.get("location")
        loc = loc if isinstance(loc, dict) else {}
        remote = j.get("isRemote")
        out.append(make_posting(company, "bamboohr", slug, jid, jo.get("jobOpeningName") or j.get("jobOpeningName"),
                                _join(loc.get("city"), loc.get("state"), loc.get("addressCountry")),
                                url, parse_ts(jo.get("datePosted")),
                                bool(remote) if remote is not None else None,
                                strip_html(jo.get("description") or "")))
    _note_skipped(out, f"bamboohr {slug}", 0, li)
    return out


def from_rippling(company, slug, F=None, deadline=None):
    """slug = the Rippling board (ats.rippling.com/<slug>). Merges one-row-per-location by uuid."""
    api = f"https://api.rippling.com/platform/api/ats/v1/board/{slug}/jobs"
    d = _get_json(api, deadline=deadline)
    if not isinstance(d, list):
        raise ValueError(f"rippling {slug}: not a JSON list")
    merged = {}
    for row in d:
        uid = row.get("uuid") if isinstance(row, dict) else None
        if not uid:
            continue
        m = merged.setdefault(uid, {"name": row.get("name"), "url": row.get("url"), "locs": []})
        label = ((row.get("workLocation") or {}).get("label") or "").strip()
        if label and label not in m["locs"]:
            m["locs"].append(label)
    out = Postings()
    hits = [u for u, m in merged.items() if wanted(m["name"], F)]
    details = fetch_details(hits, lambda u: _get_json(f"{api}/{u}", deadline=deadline), out, "rippling")
    li = 0
    for uid, m in merged.items():
        url = m["url"] or f"https://ats.rippling.com/{slug}/jobs/{uid}"
        if _blocked(url):
            li += 1
            continue
        det = details.get(uid) or {}
        desc = det.get("description") if isinstance(det, dict) else None
        body = " ".join(strip_html(desc.get(k) or "") for k in ("role", "company")).strip() \
            if isinstance(desc, dict) else ""
        locs = ", ".join(m["locs"])
        out.append(make_posting(company, "rippling", slug, uid, m["name"], locs, url,
                                parse_ts(det.get("createdOn")) if isinstance(det, dict) else None,
                                True if "remote" in locs.lower() else None, body))
    _note_skipped(out, f"rippling {slug}", 0, li)
    return out


def _gem_list(slug, deadline=None):
    return _get_json(f"https://api.gem.com/job_board/v0/{slug}/job_posts/", deadline=deadline)


def from_gem(company, slug, F=None, deadline=None):
    """slug = the Gem board's vanity path (jobs.gem.com/<slug>). Body is in the list."""
    rows = _rows(_gem_list(slug, deadline=deadline), None, f"gem {slug}")
    out, no_id, li = Postings(), 0, 0
    for j in rows:
        jid = j.get("id")
        if jid in (None, ""):
            no_id += 1
            continue
        url = j.get("absolute_url") or f"https://jobs.gem.com/{slug}/{jid}"
        if _blocked(url):
            li += 1
            continue
        loc = j.get("location") if isinstance(j.get("location"), dict) else {}
        lt = (j.get("location_type") or "").lower()
        remote = True if lt == "remote" else (False if lt else None)
        body = j.get("content_plain") or strip_html(j.get("content") or "")
        out.append(make_posting(company, "gem", slug, jid, j.get("title"), loc.get("name") or "",
                                url, parse_ts(j.get("first_published_at")), remote,
                                " ".join(str(body).split())))
    _note_skipped(out, f"gem {slug}", no_id, li)
    return out


def _recruitee_list(slug, deadline=None):
    return _get_json(f"https://{slug}.recruitee.com/api/offers/", deadline=deadline)


def from_recruitee(company, slug, F=None, deadline=None):
    """slug = the Recruitee subdomain (<slug>.recruitee.com). ext_id is the offer slug."""
    rows = _rows(_recruitee_list(slug, deadline=deadline), "offers", f"recruitee {slug}")
    out, no_id, li = Postings(), 0, 0
    for j in rows:
        oslug = j.get("slug")
        if oslug in (None, ""):
            no_id += 1
            continue
        url = j.get("careers_url") or f"https://{slug}.recruitee.com/o/{oslug}"
        if _blocked(url):
            li += 1
            continue
        remote = j.get("remote")
        out.append(make_posting(company, "recruitee", slug, oslug, j.get("title"), j.get("location") or "",
                                url, parse_ts(j.get("published_at")),
                                bool(remote) if remote is not None else None,
                                _text(j.get("description"), j.get("requirements"))))
    _note_skipped(out, f"recruitee {slug}", no_id, li)
    return out


def _breezy_list(slug, deadline=None):
    return _get_json(f"https://{slug}.breezy.hr/json", deadline=deadline)


def from_breezy(company, slug, F=None, deadline=None):
    """slug = the Breezy subdomain (<slug>.breezy.hr). The list has no body."""
    rows = _rows(_breezy_list(slug, deadline=deadline), None, f"breezy {slug}")
    out, no_id, li = Postings(), 0, 0
    for j in rows:
        jid = j.get("id")
        if jid in (None, ""):
            no_id += 1
            continue
        url = j.get("url") or f"https://{slug}.breezy.hr/p/{j.get('friendly_id') or jid}"
        if _blocked(url):
            li += 1
            continue
        locs = [x for x in (j.get("locations") or []) if isinstance(x, dict)] or \
            ([j["location"]] if isinstance(j.get("location"), dict) else [])
        names = _join(*[x.get("name") for x in locs])
        flags = [x.get("is_remote") for x in locs if isinstance(x.get("is_remote"), bool)]
        remote = any(flags) if flags else None
        out.append(make_posting(company, "breezy", slug, jid, j.get("name"), names, url,
                                parse_ts(j.get("published_date")), remote, ""))
    _note_skipped(out, f"breezy {slug}", no_id, li)
    return out


def _pinpoint_list(slug, deadline=None):
    return _get_json(f"https://{slug}.pinpointhq.com/postings.json", deadline=deadline)


def _pinpoint_id(j):
    m = re.search(_UUID, j.get("path") or j.get("url") or "")
    return m.group(0).lower() if m else j.get("id")


def from_pinpoint(company, slug, F=None, deadline=None):
    """slug = the Pinpoint subdomain (<slug>.pinpointhq.com). Body in the list; no post date."""
    rows = _rows(_pinpoint_list(slug, deadline=deadline), "data", f"pinpoint {slug}")
    out, no_id, li = Postings(), 0, 0
    for j in rows:
        pid = _pinpoint_id(j)
        if pid in (None, ""):
            no_id += 1
            continue
        url = j.get("url") or f"https://{slug}.pinpointhq.com{j.get('path') or ''}"
        if _blocked(url):
            li += 1
            continue
        loc = j.get("location") if isinstance(j.get("location"), dict) else {}
        wt = (j.get("workplace_type") or "").lower()
        remote = True if wt == "remote" else (False if wt else None)
        out.append(make_posting(company, "pinpoint", slug, pid, j.get("title"), (loc.get("name") or "").strip(),
                                url, None, remote,
                                _text(j.get("description"), j.get("key_responsibilities"),
                                      j.get("skills_knowledge_expertise"))))
    _note_skipped(out, f"pinpoint {slug}", no_id, li)
    return out


def _polymer_page(slug, page, deadline=None):
    d = _get_json(f"https://api.polymer.co/v1/hire/organizations/{slug}/jobs?page={page}", deadline=deadline)
    if not isinstance(d, dict) or not isinstance(d.get("meta"), dict):
        raise ValueError(f"polymer {slug} page {page}: no meta object")
    return d


def from_polymer(company, slug, F=None, deadline=None):
    """slug = the Polymer organization (jobs.polymer.co/<slug>). Paged; detail for title hits only."""
    label = f"polymer {slug}"
    rows, page, first, cut = [], 1, None, False
    while True:
        d = _polymer_page(slug, page, deadline=deadline)
        first = first or d
        items = _rows(d, "items", f"{label} page {page}")
        rows += items
        if d["meta"].get("is_last") is True or not items:
            break
        if page >= POLYMER_MAX_PAGES:
            cut = True
            break
        page += 1
    out, no_id, li = Postings(), 0, 0
    count = first["meta"].get("count")
    if cut:
        out.partial.append(f"{label}: read {len(rows)} of {count if isinstance(count, int) else 'unknown'} jobs")
    elif isinstance(count, int) and len(rows) < count:
        out.partial.append(f"{label}: read {len(rows)} of {count} jobs (a page came back empty)")
    jobs = []
    for j in rows:
        jid = j.get("job_id") if j.get("job_id") not in (None, "") else j.get("id")
        if jid in (None, ""):
            no_id += 1
            continue
        url = j.get("job_post_url") or f"https://jobs.polymer.co/{slug}/{jid}"
        if _blocked(url):
            li += 1
            continue
        jobs.append((str(jid), url, j))
    hits = [jid for jid, _, j in jobs if wanted(j.get("title"), F)]
    details = fetch_details(hits, lambda jid: _get_json(
        f"https://api.polymer.co/v1/hire/organizations/{slug}/jobs/{jid}", deadline=deadline), out, "polymer")
    for jid, url, j in jobs:
        det = details.get(jid)
        body = strip_html(det.get("description") or "") if isinstance(det, dict) else ""
        rp = (j.get("remoteness_pretty") or "").lower()
        remote = False if "no remote" in rp else (True if "remote" in rp else None)
        out.append(make_posting(company, "polymer", slug, jid, j.get("title"), j.get("display_location") or "",
                                url, parse_ts(j.get("published_at")), remote, body))
    _note_skipped(out, label, no_id, li)
    return out


FETCHERS = {
    "bamboohr": from_bamboohr, "rippling": from_rippling, "gem": from_gem,
    "recruitee": from_recruitee, "breezy": from_breezy, "pinpoint": from_pinpoint,
    "polymer": from_polymer,
}


def count_jobs(ats, slug, deadline=None):
    """Job count for discovery (one request)."""
    if ats == "gem":
        return len(_rows(_gem_list(slug, deadline=deadline), None, f"gem {slug}"))
    if ats == "recruitee":
        return len(_rows(_recruitee_list(slug, deadline=deadline), "offers", f"recruitee {slug}"))
    if ats == "breezy":
        return len(_rows(_breezy_list(slug, deadline=deadline), None, f"breezy {slug}"))
    if ats == "pinpoint":
        return len(_rows(_pinpoint_list(slug, deadline=deadline), "data", f"pinpoint {slug}"))
    if ats == "polymer":
        d = _polymer_page(slug, 1, deadline=deadline)
        count = d["meta"].get("count")
        if not isinstance(count, int) or isinstance(count, bool):
            raise ValueError(f"polymer {slug}: meta.count is not a number")
        return count
    if ats == "bamboohr":
        d = get_json_here(f"https://{slug}.bamboohr.com/careers/list", deadline=deadline)
        return len(_rows(d, "result", f"bamboohr {slug}"))
    if ats == "rippling":
        d = _get_json(f"https://api.rippling.com/platform/api/ats/v1/board/{slug}/jobs", deadline=deadline)
        return len(_rows(d, None, f"rippling {slug}"))
    raise ValueError(f"unknown ats '{ats}'")


def identity(url):
    """(ats, board, ext_id) for a public job URL on any of these seven boards, else None."""
    try:
        u = urllib.parse.urlsplit((url or "").strip())
    except ValueError:
        return None
    host = (u.hostname or "").lower()
    segs = [x for x in u.path.split("/") if x]
    q = urllib.parse.parse_qs(u.query)

    def sub(suffix):
        if host.endswith(suffix) and host.count(".") == suffix.count("."):
            s = host[: -len(suffix)]
            return s if s and s not in ("www", "api", "app") else None
        return None

    if host == "jobs.gem.com" and len(segs) >= 2:
        return ("gem", segs[0], segs[1])
    if host == "jobs.polymer.co" and len(segs) >= 2 and segs[1].isdigit():
        return ("polymer", segs[0], segs[1])
    s = sub(".bamboohr.com")
    if s:
        jid = segs[1] if len(segs) >= 2 and segs[0] == "careers" else (q.get("id") or [""])[0]
        if str(jid).isdigit():
            return ("bamboohr", s, str(jid))
    if host == "ats.rippling.com":
        if segs and _LOCALE.match(segs[0]) and len(segs) >= 4:
            segs = segs[1:]
        if len(segs) >= 3 and segs[1] == "jobs" and re.fullmatch(_UUID, segs[2]):
            return ("rippling", segs[0], segs[2])
    s = sub(".recruitee.com")
    if s and len(segs) >= 2 and segs[0] == "o":
        return ("recruitee", s, segs[1])
    s = sub(".breezy.hr")
    if s and len(segs) >= 2 and segs[0] == "p":
        m = re.match(r"([0-9a-f]{12})(?:-|$)", segs[1], re.I)
        if m:
            return ("breezy", s, m.group(1).lower())
    s = sub(".pinpointhq.com")
    if s:
        if segs and _LOCALE.match(segs[0]):
            segs = segs[1:]
        if len(segs) >= 2 and segs[0] == "postings" and re.fullmatch(_UUID, segs[1]):
            return ("pinpoint", s, segs[1].lower())
    return None


def _selftest():
    import io
    from unittest import mock

    # BambooHR: 302 redirect rejected
    def stub_302(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 302, "Found", {}, io.BytesIO(b""))

    try:
        get_json_here("https://missingco.bamboohr.com/careers/list", opener=stub_302)
        raise AssertionError("BambooHR 302 must raise")
    except urllib.error.HTTPError as e:
        assert e.code == 302

    # HTML 200 rejected
    class _HtmlResp:
        headers = {"Content-Type": "text/html"}
        def geturl(self): return "https://www.bamboohr.com/"
        def read(self): return b"<html>hi</html>"
        def __enter__(self): return self
        def __exit__(self, *a): pass

    try:
        get_json_here("https://missingco.bamboohr.com/careers/list", opener=lambda r, timeout=None: _HtmlResp())
        raise AssertionError("non-JSON must raise")
    except ValueError:
        pass

    calls = []
    uid1 = "0b1c2d3e-0000-4000-8000-000000000001"
    routes = {
        "api.gem.com/job_board/v0/acme/job_posts/": [
            {"id": "gem-1", "title": "Registered Nurse", "location": {"name": "Denver, CO"},
             "location_type": "onsite", "first_published_at": "2026-10-01T12:00:00Z",
             "content_plain": "Patient care role."},
            {"id": "gem-li", "title": "LinkedIn Trap", "absolute_url": "https://www.linkedin.com/jobs/1"},
        ],
        "acme.recruitee.com/api/offers/": {
            "offers": [{"slug": "staff-accountant-1", "title": "Staff Accountant", "location": "Austin, TX",
                        "remote": True, "published_at": "2026-10-02 09:30:00 UTC",
                        "description": "<p>Month-end close.</p>"}]},
        "acme.breezy.hr/json": [
            {"id": "0a1b2c3d4e5f", "name": "Electrician", "locations": [{"name": "Tulsa, OK", "is_remote": False}],
             "published_date": "2026-10-03T10:00:00Z"}],
        "acme.pinpointhq.com/postings.json": {
            "data": [{"id": 7, "title": "Dispatcher", "path": f"/en/postings/{uid1}",
                      "location": {"name": "Reno, NV"}, "workplace_type": "remote",
                      "description": "<p>Route scheduling.</p>"}]},
        "api.polymer.co/v1/hire/organizations/acme/jobs?page=1": {
            "items": [{"job_id": 101, "title": "Registered Nurse", "display_location": "Remote",
                       "remoteness_pretty": "Remote", "published_at": "2026-10-04T00:00:00Z"}],
            "meta": {"is_last": False, "count": 2}},
        "api.polymer.co/v1/hire/organizations/acme/jobs?page=2": {
            "items": [{"job_id": 102, "title": "Sales Associate", "display_location": "Boise, ID",
                       "remoteness_pretty": "No Remote", "published_at": "2026-10-04T00:00:00Z"}],
            "meta": {"is_last": True, "count": 2}},
        "api.polymer.co/v1/hire/organizations/acme/jobs/101": {"description": "<p>Hospital unit.</p>"},
        "api.rippling.com/platform/api/ats/v1/board/acme/jobs": [
            {"uuid": uid1, "name": "Warehouse Supervisor", "workLocation": {"label": "Denver, CO"}},
            {"uuid": uid1, "name": "Warehouse Supervisor", "workLocation": {"label": "Phoenix, AZ"}},
        ],
        f"api.rippling.com/platform/api/ats/v1/board/acme/jobs/{uid1}": {
            "createdOn": "2026-10-05T08:00:00Z", "description": {"role": "<p>Lead shift.</p>", "company": "Logistics."}},
    }

    def stub_get(url, timeout=FETCH_TIMEOUT, deadline=None):
        calls.append(url)
        for k, v in routes.items():
            if url.endswith(k):
                return v
        raise AssertionError(f"unexpected URL {url}")

    F = {"include_titles": ["registered nurse", "warehouse supervisor"]}
    with mock.patch(__name__ + "._get_json", stub_get):
        g = from_gem("Acme", "acme")
        assert len(g) == 1 and g[0]["ext_id"] == "gem-1" and any("LinkedIn" in x for x in g.partial), g
        rc = from_recruitee("Acme", "acme")
        assert rc[0]["posted_at"].year == 2026 and rc[0]["ext_id"] == "staff-accountant-1", rc
        br = from_breezy("Acme", "acme")
        assert br[0]["description"] == "" and br[0]["remote"] is False, br
        pp = from_pinpoint("Acme", "acme")
        assert pp[0]["posted_at"] is None and pp[0]["ext_id"] == uid1 and pp[0]["remote"] is True, pp
        calls.clear()
        pl = from_polymer("Acme", "acme", F)
        assert len(pl) == 2 and pl[0]["description"] == "Hospital unit." and pl[1]["description"] == ""
        assert not any(c.endswith("/102") for c in calls), calls
        rp = from_rippling("Acme", "acme", F)
        assert len(rp) == 1 and rp[0]["location"] == "Denver, CO, Phoenix, AZ"
        assert "Lead shift." in rp[0]["description"], rp

    # Polymer partial when page limit reached
    def stub_many(url, timeout=FETCH_TIMEOUT, deadline=None):
        return {"items": [{"job_id": 1, "title": "Cashier"}], "meta": {"is_last": False, "count": 99}}
    with mock.patch(__name__ + "._get_json", stub_many):
        pm = from_polymer("Acme", "acme", F)
        assert pm.partial and "read 50 of 99" in pm.partial[0], pm.partial

    # identity() for all 7 families
    assert identity("https://jobs.gem.com/acme/gem-1") == ("gem", "acme", "gem-1")
    assert identity("https://acme.recruitee.com/o/staff-accountant-1") == ("recruitee", "acme", "staff-accountant-1")
    assert identity("https://acme.breezy.hr/p/0a1b2c3d4e5f-electrician") == ("breezy", "acme", "0a1b2c3d4e5f")
    assert identity("https://acme.breezy.hr/p/0A1B2C3D4E5F-electrician") == ("breezy", "acme", "0a1b2c3d4e5f")
    assert identity(f"https://acme.pinpointhq.com/en/postings/{uid1}") == ("pinpoint", "acme", uid1)
    assert identity("https://jobs.polymer.co/acme/101") == ("polymer", "acme", "101")
    assert identity("https://acme.bamboohr.com/careers/42") == ("bamboohr", "acme", "42")
    assert identity(f"https://ats.rippling.com/acme/jobs/{uid1}") == ("rippling", "acme", uid1)
    assert identity("https://careers.acme.example/o/accountant") is None
    assert identity("https://www.linkedin.com/jobs/view/123") is None
    print("ats_more.py selftest: OK")
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv[1:]:
        sys.exit(_selftest())
    print(__doc__.strip())
