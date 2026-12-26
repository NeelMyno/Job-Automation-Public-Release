#!/usr/bin/env python3
"""tracker_sync.py: keep tracker rows aligned with their dossiers and postings (pay, posted date,
folder link), and ensure one posting has one row.

    python3 scripts/tracker_sync.py                    # dry run: every change it would make
    python3 scripts/tracker_sync.py --write            # apply them to pipeline/tracker.html
    python3 scripts/tracker_sync.py --dossier <slug>   # only rows for that dossier
    python3 scripts/tracker_sync.py --fetch            # manual only: read live public Ashby/Greenhouse/Lever postings
    python3 scripts/tracker_sync.py --selftest

WHAT IT CHANGES (every other byte of the tracker stays)
  folder  an unlinked row whose posting id is exactly one dossier's own id (url line of its jd-*.md header)
  comp    an empty comp (null, "", dash, "not stated", "unknown"...) from the row's own JD; a non-empty comp
          is never changed, and one that disagrees with the JD is reported
  compK   the annual USD MIN in thousands (comp_parse.compk), whenever that yields a value and compK differs;
          a compK the text cannot back is reported, never cleared (except compK 0 with empty/non-annual text)
  posted  an empty or "unknown" posted from the JD header's exact date; an approximate one goes into notes as
          "posted (as recorded): ..."; a non-empty posted is never changed
  rows    duplicate rows for one posting id are reported; only the safe case is merged: an extra `lead` row
          with no folder, refs 0, and a default crawler `next` text, while another row has real history.

Exit codes: 0 = clean or wrote, 1 = error or no rows read, 3 = missing tracker or broken config.py.
"""
from __future__ import annotations

import argparse
import collections
import html as htmllib
import json
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

if __name__ == "__main__" and "--selftest" in sys.argv:
    import voice_check
    voice_check.selftest_in_sandbox(__file__)

import comp_parse as CP  # noqa: E402
import records as R  # noqa: E402

try:
    import config  # optional user knobs (scripts/config.py)
except Exception as _e:
    if not (isinstance(_e, ModuleNotFoundError) and _e.name == "config"):
        import traceback as _tb
        _line = _e.lineno if isinstance(_e, SyntaxError) else next(
            (f.lineno for f in reversed(_tb.extract_tb(_e.__traceback__)) if Path(f.filename).name == "config.py"), "?")
        _why = _e.msg if isinstance(_e, SyntaxError) else f"{type(_e).__name__}: {_e}"
        print(f"tracker_sync: not checked, scripts/config.py line {_line}: {_why}. Fix that line and run this again.")
        sys.exit(3)
    config = None  # type: ignore[assignment]

NO_TRACKER = "tracker_sync: no tracker yet: not checked (pipeline/tracker.html is missing)"
CACHE = REPO / ".claude" / "tmp" / "tracker-sync"

# Exact default `next` strings written by pipeline/job-crawler/crawl.py onto new `lead` rows.
DEFAULT_NEXT = frozenset({
    "Read the full JD, tailor, apply, then chase a referral.",
    "Apply anyway if your own work-authorization answer supports it. Check the form.",
    "Verify the post on the source, then apply. Then chase a referral.",
})

EMPTY_COMP = re.compile(
    r"^\s*(?:|\u2014|\u2013|-|n/?a|unknown|tbd|none|null|"
    r"not\s+(?:stated|published|printed|shown|listed)(?:\s+in\s+(?:the\s+)?(?:jd|posting))?)\s*\.?\s*$",
    re.I,
)
FETCH_STATUSES = frozenset({"lead", "active", "applied", "interview"})
STATUS_RANK = {"offer": 7, "interview": 6, "applied": 5, "rejected": 4, "ghosted": 4, "active": 3, "passed": 2, "lead": 1}
_YC = re.compile(r"ycombinator\.com/companies/[^/?#]+/jobs/[A-Za-z0-9-]+", re.I)
_URL_LABEL_OK = re.compile(r"url|source|apply|\bjd\b|\bjob\b|posting|link", re.I)
_URL_LABEL_BAD = re.compile(
    r"\bapi\b|raw|sibling|companion|media|image|fetch|other|related|staff\s+sibling|"
    r"referr|linkedin|glassdoor|levels|wellfound|archive|cache|screenshot",
    re.I,
)


def _today_str() -> str:
    """Today's date in the user's configured time zone (config.local_now()), else machine local zone."""
    try:
        return config.local_now().strftime("%Y-%m-%d")  # type: ignore[union-attr]
    except Exception:
        return datetime.now().astimezone().strftime("%Y-%m-%d")


# -- posting URL identities (inlined so tracker_sync has no feed_sync dependency) --
_GH = re.compile(r"(?:greenhouse\.io/[^/?#]+/jobs/|[?&]gh_jid=)(\d+)", re.I)
_ASHBY = re.compile(r"jobs\.ashbyhq\.com/[^/?#]+/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", re.I)
_LEVER = re.compile(r"jobs\.(?:eu\.)?lever\.co/[^/?#]+/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", re.I)
_SR = re.compile(r"jobs\.smartrecruiters\.com/[^/?#]+/(\d{6,})", re.I)
_WORKABLE = re.compile(r"apply\.workable\.com/([a-z0-9_-]+)/j/([a-z0-9]+)", re.I)
_BAMBOO = re.compile(r"//([a-z0-9-]+)\.bamboohr\.com/careers/(\d+)", re.I)
_RIPPLING = re.compile(r"ats\.rippling\.com/(?:[^/?#]+/)?[^/?#]+/jobs/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", re.I)
_WD = re.compile(r"//([a-z0-9-]+)\.wd\d+\.myworkdayjobs\.com/(?:[a-z]{2}-[a-z]{2}/)?[^?#]*/job/[^?#]*_([a-z0-9-]+)/?(?:[?#]|$)", re.I)
_BOARD_IDS = (
    (re.compile(r"//jobs\.gem\.com/([a-z0-9_-]+)/([a-z0-9_=-]+)/?(?:[?#]|$)", re.I), "gem"),
    (re.compile(r"//([a-z0-9-]+)\.breezy\.hr/p/([0-9a-f]{6,})(?=[-/?#]|$)", re.I), "breezy"),
    (re.compile(r"//jobs\.polymer\.co/([a-z0-9_-]+)/([a-z0-9_-]+)/?(?:[?#]|$)", re.I), "polymer"),
    (re.compile(r"//([a-z0-9-]+)\.pinpointhq\.com/(?:[a-z]{2}(?:-[a-z]{2})?/)?postings/"
                r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", re.I), "pinpoint"),
)
_AMAZON = re.compile(r"//(?:www\.)?amazon\.jobs/(?:[a-z]{2}(?:-[a-z]{2})?/)?jobs/(\d+)", re.I)
_URL = re.compile(r"https?://[^\s\"'<>)\]|`]+")


def norm_url(u: str) -> str:
    u = (u or "").strip()
    if not u:
        return ""
    p = urllib.parse.urlsplit(u)
    path = re.sub(r"/(application|apply)/?$", "", p.path, flags=re.I).rstrip("/")
    if p.netloc.lower().endswith(".myworkdayjobs.com"):
        path = re.sub(r"^/[a-z]{2}-[A-Z]{2}(?=/)", "", path)
    return urllib.parse.urlunsplit((p.scheme.lower() or "https", p.netloc.lower(), path, p.query, ""))


def identities(url: str) -> set:
    """Every identity a job URL carries: the board's own job id when the URL shows one, plus the normalized URL."""
    out = set()
    for rx, ats in ((_GH, "greenhouse"), (_ASHBY, "ashby"), (_LEVER, "lever"), (_SR, "smartrecruiters")):
        m = rx.search(url or "")
        if m:
            out.add(f"{ats}:{m.group(1).lower()}")
    m = _WORKABLE.search(url or "")
    if m:
        out.add(f"workable:{m.group(1).lower()}:{m.group(2).lower()}")
    m = _BAMBOO.search(url or "")
    if m:
        out.add(f"bamboohr:{m.group(1).lower()}:{m.group(2)}")
    m = _RIPPLING.search(url or "")
    if m:
        out.add(f"rippling:{m.group(1).lower()}")
    m = _WD.search(url or "")
    if m:
        out.add(f"workday:{m.group(1).lower()}:{m.group(2).lower()}")
    for rx, ats in _BOARD_IDS:
        m = rx.search(url or "")
        if m:
            out.add(f"{ats}:{m.group(1).lower()}:{m.group(2).lower()}")
    m = _AMAZON.search(url or "")
    if m:
        out.add(f"amazon:amazon:{m.group(1)}")
    n = norm_url(url)
    if n:
        out.add(n)
    return out


def _q(s: str) -> str:
    """A value written inside a tracker JS string: quotes, backslashes and '</' escaped, never dropped."""
    return _one_line(s).replace("\\", "\\\\").replace('"', '\\"').replace("</", "<\\/")


def _one_line(s: str) -> str:
    """What the row reads back as."""
    return re.sub(r"\s+", " ", s or "").strip()


# -- identities --
def posting_ids(url: str) -> set:
    """The board's own job id(s) a URL carries, without bare normalized URLs (two roles on one page can share one).
    A YC job URL has no board id, so its normalized URL stands in."""
    out = {i for i in identities(url or "") if not i.startswith("http")}
    if not out and _YC.search(url or ""):
        out.add(norm_url(url))
    return out


def row_ids(row: dict) -> set:
    out = set()
    for k in ("jd", "apply", "link"):
        out |= posting_ids(R.s(row.get(k)))
    return out


def header_lines(jd_text: str) -> list:
    head, _ = CP._split(jd_text)
    return head


def own_urls(jd_text: str) -> list:
    """The posting URLs a jd-*.md header names on its own url/source/apply lines (first URL per line)."""
    out = []
    for line in header_lines(jd_text):
        m = _URL.search(line)
        if not m:
            continue
        label = re.sub(r"[*_`>#\-|]", " ", line[:m.start()]).strip().lower()
        if label and (not _URL_LABEL_OK.search(label) or _URL_LABEL_BAD.search(label)):
            continue
        out.append(m.group(0).rstrip(".,;:*`"))
    return out


def page_urls(urls) -> set:
    """Whole posting pages with no board id (an employer's own site), for linking a row to its dossier only.
    A bare site or careers page is left out: many jobs share it."""
    out = set()
    for u in urls:
        n = norm_url(u or "")
        if n and not posting_ids(u) and len([x for x in n.split("://")[-1].split("/")[1:] if x]) >= 2:
            out.add(n)
    return out


def own_ids(jd_text: str) -> set:
    out = set()
    for u in own_urls(jd_text):
        out |= posting_ids(u)
    return out


@dataclass
class Jd:
    path: Path
    text: str
    ids: set
    pay: dict | None
    posted: tuple


@dataclass
class Dossier:
    slug: str
    jds: list = field(default_factory=list)

    @property
    def folder(self) -> str:
        return "applications/" + self.slug

    def all_ids(self) -> set:
        return set().union(*[j.ids for j in self.jds]) if self.jds else set()

    def own_jd(self, hint_ids: set | None = None) -> Jd | None:
        """The JD of the dossier's own posting: the only one; or the one matching the row's id; or one
        of several naming the same posting. None when files name different postings and nothing picks."""
        if not self.jds:
            return None
        if len(self.jds) == 1:
            return self.jds[0]
        if hint_ids:
            hit = [j for j in self.jds if j.ids & hint_ids]
            if len(hit) == 1:
                return hit[0]
        idsets = {frozenset(j.ids) for j in self.jds if j.ids}
        if len(idsets) <= 1:
            withpay = [j for j in self.jds if j.pay]
            return withpay[0] if withpay else self.jds[0]
        return None


def load_dossiers(root: Path, only: set | None = None) -> dict:
    out = {}
    base = root / "applications"
    if not base.is_dir():
        return out
    for d in sorted(base.iterdir()):
        if not d.is_dir() or (only is not None and f"applications/{d.name}" not in only):
            continue
        ds = Dossier(d.name)
        for p in R.jd_files(d):
            t = p.read_text(encoding="utf-8", errors="replace")
            ds.jds.append(Jd(p, t, own_ids(t), CP.jd_pay(t), CP.jd_posted(t)))
        out[d.name] = ds
    return out


# -- the plan --
@dataclass
class Change:
    row: int
    field: str          # folder | comp | compK | posted | notes | REMOVE
    old: object
    new: object
    source: str
    kind: str           # folder | pay | compk | compk-clear | posted | posted-approx | merge | merge-note | fetch-pay

    def line(self, t: R.Tracker, root: Path) -> str:
        r = t.apps[self.row]
        src = self.source
        if not src.startswith("http"):
            try:
                src = str(Path(src).resolve().relative_to(root.resolve()))
            except (ValueError, OSError):
                pass
        return (f"  {R.s(r.get('co'))[:40]} · {R.s(r.get('role'))[:60]} | {self.field} | "
                f"{_show(self.old)} -> {_show(self.new)} | {src}")


def _show(v) -> str:
    if v is None:
        return "null"
    s = v if isinstance(v, str) else json.dumps(v)
    s = s if len(s) <= 90 else s[:87] + "..."
    return f'"{s}"' if isinstance(v, str) else s


@dataclass
class Plan:
    changes: list = field(default_factory=list)
    duplicates: list = field(default_factory=list)       # (id, [row idx], merged: bool, left)
    disagree: list = field(default_factory=list)         # (row, comp, jd text, file)
    unbacked_compk: list = field(default_factory=list)   # (row, compK, comp)
    ambiguous: list = field(default_factory=list)        # (row, slug, why)
    fetch: dict = field(default_factory=dict)            # ats -> Counter

    def by_kind(self) -> collections.Counter:
        return collections.Counter(c.kind for c in self.changes)


def comp_empty(v) -> bool:
    return v is None or (isinstance(v, str) and bool(EMPTY_COMP.match(v)))


def compk_for(text: str, pay: dict | None = None):
    ck = CP.compk(text)
    if ck is None and pay and pay.get("basis") == "annual" and pay.get("currency") == "USD" and pay.get("min_usd"):
        ck = pay["min_usd"] // 1000
    return ck


def allow_listed(root: Path) -> dict:
    """posting id -> reason, from pipeline/duplicate-allow.md lines `- <id> - <reason>` (no reason = ignored)."""
    p = root / "pipeline" / "duplicate-allow.md"
    out = {}
    if not p.is_file():
        return out
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"^\s*[-*]\s+`?([a-z]+:[^\s`]+)`?\s*(?:\u2014|\u2013|-|:)\s*(\S.*)$", line)
        if m and m.group(2).strip():
            out[m.group(1).lower()] = m.group(2).strip()
    return out


def has_history(r: dict) -> bool:
    return R.s(r.get("status")) != "lead" or bool(R.folder_of(r)) or (r.get("refs") or 0) > 0


def safe_extra(r: dict) -> bool:
    return (R.s(r.get("status")) == "lead" and not R.folder_of(r) and not (r.get("refs") or 0)
            and R.s(r.get("next")).strip() in DEFAULT_NEXT)


# The sentences crawl.py itself writes into a new row's notes. Everything else there is the user's.
_CRAWLER_APPROX = re.compile(r"\bposted \(as recorded\): about \d{4}-\d{2}-\d{2}, from the board's relative date\.\s*")
_CRAWLER_NOTE = re.compile(
    r"^Found by .{1,80}? on \d{4}-\d{2}-\d{2}(?: \(posted \d{4}-\d{2}-\d{2}\))?\.\s*|"
    r"Read the full JD before tailoring, never a summary\.\s*|"
    r"A referral is generally the strongest lever on a callback; being early is a real but modest edge "
    r"\(CLAUDE\.md §5\)\.\s*")


def _kept_text(gone: dict, keep: dict) -> str:
    """What the removed row says that the kept row does not, so nothing the user typed is lost."""
    out = []
    for key, value in gone.items():
        v = R.s(value).strip()
        if key in ("status", "next", "source", "posted", "link", "jd", "refs", "folder", "co", "compK") or not v:
            continue
        if key == "notes":
            v = _CRAWLER_NOTE.sub("", _CRAWLER_APPROX.sub("", v)).strip()
        if v and v != R.s(keep.get(key)).strip():
            out.append(f"{key}: {v}")
    return " The removed row said: " + "; ".join(out) + "." if out else ""


def row_ctx(r: dict) -> str:
    """The row's location and title: comp_parse picks a regional pay tier with it."""
    return f"{R.s(r.get('loc'))} {R.s(r.get('role'))}"


def build_plan(t: R.Tracker, root: Path, dossiers: dict, only_slug: str | None = None, today: str | None = None,
               only: set | None = None) -> Plan:
    """`only_slug` (--dossier) or `only` (a set of slugs) limits the plan to rows linked to those dossiers
    or carrying their posting ids, and the duplicate groups those rows are in."""
    today = today or _today_str()
    P = Plan()
    if only_slug:
        only = {only_slug}
    by_id = collections.defaultdict(set)
    for ds in dossiers.values():
        for i in ds.all_ids():
            by_id[i].add(ds.slug)
    rids = [row_ids(r) for r in t.apps]
    rpages = [page_urls(R.s(r.get(k)) for k in ("jd", "apply", "link")) for r in t.apps]
    by_page = collections.defaultdict(set)
    for ds in dossiers.values():
        for u in page_urls(u for j in ds.jds for u in own_urls(j.text)):
            by_page[u].add(ds.slug)
    page_rows = collections.Counter(u for us in rpages for u in us)
    target = None
    if only is not None:
        mine = set().union(*[dossiers[x].all_ids() for x in only if x in dossiers]) if only else set()
        folders = {f"applications/{x}" for x in only}
        target = {n for n, r in enumerate(t.apps) if R.folder_of(r) in folders or (rids[n] & mine)
                  or any(by_page[u] & only for u in rpages[n] if u in by_page)}
    id_rows = collections.Counter(i for ids in rids for i in ids)

    # 1. folder links: an unlinked row whose posting id is exactly one dossier's own id
    folder_now = {}
    for n, r in enumerate(t.apps):
        if target is not None and n not in target:
            continue
        f = R.folder_of(r)
        if f:
            folder_now[n] = f
            continue
        cand = set().union(*[by_id.get(i, set()) for i in rids[n]]) if rids[n] else set()
        if not rids[n] and all(page_rows[u] == 1 for u in rpages[n]):
            cand = set().union(*[by_page.get(u, set()) for u in rpages[n]])
        if len(cand) == 1 and any(id_rows[i] > 1 for i in rids[n]):
            P.ambiguous.append((n, next(iter(cand)), "not linked: another row carries the same posting id "
                                "(a duplicate; see the duplicates section)"))
        elif len(cand) == 1:
            slug = next(iter(cand))
            ds = dossiers[slug]
            jd = ds.own_jd(rids[n])
            src = str(jd.path) if jd else str(root / "applications" / slug)
            P.changes.append(Change(n, "folder", R.s(r.get("folder")), ds.folder, src, "folder"))
            folder_now[n] = ds.folder

    # 2. pay, compK and posted, per row
    for n, r in enumerate(t.apps):
        if target is not None and n not in target:
            continue
        comp = r.get("comp")
        f = folder_now.get(n, "")
        slug = f.split("/", 1)[1] if f.startswith("applications/") else ""
        ds = dossiers.get(slug) if slug else None
        jd = None
        if ds and ds.jds:
            jd = ds.own_jd(rids[n])
            if jd is None:
                P.ambiguous.append((n, slug, "its jd-*.md files name different postings and none carries this row's id"))
            elif rids[n] and jd.ids and not (jd.ids & rids[n]):
                P.ambiguous.append((n, slug, f"{jd.path.name} names another posting than the row's link"))
                jd = None
        new_comp = comp
        if jd and jd.pay and jd.pay.get("basis") == "hourly":
            jd = Jd(jd.path, jd.text, jd.ids, CP.jd_pay(jd.text, row_ctx(r)), jd.posted)
        if jd and jd.pay:
            if comp_empty(comp):
                new_comp = jd.pay["text"]
                P.changes.append(Change(n, "comp", comp, new_comp, str(jd.path), "pay"))
            else:
                a, b = CP.compk(R.s(comp)), compk_for(jd.pay["text"], jd.pay)
                if a is not None and b is not None and a != b:
                    P.disagree.append((n, R.s(comp), jd.pay["text"], str(jd.path)))
        ck_old = r.get("compK")
        if not comp_empty(new_comp):
            ck = compk_for(R.s(new_comp), jd.pay if (jd and new_comp != comp) else None)
            if ck is not None and ck_old != ck:
                src = str(jd.path) if (jd and new_comp != comp) else "the row's own comp text"
                P.changes.append(Change(n, "compK", ck_old, ck, src, "compk"))
            elif ck is None and ck_old == 0:
                P.changes.append(Change(n, "compK", 0, None, "the row's own comp text (states no annual USD pay)", "compk-clear"))
            elif ck is None and ck_old is not None:
                P.unbacked_compk.append((n, ck_old, R.s(new_comp)))
        elif ck_old == 0 or (isinstance(ck_old, str) and not ck_old.strip()):
            P.changes.append(Change(n, "compK", ck_old, None, "the row's comp is empty", "compk-clear"))
        elif ck_old is not None:
            P.unbacked_compk.append((n, ck_old, R.s(new_comp)))
        if jd and R.s(r.get("posted")).strip() in ("", R.UNKNOWN):
            day, approx = jd.posted
            if day and not approx:
                P.changes.append(Change(n, "posted", r.get("posted"), day, str(jd.path), "posted"))
            elif day and "posted (as recorded)" not in R.s(r.get("notes")):
                P.changes.append(Change(n, "notes", None, f"posted (as recorded): about {day} (per {jd.path.name}).",
                                        str(jd.path), "posted-approx"))

    # 3. duplicates: one posting id, more than one row
    groups = collections.defaultdict(set)
    for n, ids in enumerate(rids):
        for i in ids:
            groups[i].add(n)
    removed = set()
    allowed = allow_listed(root)
    for pid in sorted(groups):
        if pid in allowed:
            continue  # the user recorded these rows as separate openings
        rows = sorted(groups[pid])
        if len(rows) < 2 or (target is not None and not (set(rows) & target)):
            continue
        keepers = [n for n in rows if has_history(t.apps[n]) and n not in removed]
        extras = [n for n in rows if safe_extra(t.apps[n]) and n not in removed]
        merged = False
        if keepers and extras:
            keep = max(keepers, key=lambda n: (STATUS_RANK.get(R.s(t.apps[n].get("status")), 0), bool(R.folder_of(t.apps[n]))))
            for x in extras:
                xr = t.apps[x]
                removed.add(x)
                P.changes.append(Change(x, "REMOVE", f"{R.s(xr.get('status'))} row, source {R.s(xr.get('source'))}",
                                        None, R.s(xr.get("link")) or R.s(xr.get("jd")), "merge"))
                P.changes.append(Change(keep, "notes", None,
                                        f"{today}: tracker_sync.py removed a duplicate lead row for this posting ({pid}; "
                                        f"source {R.s(xr.get('source')) or 'unknown'}, posted "
                                        f"{R.s(xr.get('posted')) or 'unknown'}, link {R.s(xr.get('link')) or R.s(xr.get('jd'))})."
                                        + _kept_text(xr, t.apps[keep]),
                                        "duplicate row", "merge-note"))
            merged = True
        left = [n for n in rows if n not in removed]
        P.duplicates.append((pid, rows, merged, left))
    P.changes = [c for c in P.changes if c.row not in removed or c.field == "REMOVE"]
    return P


# -- the live pass (--fetch, manual only) --
_ASHBY_B = re.compile(r"jobs\.ashbyhq\.com/([^/?#]+)/([0-9a-f-]{36})", re.I)
_GH_B = re.compile(r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/([^/?#]+)/jobs/(\d+)", re.I)
_LEVER_B = re.compile(r"jobs\.(?:eu\.)?lever\.co/([^/?#]+)/([0-9a-f-]{36})", re.I)


def board_of(row: dict):
    for k in ("link", "jd", "apply"):
        u = R.s(row.get(k))
        for rx, ats in ((_ASHBY_B, "ashby"), (_GH_B, "greenhouse"), (_LEVER_B, "lever")):
            m = rx.search(u)
            if m:
                return ats, m.group(1).lower(), m.group(2).lower(), u
    return None


def _board_url(ats: str, board: str) -> str:
    return {"ashby": f"https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true",
            "greenhouse": f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true",
            "lever": f"https://api.lever.co/v0/postings/{board}?mode=json"}[ats]


def fetch_board(ats: str, board: str, pace: float = 0.6, max_age_h: float = 24.0):
    """The board's public posting list, cached. Returns (jobs by id, status): 'ok', 'gone' (404/410) or 'error'."""
    CACHE.mkdir(parents=True, exist_ok=True)
    cp = CACHE / f"{ats}-{re.sub(r'[^a-z0-9_.-]', '_', board)}.json"
    if cp.is_file() and time.time() - cp.stat().st_mtime < max_age_h * 3600:
        d = json.loads(cp.read_text())
    else:
        url = _board_url(ats, board)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (tracker_sync; public posting read)",
                                                   "Accept": "application/json"})
        time.sleep(pace)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = json.loads(resp.read().decode("utf-8", errors="replace"))
            d = {"status": "ok", "url": url, "fetched": _today_str(), "body": body}
        except urllib.error.HTTPError as e:
            d = {"status": "gone" if e.code in (404, 410) else "error", "url": url, "code": e.code}
        except Exception as e:  # noqa: BLE001
            d = {"status": "error", "url": url, "error": str(e)[:200]}
        if d["status"] != "error":
            cp.write_text(json.dumps(d))
    if d["status"] != "ok":
        return {}, d["status"]
    b = d["body"]
    jobs = b.get("jobs", []) if isinstance(b, dict) else (b if isinstance(b, list) else [])
    return {str(j.get("id", "")).lower(): j for j in jobs if isinstance(j, dict)}, "ok"


def _strip_html(h: str) -> str:
    h = htmllib.unescape(h or "")
    h = re.sub(r"<(?:br|/p|/li|/div|/h\d)[^>]*>", "\n", h, flags=re.I)
    return htmllib.unescape(re.sub(r"<[^>]+>", " ", h))


def job_pay(ats: str, job: dict, ctx: str | None = None):
    """(pay dict | None, the posting text it came from). `ctx` = row_ctx(row)."""
    if ats == "ashby":
        c = job.get("compensation") or {}
        for k in ("scrapeableCompensationSalarySummary", "compensationTierSummary"):
            v = c.get(k) if isinstance(c, dict) else None
            if v:
                p = CP.parse_pay(v, ctx)
                if p:
                    return p, v
        body = job.get("descriptionPlain") or _strip_html(job.get("descriptionHtml") or "")
    elif ats == "greenhouse":
        body = _strip_html(job.get("content") or "")
    else:
        sr = job.get("salaryRange") or {}
        if isinstance(sr, dict) and sr.get("min") and sr.get("currency"):
            per = {"per-year-salary": "per year", "per-hour-wage": "per hour", "per-month-salary": "per month"}.get(
                R.s(sr.get("interval")), R.s(sr.get("interval")))
            v = f"{sr['currency']} {int(sr['min']):,} - {int(sr.get('max') or sr['min']):,} {per}"
            p = CP.parse_pay(v, ctx)
            if p:
                return p, v
        body = "\n".join([R.s(job.get("descriptionPlain")), R.s(job.get("additionalPlain"))] +
                         [R.s(x.get("text")) + "\n" + _strip_html(R.s(x.get("content"))) for x in job.get("lists") or []
                          if isinstance(x, dict)])
    p = CP.jd_pay("posting\n---\n" + body, ctx) if body.strip() else None
    return p, body


def fetch_plan(t: R.Tracker, P: Plan, fetcher=fetch_board) -> None:
    touched = {c.row for c in P.changes}
    cands = collections.defaultdict(list)
    for n, r in enumerate(t.apps):
        if n in touched or R.folder_of(r) or not comp_empty(r.get("comp")) or R.s(r.get("status")) not in FETCH_STATUSES:
            continue
        b = board_of(r)
        if b:
            cands[(b[0], b[1])].append((n, b[2], b[3]))
    for ats in ("ashby", "greenhouse", "lever"):
        P.fetch[ats] = collections.Counter()
    for (ats, board), rows in sorted(cands.items()):
        C = P.fetch[ats]
        C["boards"] += 1
        jobs, st = fetcher(ats, board)
        for n, jid, url in rows:
            C["rows"] += 1
            if st == "error":
                C["error"] += 1
                continue
            job = jobs.get(jid)
            if job is None:
                C["gone"] += 1
                continue
            C["read"] += 1
            pay, _ = job_pay(ats, job, row_ctx(t.apps[n]))
            if not pay:
                continue
            C["pay found"] += 1
            r = t.apps[n]
            P.changes.append(Change(n, "comp", r.get("comp"), pay["text"], url, "fetch-pay"))
            ck = compk_for(pay["text"], pay)
            if ck is not None and ck != r.get("compK"):
                P.changes.append(Change(n, "compK", r.get("compK"), ck, url, "fetch-pay"))
            C["filled"] += 1


# -- applying --
_KEY = re.compile(r"\s*,?\s*(?://[^\n]*\n\s*)*([A-Za-z_][A-Za-z0-9_]*)\s*:\s*")


def obj_fields(obj: str) -> dict | None:
    """key -> (key start, value start, value end) for a flat tracker object literal; None when it does not parse."""
    out = {}
    i, n = 1, len(obj)
    while True:
        tail = re.match(r"\s*,?\s*\}\s*$", obj[i:])
        if tail:
            return out
        m = _KEY.match(obj, i)
        if not m:
            return None
        vs = m.end()
        if vs >= n:
            return None
        c = obj[vs]
        if c == '"':
            j = vs + 1
            while j < n and obj[j] != '"':
                j += 2 if obj[j] == "\\" else 1
            ve = j + 1
        elif c in "[{":
            d, j, instr = 0, vs, False
            while j < n:
                ch = obj[j]
                if instr:
                    if ch == "\\":
                        j += 2
                        continue
                    instr = ch != '"'
                elif ch == '"':
                    instr = True
                elif ch in "[{":
                    d += 1
                elif ch in "]}":
                    d -= 1
                    if d == 0:
                        break
                j += 1
            ve = j + 1
        else:
            mm = re.compile(r"[^,}\s]+").match(obj, vs)
            if not mm:
                return None
            ve = mm.end()
        if ve > n:
            return None
        out[m.group(1)] = (m.start(1), vs, ve)
        i = ve


def js(v) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    return '"' + _q(str(v)) + '"'


def edit_obj(obj: str, sets: dict, notes_add: list) -> str | None:
    fl = obj_fields(obj)
    if fl is None:
        return None
    edits = []
    for k, v in sets.items():
        if k in fl:
            _, vs, ve = fl[k]
            edits.append((vs, ve, js(v)))
        else:
            at = fl["status"][0] if "status" in fl else None
            if at is None:
                return None
            edits.append((at, at, f"{k}:{js(v)}, "))
    if notes_add:
        add = " ".join(_q(x) for x in notes_add)
        if "notes" in fl and obj[fl["notes"][1]] == '"':
            _, vs, ve = fl["notes"]
            old = obj[vs + 1:ve - 1]
            edits.append((ve - 1, ve - 1, (" " if old.strip() else "") + add))
        elif "notes" in fl:
            _, vs, ve = fl["notes"]
            edits.append((vs, ve, f'"{add}"'))
        else:
            end = obj.rstrip().rfind("}")
            edits.append((end, end, f', notes:"{add}"'))
    edits.sort(key=lambda e: (e[0], e[1]))
    out, last = [], 0
    for s0, e0, txt in edits:
        if s0 < last:
            return None
        out.append(obj[last:s0])
        out.append(txt)
        last = e0
    out.append(obj[last:])
    return "".join(out)


class SyncError(Exception):
    pass


def apply_plan(t: R.Tracker, P: Plan, today: str, js_checker=None) -> str:
    """The new tracker text. Raises SyncError (and nothing is written) when any row will not edit cleanly or the
    result does not load back with the expected values."""
    html = t.html
    per_row = collections.defaultdict(lambda: {"sets": {}, "notes": [], "remove": False})
    for c in P.changes:
        e = per_row[c.row]
        if c.field == "REMOVE":
            e["remove"] = True
        elif c.field == "notes":
            e["notes"].append(c.new)
        else:
            e["sets"][c.field] = c.new
    for n in sorted(per_row, key=lambda n: t.app_spans[n][0], reverse=True):
        s0, e0 = t.app_spans[n]
        e = per_row[n]
        if e["remove"]:
            ls = html.rfind("\n", 0, s0) + 1
            if html[ls:s0].strip():
                raise SyncError(f"row {n} does not start its own line; not removed")
            k = e0
            while k < len(html) and html[k] in " \t":
                k += 1
            if k < len(html) and html[k] == ",":
                k += 1
            while k < len(html) and html[k] in " \t":
                k += 1
            if k < len(html) and html[k] == "\n":
                k += 1
            html = html[:ls] + html[k:]
            continue
        new = edit_obj(html[s0:e0], e["sets"], e["notes"])
        if new is None:
            raise SyncError(f"row {n} ({R.s(t.apps[n].get('co'))}) did not parse as a flat object; nothing written")
        html = html[:s0] + new + html[e0:]
    html, k = re.subn(r'const UPDATED = "[^"]*";', f'const UPDATED = "{today}";', html, count=1)
    if k != 1:
        raise SyncError("tracker.html: no `const UPDATED` line; nothing written")
    t2 = R.load_tracker(html)
    removed = sum(1 for e in per_row.values() if e["remove"])
    if len(t2.apps) != len(t.apps) - removed:
        raise SyncError(f"row count {len(t2.apps)} after the edit, expected {len(t.apps) - removed}; nothing written")
    old_to_new, j = {}, 0
    for n in range(len(t.apps)):
        if per_row.get(n, {}).get("remove"):
            continue
        old_to_new[n] = j
        j += 1
    for n, e in per_row.items():
        if e["remove"]:
            continue
        r2 = t2.apps[old_to_new[n]]
        for k2, v in e["sets"].items():
            got = r2.get(k2)
            want = v if not isinstance(v, str) else _one_line(v)
            if got != want:
                raise SyncError(f"row {n} {k2}: read back {got!r}, expected {want!r}; nothing written")
        for x in e["notes"]:
            if _one_line(x) not in R.s(r2.get("notes")):
                raise SyncError(f"row {n}: the notes sentence did not read back; nothing written")
    import tracker_check
    if js_checker is None:
        ok, msg = tracker_check.check_js(tracker_check.extract_js(html))
    else:
        ok, msg = js_checker(html)
    if ok is False:
        raise SyncError(f"tracker.html would not render after the edit ({msg}); nothing written")
    if ok is None:
        print(f"tracker_sync: warning: JS syntax not checked ({msg})")
    return html


# -- report --
KIND_TITLE = (
    ("folder", "folder links (unlinked row -> its dossier)"),
    ("pay", "pay from the dossier JD (comp was empty)"),
    ("compk", "compK set or corrected (annual USD min in thousands)"),
    ("compk-clear", "compK 0 cleared to null (0 is no pay figure; the comp text states none)"),
    ("posted", "posted from the JD header (exact date)"),
    ("posted-approx", "approximate posted date into notes"),
    ("merge", "safe duplicate merges (extra lead row removed)"),
    ("merge-note", "notes sentence on the kept row"),
    ("fetch-pay", "pay from the live posting (--fetch)"),
)


def report(t: R.Tracker, P: Plan, root: Path, wrote: bool) -> str:
    L = [f"tracker_sync.py - {'WROTE' if wrote else 'NOTHING TO CHANGE' if not P.changes else 'DRY RUN (nothing written; --write applies)'} - "
         f"{len(t.apps)} APPLICATIONS rows"]
    K = P.by_kind()
    L.append("Totals: " + " | ".join(f"{k} {K[k]}" for k, _ in KIND_TITLE if K[k]) if K else "Totals: no changes")
    ck_set = sum(1 for c in P.changes if c.kind == "compk" and c.old is None)
    if K["compk"]:
        L.append(f"  compK: {ck_set} set where null, {K['compk'] - ck_set} corrected")
    for k, title in KIND_TITLE:
        cs = [c for c in P.changes if c.kind == k]
        if not cs:
            continue
        L.append(f"\n## {title}: {len(cs)}")
        L.extend(c.line(t, root) for c in cs)
    dup_left = [d for d in P.duplicates if len(d[3]) > 1]
    L.append(f"\n## duplicate posting ids: {len(P.duplicates)} ({sum(1 for d in P.duplicates if d[2])} merged safely, "
             f"{len(dup_left)} left to review)")
    for pid, rows, merged, left in P.duplicates:
        L.append(f"  {pid}{'  [safe merge]' if merged else ''}{'  [still duplicated]' if len(left) > 1 else ''}")
        for n in rows:
            r = t.apps[n]
            L.append(f"     {R.s(r.get('co'))[:30]} | {R.s(r.get('role'))[:50]} | {R.s(r.get('status'))} | "
                     f"folder {R.s(r.get('folder')) or 'none'} | refs {r.get('refs')} | {R.s(r.get('next'))[:60]}")
    if P.disagree:
        L.append(f"\n## non-empty comp that disagrees with the JD (reported, unchanged): {len(P.disagree)}")
        for n, comp, jt, f in P.disagree:
            r = t.apps[n]
            L.append(f"  {R.s(r.get('co'))[:40]} | {R.s(r.get('role'))[:50]} | row {comp[:60]!r} vs JD {jt!r} | {f}")
    if P.unbacked_compk:
        L.append(f"\n## compK the row's comp text does not back (reported, unchanged): {len(P.unbacked_compk)}")
        for n, ck, comp in P.unbacked_compk:
            r = t.apps[n]
            L.append(f"  {R.s(r.get('co'))[:40]} | {R.s(r.get('role'))[:50]} | compK {ck!r} | comp {comp[:70]!r}")
    if P.ambiguous:
        L.append(f"\n## rows whose dossier JD could not be chosen (skipped): {len(P.ambiguous)}")
        for n, slug, why in P.ambiguous:
            r = t.apps[n]
            L.append(f"  {R.s(r.get('co'))[:40]} | {R.s(r.get('role'))[:50]} | applications/{slug}: {why}")
    if P.fetch:
        L.append("\n## --fetch (live public posting APIs)")
        for ats, C in P.fetch.items():
            L.append(f"  {ats}: boards {C['boards']} | rows {C['rows']} | read {C['read']} | pay found {C['pay found']} | "
                     f"filled {C['filled']} | gone (not on the board / 404) {C['gone']} | fetch errors {C['error']}")
    return "\n".join(L)


# -- the gate (scripts/records_check.py calls this) --
GATE_KINDS = {
    "pay": "comp is empty while its dossier JD states pay ({new}, {src})",
    "compk": "compK {old} does not match its comp text (annual USD min in thousands: {new})",
    "compk-clear": "compK {old} is not a pay figure; the comp text states no annual USD pay (null)",
    "posted": "posted {old} while its JD header states {new} ({src})",
    "folder": "not linked: its posting id is exactly {new}'s own id",
}


def gate_findings(t: R.Tracker, root: Path, only: set | None = None) -> list:
    """Findings as (where, problem) for rows the sync would change, plus duplicate posting ids not in
    pipeline/duplicate-allow.md. Fix: `python3 scripts/tracker_sync.py --write`."""
    P = build_plan(t, root, load_dossiers(root), only=only)
    out = []
    for c in P.changes:
        tpl = GATE_KINDS.get(c.kind)
        if not tpl:
            continue
        r = t.apps[c.row]
        src = c.source
        try:
            src = str(Path(src).resolve().relative_to(root.resolve()))
        except (ValueError, OSError):
            pass
        out.append((f"APPLICATIONS {R.s(r.get('co'))[:40]} | {R.s(r.get('role'))[:50]}",
                    tpl.format(old=_show(c.old), new=_show(c.new) if c.kind != "folder" else c.new, src=src)))
    allow = allow_listed(root)
    for pid, rows, _, _ in P.duplicates:
        if pid in allow:
            continue
        names = "; ".join(f"{R.s(t.apps[n].get('co'))[:25]} {R.s(t.apps[n].get('status'))}"
                          f"{' ' + R.folder_of(t.apps[n]) if R.folder_of(t.apps[n]) else ''}" for n in rows)
        out.append((f"APPLICATIONS posting {pid}",
                    f"{len(rows)} rows for one posting ({names}): merge them, or list the id with a reason in "
                    "pipeline/duplicate-allow.md"))
    return out


# -- selftest --
def _config_guard_cases() -> list:
    import shutil
    import subprocess
    here = Path(__file__).resolve()
    out = []
    for kind, body, word in (("a syntax error", "X = 1\nX = = 2\n", "invalid syntax"),
                             ("a raise at import", "X = 1\nraise RuntimeError('boom')\n", "boom")):
        with tempfile.TemporaryDirectory() as td:
            for p in here.parent.glob("*.py"):
                if p.name != "config.py":
                    shutil.copy(p, td)
            (Path(td) / "config.py").write_text(body, encoding="utf-8")
            r = subprocess.run([sys.executable, str(Path(td) / here.name)], capture_output=True, text=True, timeout=60)
        out.append((f"broken config.py ({kind}): names the line, exit 3, no traceback",
                    r.returncode == 3 and "scripts/config.py line 2" in r.stdout and word in r.stdout
                    and "Traceback" not in r.stdout + r.stderr))
    return out


def selftest() -> int:
    import contextlib
    import io
    ok = True

    def c(label, cond, detail=""):
        nonlocal ok
        ok = ok and bool(cond)
        print(("  PASS " if cond else "  FAIL ") + label + (f" :: {detail}" if detail and not cond else ""))

    print("tracker_sync.py selftest (sample records)\n")

    # identities and own_ids
    jd_hdr = (
        "URL: https://boards.greenhouse.io/acmecorp/jobs/123456\n"
        "API: https://boards-api.greenhouse.io/v1/boards/acmecorp/jobs/999999\n"
        "---\nBody\n"
    )
    c("own_ids reads URL line and ignores API line", own_ids(jd_hdr) == {"greenhouse:123456"})
    c("posting_ids drops bare normalized URLs", posting_ids("https://acme.example/careers") == set())
    c("posting_ids extracts Ashby uuid", posting_ids("https://jobs.ashbyhq.com/acme/11111111-2222-3333-4444-555555555555")
      == {"ashby:11111111-2222-3333-4444-555555555555"})

    # comp_empty
    for v in (None, "", "\u2014", "not stated", "unknown", "TBD"):
        c(f"comp_empty matches {v!r}", comp_empty(v))
    c("comp_empty rejects form-select note", not comp_empty("desired salary select field: $70,000"))

    with tempfile.TemporaryDirectory() as td:
        r = Path(td)
        (r / "pipeline").mkdir()
        d_nurse = r / "applications" / "acme-clinic-rn"
        d_nurse.mkdir(parents=True)
        (d_nurse / "jd-rn.md").write_text(
            "URL: https://boards.greenhouse.io/acmeclinic/jobs/1001\n"
            "Posted: 2026-04-02\n"
            "Comp: $78,500-$92,000/yr\n---\nCharge nurse.\n",
            encoding="utf-8",
        )
        d_approx = r / "applications" / "globex-acct"
        d_approx.mkdir(parents=True)
        (d_approx / "jd-acct.md").write_text(
            "URL: https://jobs.ashbyhq.com/globex/aaaa1111-2222-3333-4444-555555555555\n"
            "Posted: about Apr 5, 2026\n"
            "Comp: $64,000-$76,000/yr\n---\nStaff accountant.\n",
            encoding="utf-8",
        )
        d_tier = r / "applications" / "northwind-tutor"
        d_tier.mkdir(parents=True)
        (d_tier / "jd-tutor.md").write_text(
            "URL: https://jobs.lever.co/northwind/bbbb1111-2222-3333-4444-555555555555\n"
            "Comp: Europe: \u20ac17-\u20ac20/hr; US: $24-$29/hr\n---\nInstructor.\n",
            encoding="utf-8",
        )
        d_link = r / "applications" / "initech-driver"
        d_link.mkdir(parents=True)
        (d_link / "jd-driver.md").write_text(
            "URL: https://boards.greenhouse.io/initech/jobs/2002\n"
            "Posted: 2026-04-08\n"
            "Comp: $56,000-$62,000/yr\n---\nDelivery driver.\n",
            encoding="utf-8",
        )
        (r / "pipeline" / "duplicate-allow.md").write_text(
            "- greenhouse:7007 - deliberate second opening\n"
            "- greenhouse:8008\n",
            encoding="utf-8",
        )
        allow = allow_listed(r)
        c("allow_listed keeps entries with a reason and drops entries without one",
          allow == {"greenhouse:7007": "deliberate second opening"})

        default_nxt = "Read the full JD, tailor, apply, then chase a referral."
        html = (
            '<script>const UPDATED = "2026-01-01";\nconst APPLICATIONS = [\n'
            '  {co:"Acme Clinic", role:"Charge Nurse", loc:"Ohio", comp:"", compK:null, status:"applied", '
            'posted:"unknown", source:"s", jd:"https://boards.greenhouse.io/acmeclinic/jobs/1001", apply:"", '
            'folder:"applications/acme-clinic-rn", refs:0, applied:"2026-04-03", next:"wait", notes:""},\n'
            '  {co:"Globex", role:"Staff Accountant", loc:"Texas", comp:"", compK:null, status:"active", '
            'posted:"unknown", source:"s", jd:"https://jobs.ashbyhq.com/globex/aaaa1111-2222-3333-4444-555555555555", '
            'apply:"", folder:"applications/globex-acct", refs:0, next:"apply", notes:""},\n'
            '  {co:"Northwind", role:"Instructor", loc:"Berlin, Germany (Europe)", comp:"", compK:null, status:"lead", '
            'posted:"unknown", source:"s", jd:"https://jobs.lever.co/northwind/bbbb1111-2222-3333-4444-555555555555", '
            'apply:"", folder:"applications/northwind-tutor", refs:0, next:"read", notes:""},\n'
            '  {co:"Initech", role:"Driver", loc:"Iowa", comp:"", compK:null, status:"lead", '
            'posted:"unknown", source:"s", jd:"https://boards.greenhouse.io/initech/jobs/2002", apply:"", '
            'folder:"", refs:0, next:"read", notes:""},\n'
            f'  {{co:"Initech", role:"Driver", loc:"Iowa", comp:"", compK:null, status:"lead", '
            f'posted:"2026-04-08", source:"crawl-jobs", jd:"https://boards.greenhouse.io/initech/jobs/2002", '
            f'apply:"", folder:"", refs:0, next:"{default_nxt}", notes:""}},\n'
            '  {co:"Umbrella", role:"Retail Manager", loc:"Oregon", comp:"$80,000-$100,000/yr", compK:90, '
            'status:"applied", posted:"2026-04-01", source:"s", jd:"https://boards.greenhouse.io/umbrella/jobs/3003", '
            'apply:"", folder:"", refs:0, applied:"2026-04-02", next:"wait", notes:""},\n'
            f'  {{co:"Umbrella", role:"Retail Manager", loc:"Oregon", comp:"", compK:null, status:"lead", '
            f'posted:"2026-04-01", source:"crawl-jobs", jd:"https://boards.greenhouse.io/umbrella/jobs/3003", '
            f'apply:"", folder:"", refs:0, next:"{default_nxt}", notes:"Found by the crawler on 2030-05-01. Read the full JD before tailoring, never a summary. Ask Dana about weekend shifts, file C:\\\\Jobs\\\\RN"}},\n'
            '  {co:"Hooli", role:"Bookkeeper", loc:"Utah", comp:"$55,000/yr", compK:55, status:"lead", '
            'posted:"2026-04-01", source:"s", jd:"https://boards.greenhouse.io/hooli/jobs/4004", apply:"", '
            'folder:"", refs:0, next:"read", notes:""},\n'
            '  {co:"Hooli", role:"Teller", loc:"Utah", comp:"", compK:0, status:"lead", '
            'posted:"2026-04-01", source:"s", jd:"https://boards.greenhouse.io/hooli/jobs/5005", apply:"", '
            'folder:"", refs:0, next:"read", notes:""},\n'
            '  {co:"Hooli", role:"Cashier", loc:"Utah", comp:"TBD", compK:42, status:"lead", '
            'posted:"2026-04-01", source:"s", jd:"https://boards.greenhouse.io/hooli/jobs/6006", apply:"", '
            'folder:"", refs:0, next:"read", notes:""},\n'
            '  {co:"AllowedCo", role:"Electrician", loc:"Ohio", comp:"$70,000/yr", compK:70, status:"lead", '
            'posted:"2026-04-01", source:"s", jd:"https://boards.greenhouse.io/allowed/jobs/7007", apply:"", '
            'folder:"", refs:0, next:"read", notes:""},\n'
            '  {co:"AllowedCo", role:"Electrician", loc:"Ohio", comp:"$70,000/yr", compK:70, status:"lead", '
            'posted:"2026-04-01", source:"s", jd:"https://boards.greenhouse.io/allowed/jobs/7007", apply:"", '
            'folder:"", refs:0, next:"read", notes:""},\n'
            '  {co:"FetchLever", role:"Sales Rep", loc:"US", comp:"", compK:null, status:"lead", '
            'posted:"2026-04-01", source:"s", jd:"https://jobs.lever.co/salesco/cccc1111-2222-3333-4444-555555555555", '
            'apply:"", folder:"", refs:0, next:"read", notes:""},\n'
            '  {co:"FetchAshby", role:"Teacher", loc:"US", comp:"", compK:null, status:"lead", '
            'posted:"2026-04-01", source:"s", jd:"https://jobs.ashbyhq.com/teachco/dddd1111-2222-3333-4444-555555555555", '
            'apply:"", folder:"", refs:0, next:"read", notes:""},\n'
            '  {co:"FetchHourly", role:"Stocker", loc:"US", comp:"", compK:null, status:"lead", '
            'posted:"2026-04-01", source:"s", jd:"https://jobs.ashbyhq.com/storeco/eeee1111-2222-3333-4444-555555555555", '
            'apply:"", folder:"", refs:0, next:"read", notes:""},\n'
            '  {co:"FetchGone", role:"Baker", loc:"US", comp:"", compK:null, status:"lead", '
            'posted:"2026-04-01", source:"s", jd:"https://jobs.ashbyhq.com/bake/ffff1111-2222-3333-4444-555555555555", '
            'apply:"", folder:"", refs:0, next:"read", notes:""},\n'
            '];\nconst NETWORK = [];\nlet view="apps";</script>'
        )
        t = R.load_tracker(html)
        D = load_dossiers(r)
        P = build_plan(t, r, D, today="2026-05-01")
        ch = {(c.row, c.field): c.new for c in P.changes}
        c("linked row pulls comp, compK, and exact posted",
          ch.get((0, "comp")) == "$78,500-$92,000/yr" and ch.get((0, "compK")) == 78 and ch.get((0, "posted")) == "2026-04-02")
        c("approximate JD date goes into notes, not posted",
          (1, "posted") not in ch and "posted (as recorded): about 2026-04-05" in (ch.get((1, "notes")) or ""))
        c("regional hourly tier uses row location (Europe)",
          ch.get((2, "comp")) == "\u20ac17-\u20ac20/hr (Europe)" and (2, "compK") not in ch)
        c("two default lead rows are reported, not merged",
          any(d[0] == "greenhouse:2002" and not d[2] for d in P.duplicates))
        c("midpoint compK corrected to floor min", ch.get((5, "compK")) == 80)
        c("safe duplicate merge removes extra default lead beside applied row",
          ch.get((6, "REMOVE"), "MISSING") is None and "removed a duplicate lead row" in (ch.get((5, "notes")) or ""))
        c("the removed row's own notes move to the kept row, the crawler's sentences do not",
          "notes: Ask Dana about weekend shifts, file C:\\Jobs\\RN" in (ch.get((5, "notes")) or ""))
        c("a quote and a backslash survive the write", json.loads('"' + _q('see "nights" in C:\\Jobs').replace("<\\/", "</") + '"')
          == 'see "nights" in C:\\Jobs')
        c("an allow-listed pair is never merged or listed", not any(d[0] == "greenhouse:7007" for d in P.duplicates))
        c("accurate compK untouched", (7, "compK") not in ch)
        c("compK 0 with empty comp cleared to null", (8, "compK") in ch and ch[(8, "compK")] is None)
        c("unbacked non-zero compK reported, never cleared",
          (9, "compK") not in ch and any(x[0] == 9 and x[1] == 42 for x in P.unbacked_compk))

        # Scoped gate_findings
        gf_scoped = gate_findings(t, r, only={"acme-clinic-rn"})
        c("gate_findings(only=...) scopes to that dossier",
          gf_scoped and all("Acme Clinic" in w for w, _ in gf_scoped))
        gf_all = gate_findings(t, r)
        c("gate_findings honors allow-listed duplicate",
          not any("greenhouse:7007" in w for w, _ in gf_all) and any("greenhouse:2002" in w for w, _ in gf_all))

        # --fetch with a stand-in board reader
        def stand_in_fetch(ats, board):
            if ats == "lever" and board == "salesco":
                return {"cccc1111-2222-3333-4444-555555555555": {
                    "salaryRange": {"min": 65000, "max": 85000, "currency": "USD", "interval": "per-year-salary"}
                }}, "ok"
            if ats == "ashby" and board == "teachco":
                return {"dddd1111-2222-3333-4444-555555555555": {
                    "compensation": {"compensationTierSummary": "$52,000 - $60,000 per year"}
                }}, "ok"
            if ats == "ashby" and board == "storeco":
                return {"eeee1111-2222-3333-4444-555555555555": {
                    "compensation": {"compensationTierSummary": "$19 - $22 per hour"}
                }}, "ok"
            if ats == "ashby" and board == "bake":
                return {}, "ok"
            return {}, "error"

        Pf = build_plan(t, r, D, today="2026-05-01")
        fetch_plan(t, Pf, fetcher=stand_in_fetch)
        fch = {(c.row, c.field): c.new for c in Pf.changes}
        c("--fetch fills Lever salaryRange and Ashby salary tier",
          fch.get((12, "comp")) == "$65,000-$85,000/yr" and fch.get((12, "compK")) == 65
          and fch.get((13, "comp")) == "$52,000-$60,000/yr" and fch.get((13, "compK")) == 52)
        c("--fetch skips hourly compK and counts missing job as gone",
          fch.get((14, "comp")) == "$19-$22/hr" and (14, "compK") not in fch
          and Pf.fetch["ashby"]["gone"] == 1)

        # apply_plan + ok is None + idempotency
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            new_html = apply_plan(t, P, "2026-05-01", js_checker=lambda _h: (None, "node missing"))
        c("apply_plan handles check_js returning None without raising",
          "not checked" in buf.getvalue() and 'const UPDATED = "2026-05-01";' in new_html)
        t2 = R.load_tracker(new_html)
        c("apply_plan preserves untouched rows and removes safe duplicate",
          len(t2.apps) == len(t.apps) - 1 and t2.apps[6]["co"] == "Hooli" and t2.apps[6]["compK"] == 55)
        P2 = build_plan(t2, r, D, today="2026-05-01")
        c("second run plans zero changes (idempotent)", P2.changes == [], [c.line(t2, r) for c in P2.changes])

        # missing tracker exits 3
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main([], repo=r)
        c("missing pipeline/tracker.html exits 3", rc == 3 and NO_TRACKER in buf.getvalue())

        # unlinked row whose id matches exactly one dossier gets linked
        d_solo = r / "applications" / "solo-welder"
        d_solo.mkdir(parents=True)
        (d_solo / "jd-welder.md").write_text(
            "URL: https://boards.greenhouse.io/soloco/jobs/9009\nComp: $59,000-$68,000/yr\n---\nWelder.\n",
            encoding="utf-8",
        )
        solo_html = (
            '<script>const UPDATED = "2026-01-01";\nconst APPLICATIONS = [\n'
            '  {co:"SoloCo", role:"Welder", loc:"PA", comp:"", compK:null, status:"lead", '
            'posted:"unknown", source:"s", jd:"https://boards.greenhouse.io/soloco/jobs/9009", '
            'apply:"", folder:"", refs:0, next:"read", notes:""},\n'
            '];\nconst NETWORK = [];\nlet view="apps";</script>'
        )
        Ps = build_plan(R.load_tracker(solo_html), r, load_dossiers(r), today="2026-05-01")
        sch = {(c.row, c.field): c.new for c in Ps.changes}
        c("unlinked row matching exactly one dossier gets linked and pulls pay",
          sch.get((0, "folder")) == "applications/solo-welder" and sch.get((0, "compK")) == 59)

        own_site = "https://careers.harborfreight.example/openings/dock-lead"
        (d_solo / "jd-welder.md").write_text(f"URL: {own_site}\n---\nDock lead.\n", encoding="utf-8")
        site_html = solo_html.replace("https://boards.greenhouse.io/soloco/jobs/9009", own_site)
        link = lambda h, **k: [ch.new for ch in build_plan(R.load_tracker(h), r, load_dossiers(r), today="2026-05-01", **k).changes
                               if ch.field == "folder"]
        c("a row on the employer's own site links to the dossier with the same page",
          link(site_html, only_slug="solo-welder") == ["applications/solo-welder"])
        c("a shared careers page never links a row", link(site_html.replace("/openings/dock-lead", "/openings")) == [])

    for _label, _ok in _config_guard_cases():
        c(_label, _ok)
    print("\nSELFTEST", "OK" if ok else "FAILED")
    return 0 if ok else 1


def main(argv: list, repo: Path = REPO) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--dossier")
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    p = repo / "pipeline" / "tracker.html"
    if not p.is_file():
        print(NO_TRACKER)
        return 3
    slug = a.dossier.strip().rstrip("/").split("/")[-1] if a.dossier else None
    t = R.load_tracker(repo=repo)
    if not t.apps:
        print("tracker_sync: NOT CHECKED, the tracker has no application rows yet")
        return 3
    D = load_dossiers(repo)
    if slug and slug not in D:
        print(f"tracker_sync: no folder applications/{slug}")
        return 1
    today = _today_str()
    P = build_plan(t, repo, D, only_slug=slug, today=today)
    if a.fetch and not slug:
        fetch_plan(t, P)
    wrote = False
    if a.write and P.changes:
        try:
            new = apply_plan(t, P, today)
        except SyncError as e:
            print(f"tracker_sync: {e}")
            return 1
        if p.read_text(encoding="utf-8", errors="replace") != t.html:
            print("tracker_sync: tracker.html changed while this ran; nothing written, run again")
            return 1
        p.write_text(new, encoding="utf-8")
        wrote = True
    print(report(t, P, repo, wrote))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
