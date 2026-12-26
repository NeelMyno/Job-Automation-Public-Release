#!/usr/bin/env python3
"""Readers for multi-tenant enterprise career portals: Eightfold, Oracle Recruiting Cloud, and Phenom.

These portals are supported ONLY through explicit `discover.py --urls` entries (or manual rows in
boards.yaml), never guessed by `--company` or harvested by `--sweep`. Every search uses the user's
own `filters.yaml` `include_titles` as search terms (never hardcoded role words).

ats -> slug format:
  eightfold  "<host>|<domain>" (or "...|pcsx" / "...|legacy")
  oracle     "<host>|<siteNumber>"
  phenom     "<host>" (en_us / us) or "<host>|<locale>|<country>"

HONESTY: only real fields are copied; a field the source does not give stays "" or None. LinkedIn
URLs are skipped. Stdlib only.

Run:  python3 enterprise.py --selftest
"""
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import ats_more
import http_util

MAX_PER_TERM = 5000
EIGHTFOLD_MAX_PER_TERM = 2000
EIGHTFOLD_PAGE = 10
ORACLE_PAGE = 200
PHENOM_PAGE = 100
EMPTY_RETRY_S = 3.0


class Unavailable(RuntimeError):
    """The portal answered with an unreadable body twice: transient failure, not a missing board."""


def _get_json(url, timeout=25, deadline=None):
    req = urllib.request.Request(url, headers={"User-Agent": http_util.UA, "Accept": "application/json"})
    return json.loads(http_util.read_url(req, timeout=timeout, deadline=deadline, retry_429=True, retry_5xx=True))


def _post_json(url, body, timeout=25, deadline=None):
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={
        "User-Agent": http_util.UA, "Accept": "application/json", "Content-Type": "application/json"})
    return json.loads(http_util.read_url(req, timeout=timeout, deadline=deadline, retry_429=True, retry_5xx=True))


def _add(out, seen, p):
    if not p["ext_id"] or p["ext_id"] in seen or ats_more._blocked(p["url"]):
        return
    seen.add(p["ext_id"])
    out.append(p)


def _epoch_s(v):
    try:
        return datetime.fromtimestamp(int(v), tz=timezone.utc) if v not in (None, "", 0) else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _retry_unreadable(fn, sleep=time.sleep, deadline=None):
    """Retry once when a portal answers with an empty or non-JSON body; raise Unavailable on repeat."""
    try:
        return fn()
    except ValueError:
        if deadline is not None and time.monotonic() + EMPTY_RETRY_S >= deadline:
            raise http_util.OutOfTime("no time left to ask again")
        sleep(EMPTY_RETRY_S)
        try:
            return fn()
        except ValueError as e:
            raise Unavailable(f"unreadable twice: {e}"[:200]) from e


def _obj(d, what):
    if not isinstance(d, dict):
        raise ValueError(f"{what}: not a JSON object")
    return d


def _split(slug, n_min, n_max, ats):
    parts = [p.strip() for p in (slug or "").split("|")]
    if not (n_min <= len(parts) <= n_max) or not all(parts):
        raise ValueError(f"{ats} slug '{slug}' is not in the documented format")
    return parts


def _terms_for(F):
    return [str(t).strip() for t in ((F or {}).get("include_titles") or []) if str(t).strip()]


def _read_term(fetch, page_size, label, out, cap=None, F=None, title=None):
    items, offset, total = [], 0, None
    cap = MAX_PER_TERM if cap is None else cap
    while True:
        got, t = fetch(offset)
        if t is not None:
            total = t
        items.extend(got)
        offset += page_size
        if not got or (total is not None and offset >= total) or (total is None and len(got) < page_size):
            return items
        if (F is not None and title is not None and offset > page_size and len(got) >= page_size
                and not any(isinstance(x, dict) and ats_more.wanted(title(x), F) for x in got)):
            out.partial.append(f"relevance-stop: {label} read {offset} of "
                               f"{total if total is not None else 'unknown'} results")
            return items
        if offset >= cap:
            out.partial.append(f"{label}: read {offset} of {total if total is not None else 'unknown'} results")
            return items


def _fill_descriptions(out, F, detail, label):
    wanted = [p for p in out if ats_more.wanted(p["title"], F)]
    got = ats_more.fetch_details([p["ext_id"] for p in wanted], detail, out, label)
    for p in wanted:
        if got.get(p["ext_id"]):
            p["description"] = ats_more.strip_html(got[p["ext_id"]])


# Eightfold

def _ef_query(term):
    return f'"{term}"' if " " in term else term


def _ef_pcsx_page(host, domain, term, offset, deadline=None):
    q = urllib.parse.urlencode({"domain": domain, "query": _ef_query(term), "start": offset, "num": EIGHTFOLD_PAGE})
    d = _obj(_retry_unreadable(lambda: _get_json(f"https://{host}/api/pcsx/search?{q}", deadline=deadline), deadline=deadline),
             "eightfold pcsx")
    data = d.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("positions"), list):
        raise ValueError(f"eightfold pcsx {host}: no data.positions ({str(d)[:120]})")
    return data["positions"], data.get("count") if isinstance(data.get("count"), int) else None


def _ef_legacy_page(host, domain, term, offset, deadline=None):
    q = urllib.parse.urlencode({"domain": domain, "query": _ef_query(term), "start": offset, "num": EIGHTFOLD_PAGE})
    d = _obj(_retry_unreadable(lambda: _get_json(f"https://{host}/api/apply/v2/jobs?{q}", deadline=deadline), deadline=deadline),
             "eightfold legacy")
    if not isinstance(d.get("positions"), list):
        raise ValueError(f"eightfold legacy {host}: no positions ({str(d)[:120]})")
    return d["positions"], d.get("count") if isinstance(d.get("count"), int) else None


def _ef_path(host, domain, pinned, probe_term="", deadline=None):
    if pinned:
        if pinned not in ("pcsx", "legacy"):
            raise ValueError(f"eightfold path must be pcsx or legacy, got '{pinned}'")
        return pinned
    try:
        _ef_pcsx_page(host, domain, probe_term, 0, deadline=deadline)
        return "pcsx"
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 404):
            return "legacy"
        raise


def _ef_remote(option, loc):
    return True if (option or "").lower() == "remote" or "remote" in (loc or "").lower() else None


def from_eightfold(company, slug, F=None, terms=None, deadline=None):
    parts = _split(slug, 2, 3, "eightfold")
    host, domain = parts[0], parts[1]
    search_terms = list(terms) if terms is not None else _terms_for(F)
    if not search_terms:
        return ats_more.Postings()
    path = _ef_path(host, domain, parts[2] if len(parts) == 3 else None, search_terms[0], deadline=deadline)
    page = _ef_pcsx_page if path == "pcsx" else _ef_legacy_page
    out, seen = ats_more.Postings(), set()
    for term in search_terms:
        rows = _read_term(lambda o: page(host, domain, term, o, deadline=deadline), EIGHTFOLD_PAGE,
                          f"eightfold '{term}'", out, cap=EIGHTFOLD_MAX_PER_TERM, F=F,
                          title=lambda j: j.get("name") or j.get("posting_name"))
        for j in rows:
            if not isinstance(j, dict) or j.get("id") in (None, ""):
                continue
            jid = str(j["id"])
            locs = ", ".join(x for x in (j.get("locations") or []) if isinstance(x, str)) or (j.get("location") or "")
            url = f"https://{host}/careers/job/{jid}?domain={domain}"
            if path == "pcsx":
                posted, option = _epoch_s(j.get("postedTs")), j.get("workLocationOption")
            else:
                posted, option = _epoch_s(j.get("t_create")), j.get("work_location_option")
            _add(out, seen, ats_more.make_posting(company, "eightfold", slug, jid,
                                                  j.get("name") or j.get("posting_name"), locs, url,
                                                  posted, _ef_remote(option, locs), ""))

    def detail(jid):
        if path == "pcsx":
            q = urllib.parse.urlencode({"position_id": jid, "domain": domain, "hl": "en"})
            d = _retry_unreadable(lambda: _get_json(f"https://{host}/api/pcsx/position_details?{q}", deadline=deadline), deadline=deadline)
            return ((d or {}).get("data") or {}).get("jobDescription") if isinstance(d, dict) else None
        d = _retry_unreadable(lambda: _get_json(
            f"https://{host}/api/apply/v2/jobs/{jid}?{urllib.parse.urlencode({'domain': domain})}", deadline=deadline), deadline=deadline)
        return d.get("job_description") if isinstance(d, dict) else None

    _fill_descriptions(out, F, detail, "eightfold")
    return out


# Oracle Recruiting Cloud

def _oracle_api(host):
    return f"https://{host}/hcmRestApi/resources/latest"


def _oracle_page(host, site, term, offset, limit=ORACLE_PAGE, deadline=None):
    finder = (f"findReqs;siteNumber={site},keyword={urllib.parse.quote(term)},limit={limit},offset={offset}")
    d = _obj(_get_json(f"{_oracle_api(host)}/recruitingCEJobRequisitions?onlyData=true"
                       f"&expand=requisitionList.secondaryLocations&finder={finder}", deadline=deadline), "oracle")
    items = d.get("items")
    if not isinstance(items, list) or not items or not isinstance(items[0], dict) \
            or not isinstance(items[0].get("requisitionList"), list):
        raise ValueError(f"oracle {host}: no items[0].requisitionList")
    t = items[0].get("TotalJobsCount")
    return items[0]["requisitionList"], t if isinstance(t, int) else None


def from_oracle(company, slug, F=None, terms=None, deadline=None):
    host, site = _split(slug, 2, 2, "oracle")
    search_terms = list(terms) if terms is not None else _terms_for(F)
    if not search_terms:
        return ats_more.Postings()
    out, seen = ats_more.Postings(), set()
    for term in search_terms:
        rows = _read_term(lambda o: _oracle_page(host, site, term, o, deadline=deadline), ORACLE_PAGE,
                          f"oracle '{term}'", out, F=F, title=lambda r: r.get("Title"))
        for r in rows:
            if not isinstance(r, dict) or r.get("Id") in (None, ""):
                continue
            secs = [s.get("Name") for s in (r.get("secondaryLocations") or []) if isinstance(s, dict)]
            wp = f"{r.get('WorkplaceType') or ''} {r.get('WorkplaceTypeCode') or ''}".lower()
            _add(out, seen, ats_more.make_posting(
                company, "oracle", slug, r["Id"], r.get("Title"), ats_more._join(r.get("PrimaryLocation"), *secs),
                f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{r['Id']}",
                ats_more.parse_ts(r.get("PostedDate")), True if "remote" in wp else None,
                ats_more.strip_html(r.get("ShortDescriptionStr") or "")))

    def detail(jid):
        d = _get_json(f"{_oracle_api(host)}/recruitingCEJobRequisitionDetails?expand=all&onlyData=true"
                      f"&finder=ById;Id=%22{urllib.parse.quote(jid)}%22,siteNumber={site}", deadline=deadline)
        items = d.get("items") if isinstance(d, dict) else None
        return items[0] if isinstance(items, list) and items and isinstance(items[0], dict) else None

    wanted = [p for p in out if ats_more.wanted(p["title"], F)]
    got = ats_more.fetch_details([p["ext_id"] for p in wanted], detail, out, "oracle")
    for p in wanted:
        it = got.get(p["ext_id"]) or {}
        body = " ".join(ats_more.strip_html(it.get(k) or "") for k in
                        ("ExternalDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr")).strip()
        if body:
            p["description"] = body
        start = ats_more.parse_ts(it.get("ExternalPostedStartDate"))
        if start is not None:
            p["posted_at"] = start
    return out


# Phenom

def _phenom_parts(slug):
    parts = _split(slug, 1, 3, "phenom")
    if len(parts) == 2:
        raise ValueError(f"phenom slug '{slug}' must be '<host>' or '<host>|<locale>|<country>'")
    return (parts[0], "en_us", "us") if len(parts) == 1 else (parts[0], parts[1].lower(), parts[2].lower())


def _phenom_body(locale, country, term, offset, size):
    return {"lang": locale, "deviceType": "desktop", "country": country, "pageName": "search-results",
            "ddoKey": "refineSearch", "from": offset, "jobs": True, "counts": True,
            "size": size, "siteType": "external", "keywords": term, "global": True, "selected_fields": {},
            "locationData": {}}


def _phenom_page(host, locale, country, term, offset, size=PHENOM_PAGE, deadline=None):
    d = _obj(_post_json(f"https://{host}/widgets", _phenom_body(locale, country, term, offset, size),
                        deadline=deadline), "phenom")
    rs = d.get("refineSearch")
    jobs = ((rs or {}).get("data") or {}).get("jobs") if isinstance(rs, dict) else None
    if not isinstance(jobs, list):
        raise ValueError(f"phenom {host}: no refineSearch.data.jobs")
    t = rs.get("totalHits")
    return jobs, t if isinstance(t, int) else None


def from_phenom(company, slug, F=None, terms=None, deadline=None):
    host, locale, country = _phenom_parts(slug)
    lang = locale.split("_")[0]
    search_terms = list(terms) if terms is not None else _terms_for(F)
    if not search_terms:
        return ats_more.Postings()
    out, seen = ats_more.Postings(), set()
    for term in search_terms:
        rows = _read_term(lambda o: _phenom_page(host, locale, country, term, o, deadline=deadline), PHENOM_PAGE,
                          f"phenom '{term}'", out, F=F, title=lambda j: j.get("title"))
        for j in rows:
            jid = j.get("jobId") or j.get("reqId") if isinstance(j, dict) else None
            if not jid:
                continue
            remote = j.get("remote")
            _add(out, seen, ats_more.make_posting(
                company, "phenom", slug, jid, j.get("title"), j.get("location") or j.get("cityStateCountry") or "",
                f"https://{host}/{country}/{lang}/job/{jid}", ats_more.parse_ts(j.get("postedDate")),
                True if isinstance(remote, str) and remote.lower() == "remote" else None,
                ats_more.strip_html(j.get("descriptionTeaser") or "")))

    def detail(jid):
        d = _post_json(f"https://{host}/widgets", {"lang": locale, "deviceType": "desktop", "country": country,
                                                   "pageName": "job", "ddoKey": "jobDetail", "jobId": jid},
                       deadline=deadline)
        job = (((d or {}).get("jobDetail") or {}).get("data") or {}).get("job") if isinstance(d, dict) else None
        return job.get("description") if isinstance(job, dict) else None

    _fill_descriptions(out, F, detail, "phenom")
    return out


FETCHERS = {"eightfold": from_eightfold, "oracle": from_oracle, "phenom": from_phenom}


def count_jobs(ats, slug, F=None, deadline=None):
    """Count matching openings using the user's first include_titles term (or an empty query)."""
    terms = _terms_for(F)
    probe_term = terms[0] if terms else ""
    if ats == "eightfold":
        parts = _split(slug, 2, 3, "eightfold")
        path = _ef_path(parts[0], parts[1], parts[2] if len(parts) == 3 else None, probe_term, deadline=deadline)
        page = _ef_pcsx_page if path == "pcsx" else _ef_legacy_page
        return page(parts[0], parts[1], probe_term, 0, deadline=deadline)[1] or 0
    if ats == "oracle":
        host, site = _split(slug, 2, 2, "oracle")
        return _oracle_page(host, site, probe_term, 0, limit=1, deadline=deadline)[1] or 0
    if ats == "phenom":
        host, locale, country = _phenom_parts(slug)
        return _phenom_page(host, locale, country, probe_term, 0, size=1, deadline=deadline)[1] or 0
    raise ValueError(f"unknown enterprise ats '{ats}'")


def identity(url):
    """(ats, board, ext_id) for Eightfold, Oracle Recruiting Cloud, or Phenom job URLs, else None."""
    try:
        u = urllib.parse.urlsplit((url or "").strip())
    except ValueError:
        return None
    host = (u.hostname or "").lower()
    segs = [s for s in u.path.split("/") if s]
    q = urllib.parse.parse_qs(u.query)
    if not host or ats_more._blocked(url):
        return None
    if len(segs) == 3 and segs[0] == "careers" and segs[1] == "job" and segs[2].isdigit():
        dom = (q.get("domain") or q.get("microsite") or [""])[0]
        return ("eightfold", f"{host}|{dom}", segs[2]) if dom else None
    if ".oraclecloud.com" in host and len(segs) >= 7 and segs[:2] == ["hcmUI", "CandidateExperience"] \
            and segs[3] == "sites" and segs[5] == "job":
        return ("oracle", f"{host}|{segs[4]}", segs[6])
    if len(segs) >= 4 and segs[2] == "job" and all(re.fullmatch(r"[a-z]{2,6}(?:[-_][a-z]{2})?", x, re.I) for x in segs[:2]):
        return ("phenom", host, segs[3])
    return None


def _selftest():
    from unittest import mock

    # _retry_unreadable raises Unavailable after two ValueErrors
    tries = [0]
    def always_bad():
        tries[0] += 1
        raise ValueError("Please try again later")
    try:
        _retry_unreadable(always_bad, sleep=lambda s: None)
        raise AssertionError("expected Unavailable")
    except Unavailable:
        assert tries[0] == 2
    # near the deadline there is no second try
    tries[0] = 0
    try:
        _retry_unreadable(always_bad, sleep=lambda s: None, deadline=time.monotonic())
        raise AssertionError("expected OutOfTime")
    except http_util.OutOfTime:
        assert tries[0] == 1
    assert identity("https://jobs.acme.example/ca/fr/job/R12/Nurse") == ("phenom", "jobs.acme.example", "R12")

    # Eightfold uses passed include_titles, never hardcoded role words
    seen_q = []
    def stub_get(url, timeout=25, deadline=None):
        seen_q.append(url)
        if "/api/pcsx/search" in url:
            return {"data": {"count": 1, "positions": [
                {"id": 9001001, "name": "Registered Nurse", "locations": ["Denver, CO"],
                 "workLocationOption": "onsite", "postedTs": 1760000000}]}}
        if "/api/pcsx/position_details" in url:
            return {"data": {"jobDescription": "<p>Acute care unit.</p>"}}
        if "/recruitingCEJobRequisitions" in url:
            return {"items": [{"TotalJobsCount": 1, "requisitionList": [
                {"Id": "REQ-1", "Title": "Registered Nurse", "PrimaryLocation": "Columbus, OH",
                 "WorkplaceType": "On-site", "PostedDate": "2026-10-01T00:00:00+00:00"}]}]}
        if "/recruitingCEJobRequisitionDetails" in url:
            return {"items": [{"ExternalDescriptionStr": "<p>Hospital nursing.</p>",
                               "ExternalPostedStartDate": "2026-10-02T00:00:00+00:00"}]}
        raise AssertionError(f"unexpected GET {url}")

    def stub_post(url, body, timeout=25, deadline=None):
        seen_q.append(body.get("keywords") or body.get("jobId"))
        if body.get("ddoKey") == "refineSearch":
            return {"refineSearch": {"totalHits": 1, "data": {"jobs": [
                {"jobId": "P-1", "title": "Registered Nurse", "location": "Boise, ID",
                 "postedDate": "2026-10-03T12:00:00+0000", "remote": "remote"}]}}}
        return {"jobDetail": {"data": {"job": {"description": "<p>Clinic role.</p>"}}}}

    F = {"include_titles": ["registered nurse"]}
    with mock.patch(__name__ + "._get_json", stub_get), mock.patch(__name__ + "._post_json", stub_post):
        ef = from_eightfold("Harbor Health", "jobs.harborhealth.example|harborhealth.example", F)
        assert len(ef) == 1 and ef[0]["description"] == "Acute care unit."
        assert any("registered+nurse" in u for u in seen_q), seen_q
        assert not any("designer" in u.lower() for u in seen_q), seen_q
        oc = from_oracle("Harbor Health", "hh.fa.oraclecloud.com|CX_100", F)
        assert len(oc) == 1 and oc[0]["description"] == "Hospital nursing." and oc[0]["posted_at"].day == 2
        ph = from_phenom("Harbor Health", "careers.harborhealth.example", F)
        assert len(ph) == 1 and ph[0]["remote"] is True and ph[0]["description"] == "Clinic role."

    # Empty include_titles makes no requests
    assert from_eightfold("Harbor Health", "h.example|h.example", {"include_titles": []}) == []

    # identity()
    assert identity("https://jobs.harbor.example/careers/job/9001001?domain=harbor.example") == (
        "eightfold", "jobs.harbor.example|harbor.example", "9001001")
    assert identity("https://hh.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_100/job/55") == (
        "oracle", "hh.fa.oraclecloud.com|CX_100", "55")
    assert identity("https://careers.harbor.example/us/en/job/P-1") == ("phenom", "careers.harbor.example", "P-1")
    assert identity("https://www.linkedin.com/us/en/job/123") is None
    print("enterprise.py selftest: OK")
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv[1:]:
        sys.exit(_selftest())
    print(__doc__.strip())
