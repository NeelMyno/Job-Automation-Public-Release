#!/usr/bin/env python3
"""
HN "Who's Hiring" collector.

The monthly "Ask HN: Who is hiring?" thread is a high-signal, FREE source for roles that never
reach an ATS board, especially early-stage/founding roles. This module finds the LATEST official
thread and turns each top-level comment into one candidate posting, in the SAME record shape the
ATS fetchers in crawl.py return, so crawl.py can run them through the identical filters.yaml gates
(title, reject patterns, US-location, freshness).

Source: the free Algolia Hacker News Search API (https://hn.algolia.com/api). $0, no key,
no login, no scraping: the same public JSON the HN site itself reads.

HONEST BY CONSTRUCTION (mirrors crawl.py): this module only SELECTS real comments and copies
their real fields. It never invents a company, role, or location. HN comments are freeform, so
a field that isn't cleanly present is returned empty (crawl.py renders that as an em-dash),
never guessed. It filters CONSERVATIVELY: a comment is kept only if a title from your own
`include_titles` list appears in its header (the role line), not merely because a related word
shows up somewhere in the body.

Standalone module: no import of crawl.py (avoids a cycle). It reuses crawl.py's *vocabulary*
by taking the loaded filters `F` as an argument (include_titles, us_markers, location_block),
so all title/geography knowledge stays in the one place, filters.yaml.
"""
import json, re, html, urllib.parse, urllib.request, urllib.error
from http_util import read_url, UA, OutOfTime  # sibling module: gzip + retry on a cut-off read
import titles as title_rule  # sibling module: shared title matching
import locations  # sibling module: whole-word place matching, shared with crawl.py
from datetime import datetime, timedelta, timezone

ALGOLIA = "https://hn.algolia.com/api/v1"
HN_ITEM = "https://news.ycombinator.com/item?id={}"
THREAD_LEAD_DAYS = 31  # a thread posted up to a month before the window can hold comments inside it
BLOCKED_HOSTS = ("linkedin.com", "lnkd.in", "licdn.com")

# Header delimiters seen in real Who's-Hiring posts: pipes, bullets, and SPACED dashes
# (em/en/hyphen). Spaced-only for the hyphen so intra-word hyphens survive ("Full-Stack",
# "on-site", "Top-of-Funnel", "150-250k").
_DELIM = re.compile(r"\s*[|•·]\s*|\s+[\u2014\u2013]\s+|\s+-\s+")
_HREF = re.compile(r'href="([^"]+)"')
_REMOTE = re.compile(r"\bremote\b", re.I)
_ONSITE = re.compile(r"\b(on-?site|in-?person)\b", re.I)
_LOC_HINT = re.compile(r"\b(remote|on-?site|hybrid|anywhere|distributed|wfh|in-?person)\b", re.I)
_CITY_ST = re.compile(r",\s*[a-z]{2,}\.?\s*$", re.I)          # "..., WA" / "..., UK"
_CO_SUFFIX = {"inc", "inc.", "llc", "ltd", "co", "co.", "corp", "corp.",
              "gmbh", "srl", "bv", "plc", "ag", "sa", "oy", "ab"}


def _blocked(url):
    host = (urllib.parse.urlsplit(url or "").hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in BLOCKED_HOSTS)


def _get(url, timeout=45, deadline=None):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    return json.loads(read_url(req, timeout, deadline=deadline, retry_429=True, retry_5xx=True))


def _clean(s):
    """Strip HTML tags, unescape entities, collapse whitespace."""
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", s)
    return html.unescape(re.sub(r"\s+", " ", s)).strip()


def _parse_ts(v):
    """ISO-8601 (with or without fractional seconds / Z) -> tz-aware UTC datetime, or None."""
    if not v:
        return None
    s = str(v).replace("Z", "+00:00")
    s_norm = re.sub(r"\.(\d+)", lambda m: "." + (m.group(1) + "000000")[:6], s, count=1)
    for cand in (s_norm, re.sub(r"\.\d+", "", s)):
        try:
            d = datetime.fromisoformat(cand)
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except Exception:
            continue
    return None


def _is_hiring_title(title):
    tl = (title or "").lower()
    return "who is hiring" in tl and "wants to be hired" not in tl and "freelanc" not in tl


def find_threads(since, deadline=None):
    """Every official 'Ask HN: Who is hiring?' story created at or after `since` (aware datetime),
    newest first, as [{id,title,created_at}]. Requires author 'whoishiring' first, falling back to
    title matching if that account ever stops matching."""
    q = "query=%22Ask%20HN%3A%20Who%20is%20hiring%3F%22&hitsPerPage=50"
    stamp = int(since.timestamp())
    out = []
    for tags in ("story,author_whoishiring", "story"):
        d = _get(f"{ALGOLIA}/search_by_date?{q}&tags={tags}&numericFilters=created_at_i%3E%3D{stamp}",
                 deadline=deadline)
        for h in d.get("hits", []):
            created = _parse_ts(h.get("created_at"))
            if not _is_hiring_title(h.get("title")) or created is None or created < since:
                continue
            out.append(dict(id=str(h.get("objectID")), title=h.get("title"), created_at=h.get("created_at")))
        if out:
            break
    seen, uniq = set(), []
    for t in out:
        if t["id"] not in seen:
            seen.add(t["id"])
            uniq.append(t)
    return uniq


def find_latest_thread(deadline=None):
    """Newest official 'Ask HN: Who is hiring?' story. Returns {id,title,created_at} or None.
    Requires author 'whoishiring' (the account that posts the monthly thread) so we never pick
    a sibling 'Who wants to be hired?' / 'freelancer' thread by another user."""
    d = _get(f"{ALGOLIA}/search_by_date?query=%22Ask%20HN%3A%20Who%20is%20hiring%3F%22"
             f"&tags=story&hitsPerPage=20", deadline=deadline)
    hits = d.get("hits", [])  # search_by_date returns newest-first

    for h in hits:
        if h.get("author") == "whoishiring" and _is_hiring_title(h.get("title")):
            return dict(id=str(h.get("objectID")), title=h.get("title"), created_at=h.get("created_at"))
    for h in hits:   # fallback: title matches even if the author account was renamed
        if _is_hiring_title(h.get("title")):
            return dict(id=str(h.get("objectID")), title=h.get("title"), created_at=h.get("created_at"))
    return None


def fetch_top_level(story_id, deadline=None):
    """Top-level comments of the thread, normalized to {id,author,text,created_at}.
    Primary: the items endpoint (its `children` ARE the top-level comments).
    Fallback: the comment search endpoint, filtered to comments whose parent is the story."""
    try:
        d = _get(f"{ALGOLIA}/items/{story_id}", timeout=60, deadline=deadline)
        out = [dict(id=k.get("id"), author=k.get("author"), text=k.get("text"),
                    created_at=k.get("created_at"))
               for k in (d.get("children") or []) if k.get("text")]
        if out:
            return out
    except OutOfTime:
        raise
    except Exception:
        pass  # the search endpoint below holds the same comments
    out, page = [], 0
    while True:
        d = _get(f"{ALGOLIA}/search?tags=comment,story_{story_id}&hitsPerPage=1000&page={page}",
                 deadline=deadline)
        hits = d.get("hits", [])
        for h in hits:
            if str(h.get("parent_id")) == str(story_id) and h.get("comment_text"):
                out.append(dict(id=h.get("objectID"), author=h.get("author"),
                                text=h.get("comment_text"), created_at=h.get("created_at")))
        if not hits or page >= d.get("nbPages", 1) - 1:
            break
        page += 1
    return out


def _split_tokens(header):
    return [t.strip() for t in _DELIM.split(header) if t.strip()]


def _title_re(term):
    # word-boundary match, tolerating a trailing plural 's' ("nurses", "engineers"), so
    # "electrical engineer" matches "electrical engineers" but NOT "electrical engineering".
    return re.compile(r"(?<![a-z0-9])" + re.escape(term) + r"s?(?![a-z0-9])", re.I)


# A role token is a short noun phrase ("Senior Data Analyst", "Data Analyst at Acme"). A header
# token that reads as a sentence ("we are looking for candidates that are excited ...") is prose
# that happens to contain a title word, never a job title.
_SENTENCE_START = re.compile(r"^(we|we're|were|our|i|i'm|you|you'll|your|if|join|looking|come|"
                             r"are|is|this|that|they|it's|there|help|want|do)\b", re.I)
_SENTENCE_WORD = re.compile(r"\b(we|we're|our|you|your|are|is|looking for|that|who|which|excited|"
                            r"passionate|want|will)\b", re.I)
TITLE_MAX_WORDS = 10
TITLE_MAX_CHARS = 80


_SHORT_FORM = re.compile(r"(?:\b[A-Za-z]\.|\b(?:st|ft|mt|jr|sr|dr|mr|mrs|ms|asst|assoc|mgr|dept|no|inc|co|corp|ltd|eng)\.)$", re.I)


def sentence_like(token):
    """True when a header token reads as a sentence rather than a job title."""
    t = (token or "").strip()
    words = t.split()
    if len(words) > TITLE_MAX_WORDS or len(t) > TITLE_MAX_CHARS:
        return True
    if t.endswith(("...", "\u2026", "!", "?")) or re.search(r"[!?]\s+\S", t):
        return True
    # a period ends a sentence, except after a short form: "St. Louis", "Jr. Analyst", "B.S.N. required"
    if any(not _SHORT_FORM.search(t[:m.start() + 1]) for m in re.finditer(r"\.\s+\S", t)):
        return True
    if _SENTENCE_START.search(t):
        return True
    return len(_SENTENCE_WORD.findall(t)) >= 2


def _match_title(header, tokens, F):
    """Does the header announce a role you want? Returns (matched_term, role_token) or (None,None).
    Matches against the header tokens (where the role lives), word-boundary, so a company whose
    name happens to contain one of your title terms, or a body that merely mentions the word once,
    does NOT trigger a match. A token that reads as a sentence is never taken as the role, and a
    header whose only match is inside a sentence is dropped (conservative: no clean title, no row)."""
    for it in F.get("include_titles", []):
        rx = _title_re(it)
        if rx.search(header):
            role_token = next((t for t in tokens if rx.search(t) and not sentence_like(t)), None)
            if role_token:
                return it, role_token
    for t in tokens:
        if title_rule.match_with_regex((), F.get("include_title_regex"), t) and not sentence_like(t):
            return "regex", t
    return None, None


def _looks_location(token, F):
    tl = token.lower()
    if _LOC_HINT.search(tl) or _CITY_ST.search(tl) or locations.us_hit(tl, F):
        return True
    places = tuple(F.get("us_markers") or []) + tuple(F.get("location_block") or [])
    rx = locations._block_re(places)  # whole words, so "us" never hits "Business"
    return bool(rx and rx.search(tl))


def _is_city_state(token):
    """'Blaine, WA' / 'Austin, TX' style, used to detect a location sitting in slot 0 (so the
    company is the next token), while NOT mistaking 'Foo, Inc.' for a location."""
    t = token.strip()
    if "," not in t:
        return False
    tail = t.rsplit(",", 1)[1].strip().lower()
    if tail in _CO_SUFFIX:
        return False
    return bool(re.fullmatch(r"[a-z]{2,}\.?", tail)) and len(tail) <= 24


def _company_and_location(tokens, role_token, F):
    """Best-effort, honest company + location from the header tokens. Returns ("" , "") shapes
    that crawl.py renders as em-dashes when a field can't be determined, never a guess."""
    if not tokens:
        return "", ""
    company = ""
    role_is_first = bool(role_token) and tokens and role_token == tokens[0]
    if role_is_first:
        # "Night Shift Nurse at Acme Clinic | Remote": pull the company after 'at'/'@' if present,
        # else the next non-location token; otherwise leave unknown (don't call the role a company).
        m = re.search(r"\b(?:at|@)\s+(.+)$", tokens[0], re.I)
        if m:
            company = m.group(1).strip()
        elif len(tokens) > 1 and not _looks_location(tokens[1], F):
            company = tokens[1]
    else:
        first = tokens[0]
        if _is_city_state(first) and len(tokens) > 1:
            company = tokens[1]        # location was in slot 0 (the "Dayton, OH | Globex" case)
        else:
            company = first
    # location: header tokens that read as a place, minus whatever we used as company/role
    used = {company, role_token}
    locs, seen = [], set()
    for t in tokens:
        if t in used or t in seen:
            continue
        if _looks_location(t, F):
            locs.append(t)
            seen.add(t)
    return company, "; ".join(locs)


def _first_apply_url(raw_text):
    for m in _HREF.finditer(raw_text):
        u = html.unescape(m.group(1))
        if "news.ycombinator.com" not in u:
            return u
    return None


def parse_comment(c, F):
    """One top-level comment -> a normalized posting dict (same shape crawl.py's ATS fetchers
    emit, plus `source`/`id`), or None if it does not clearly announce a role from your list."""
    raw = c.get("text") or ""
    if not raw.strip():
        return None
    header = _clean(re.split(r"<p>", raw, maxsplit=1)[0])   # first paragraph = the posting header
    if not header:
        return None
    tokens = _split_tokens(header)
    matched, role_token = _match_title(header, tokens, F)
    if not matched:                                        # conservative: no title match -> drop
        return None
    company, location = _company_and_location(tokens, role_token, F)
    cid = c.get("id")
    url = _first_apply_url(raw) or HN_ITEM.format(cid)
    if _blocked(url):
        return None
    remote = True if _REMOTE.search(header) else (False if _ONSITE.search(header) else None)
    return dict(
        company=company,                                   # "" -> crawl.py shows "n/a"
        title=role_token or matched,                       # the role line, for display + the gate
        location=location,                                 # "" -> unknown -> location gate keeps it
        url=url,
        posted_at=_parse_ts(c.get("created_at")),          # when THIS posting went up in the thread
        posted_approx=False,
        remote=remote,
        description=_clean(raw),                            # full comment -> reject-pattern scan
        source="hn",
        ats="hn",
        board="whoishiring",
        ext_id=str(cid),
        id=f"hn-{cid}",
    )


def collect(F, thread=None, since=None, threads=None, deadline=None):
    """Collect matching comments from the latest thread (when `since` and `threads` are omitted)
    or from every official thread inside `since - THREAD_LEAD_DAYS` (multi-thread window).
    Returns (postings, meta). `meta` carries thread provenance for the crawl JSON output.
    Never raises for an empty/absent thread: returns ([], meta) so the ATS crawl is unaffected."""
    if threads is not None:
        ths = list(threads)
    elif thread is not None:
        ths = [thread]
    elif since is not None:
        ths = find_threads(since - timedelta(days=THREAD_LEAD_DAYS), deadline=deadline)
    else:
        latest = find_latest_thread(deadline=deadline)
        ths = [latest] if latest else []
    meta = dict(thread_id=None, thread_title=None, thread_url=None, threads=[],
                raw_comments=0, matched_postings=0)
    if not ths:
        return [], meta
    postings, seen = [], set()
    for th in ths:
        comments = fetch_top_level(th["id"], deadline=deadline)
        kept = 0
        for c in comments:
            try:
                j = parse_comment(c, F)
            except Exception:
                j = None
            if j and since is not None and j["posted_at"] is not None and j["posted_at"] < since:
                j = None
            if j and j["ext_id"] not in seen:
                seen.add(j["ext_id"])
                postings.append(j)
                kept += 1
        meta["threads"].append(dict(id=th["id"], title=th.get("title"), url=HN_ITEM.format(th["id"]),
                                    comments=len(comments), matched_postings=kept))
        meta["raw_comments"] += len(comments)
    meta.update(thread_id=",".join(t["id"] for t in meta["threads"]) or None,
                thread_title=ths[0].get("title"),
                thread_url=HN_ITEM.format(ths[0]["id"]),
                matched_postings=len(postings))
    return postings, meta


if __name__ == "__main__":   # quick manual probe: python3 hn.py  (uses this dir's filters.yaml)
    import yaml
    from pathlib import Path
    F = yaml.safe_load((Path(__file__).resolve().parent / "filters.yaml").read_text())
    postings, meta = collect(F)
    print(json.dumps(dict(meta=meta,
                          sample=[{k: v for k, v in p.items() if k != "description"}
                                  for p in postings[:12]]), indent=2, default=str))
