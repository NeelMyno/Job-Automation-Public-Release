#!/usr/bin/env python3
"""throughput.py: the gates that guard the GOAL, not the truth.

WHY THIS EXISTS
The other gates in this repo (canon, visa_gate, check_law, verify_claims) all guard **honesty**,
whether a claim is true. None of them guard the actual **goal**: getting interview calls. A repo
can be perfectly honest and still be losing you applications, in ways a truth-only gate would never
catch:

  * A finished résumé PDF that never actually reached an employer, dossier-building feels like
    progress because it's tractable and ends in a visible artifact; applying is higher-friction and
    easy to defer. A session can produce five dossiers and zero applications and feel productive.
  * The résumé on your live public site silently drifting from the one in this repo, so a
    correction you made here never reaches the copy a recruiter actually downloads.
  * A dossier whose header says NOT APPLIED while its body says SUBMITTED, `/wave` reads the
    header to decide what to work on, so a stale header means real work gets silently re-done or,
    worse, a real application gets silently duplicated.
  * Commits piling up unpushed, work a parallel or future session can't see.

USAGE
    python3 scripts/throughput.py            # exit 1 if anything is losing you applications
    python3 scripts/throughput.py --selftest

Exit 0 = nothing found. 1 = something is costing you applications. 3 = NOT CHECKED: there is no
tracker yet, or scripts/config.py has an error in it (a warning, never a pass).
"""

from __future__ import annotations

from collections import Counter
import hashlib
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

# scripts/config.py is optional (see that file's own docstring); every gate below stays safe by
# default if it has never been created. sys.path is seeded explicitly (not just relying on argv[0]
# placement) so `import config` also resolves if this module is ever imported rather than run
# directly, matching the pattern outreach_queue.py already uses for its own sibling import.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from records import plain_quotes  # noqa: E402

if __name__ == "__main__" and "--selftest" in sys.argv:  # a throwaway copy that holds none of your files
    import voice_check
    voice_check.selftest_in_sandbox(__file__)


def _config_problem(e: Exception) -> str:
    """Which line of scripts/config.py is wrong, in plain words."""
    line, msg = getattr(e, "lineno", None), getattr(e, "msg", None) or f"{type(e).__name__}: {e}"
    tb = e.__traceback__
    while tb is not None:
        if Path(tb.tb_frame.f_code.co_filename).name == "config.py":
            line = tb.tb_lineno
        tb = tb.tb_next
    return f"scripts/config.py{f' line {line}' if line else ''}: {msg}"


CONFIG_ERROR = None
try:
    import config
except Exception as _e:  # noqa: BLE001, the file is the user's and can raise anything
    if not (isinstance(_e, ModuleNotFoundError) and _e.name == "config"):
        CONFIG_ERROR = _config_problem(_e)

    class config:  # type: ignore[no-redef]
        """Fallback when scripts/config.py is missing or cannot be loaded: safe defaults only."""
        OPERATOR_NAME = None
        SITE_CHECKOUT_PATH = None
        RECRUITER_PLATFORM_KEYWORDS = []
        PASTE_KIT_ATS_HOSTS = ()
        STALE_WORK_SOURCES = ()



def _cfg_text(name: str) -> str | None:
    """A text setting from scripts/config.py, or None when it is unset, blank or not text."""
    value = getattr(config, name, None)
    return value if isinstance(value, str) and value.strip() else None


_OPERATOR_NAME = _cfg_text("OPERATOR_NAME")
_SITE_CHECKOUT_PATH = _cfg_text("SITE_CHECKOUT_PATH")
REPO = Path(__file__).resolve().parents[1]
# The checkout of your published site/portfolio repo, the one a recruiter actually downloads your
# résumé from, if you keep one separate from this repo. Optional: set SITE_CHECKOUT_PATH in
# scripts/config.py to enable the live-site-drift check; left unset (the default), that check is
# silently skipped rather than crashing or guessing at a path (see site_matches_repo() below).
SITE = Path(_SITE_CHECKOUT_PATH).expanduser().resolve() if _SITE_CHECKOUT_PATH else None

# "by <you>" if OPERATOR_NAME is set in config.py, else name-independent fallback phrasing, used
# as ONE alternative among several inside _Submitted.search's positive-evidence window (a date or
# a ✅ still count on their own). Sharpens with zero configuration required.
_OPERATOR_BY = (r"\bby " + re.escape(_OPERATOR_NAME) + r"\b") if _OPERATOR_NAME \
    else r"\bby (?:hand|me)\b"

_SUBMITTED_TOKEN = re.compile(
    r"\bSUBMITTED\b|\bApplied on:\s*20\d\d-|\bapplied[_ ]on\s*:\s*20\d\d-", re.I)
# Negation within the preceding ~20 characters. A fixed-width lookbehind cannot do this in Python
# ("not yet submitted" puts "yet " between the negation and the word), so it is a window.
_NOT_NEAR = re.compile(r"\b(?:not|never|yet to be|isn'?t|hasn'?t|pending)\b[^.]{0,12}$", re.I)


class _Submitted:
    """Truthy only where the text really claims a submission.

    A dossier that reads "**NOT SUBMITTED.** Blocked on a pending go/no-go" contains the bare word
    SUBMITTED inside its own negation, and a naive \\bSUBMITTED\\b match would misread it as sent.
    That's the same polarity risk any status-detection regex runs: reading a negation as its own
    confirmation fails OPEN, silently, on exactly the case it exists to catch.
    """

    @staticmethod
    def search(text: str):
        for m in _SUBMITTED_TOKEN.finditer(text):
            before = text[max(0, m.start() - 20):m.start()]
            if _NOT_NEAR.search(before):
                continue
            # POSITIVE evidence, not merely the absence of a negation. Chasing negations is a
            # losing game: the first version missed "nothing was submitted", "no field was
            # filled… submitted", and "before this is submitted", and flagged four correct
            # dossiers as self-contradicting. Every REAL submission record in this repo carries a
            # date or an explicit confirmation ("SUBMITTED 2031-04-10 by <you>", "✅ SUBMITTED",
            # "Applied on: 2031-04-11"). Prose *about* submitting does not. Anchor on that.
            window = text[max(0, m.start() - 30):m.end() + 40]
            if re.search(r"20\d\d-\d\d-\d\d|✅|" + _OPERATOR_BY, window, re.I):
                return m
        return None


SUBMITTED = _Submitted
NOT_APPLIED = re.compile(r"\bNOT[ _]APPLIED\b|\bnot yet applied\b|\bawaiting (?:the )?form\b", re.I)
# For the self-contradiction check ONLY: a NOT-APPLIED that is THIS dossier's OWN status, not prose
# ABOUT a sibling req ("the other posting, deliberately NOT applied to") or a correction timeline
# ("the patch, held and not applied until 2031-04-10"). Those two prose shapes are false positives a
# whole-doc co-occurrence check can produce, so the bare "NOT APPLIED" branch refuses a
# to/until/for/... continuation while the self-status forms ("not yet applied", "awaiting form") stay.
_SELF_NOT_APPLIED = re.compile(
    r"\bnot yet applied\b|\bawaiting (?:the )?form\b"
    r"|\bNOT[ _]APPLIED\b(?!\s+(?:to|until|for|before|since|as of|by|in|when|elsewhere)\b)", re.I)
# A dossier's own statement that this application is over: a status or outcome line, a status heading
# or line of its own, a dated rejected/withdrawn/closed/ghosted, or a sentence whose subject is the
# role. Never the bare word, since "all gates passed", "dead link" and "closed captions" are ordinary
# things for a live dossier to say, and reading them as dead hides an unsent application from every
# check below. "passed" is the most exposed word, so it counts only on a status line of its own, a
# dated line, an upper-case heading, or as "passed on this role".
_DEAD_WORD = r"(?:rejected|withdrawn|closed|dead|ghosted)"
_DEAD_START = r"^[ \t>*_#\-]*(?:[^\w\s]+[ \t]*)?"
_DEAD_END = r"[*_` \t]*(?:$|[.,;(\u2013\u2014]|-[ \t]|:?[ \t]*20\d\d-\d\d-\d\d|on[ \t]+20\d\d-)"
_NOT_IF = r"(?<!\bnot )(?<!never )(?<!\bif )(?<!when )(?<!once )(?<!unless )"
_NOT_IF_DET = r"(?<!\bif the )(?<!when the )(?<!once the )(?<!\bif this )(?<!when this )(?<!once this )"
_STATUS_LABEL = (_DEAD_START + r"(?:(?:current|application|final|dossier|role)[ \t]+)?(?:status|outcome)\b"
                 r"[*_` \t]*[:=\-\u2013\u2014]+[*_` \t]*")
DEAD = re.compile(
    _STATUS_LABEL + r"[^\n]{0,40}?" + _NOT_IF + r"\b" + _DEAD_WORD + r"\b"
    r"|" + _STATUS_LABEL + r"(?:[^\w\s]+[ \t]*)?passed\b(?=" + _DEAD_END + r"|[ \t]+on\b)"
    r"|" + _DEAD_START + _DEAD_WORD + r"\b(?=" + _DEAD_END + r")"
    r"|" + _DEAD_START + r"passed[ \t]+(?:on[ \t]+)?20\d\d-\d\d-\d\d"
    r"|^#{1,6}[ \t]*(?:[^\w\s]+[ \t]*)?(?-i:PASSED)\b(?=" + _DEAD_END + r"|[ \t]+on\b)"
    r"|" + _NOT_IF + r"\b(?:rejected|withdrawn|closed|ghosted)\b[*_`]*[ \t]*(?:on[ \t]+)?[:\-]?[ \t]*20\d\d-\d\d-\d\d"
    r"|" + _NOT_IF + _NOT_IF_DET + r"\b(?:(?:this|the|my|our)[ \t]+)?"
    r"(?:dossier|application|candidacy|role|posting|job|req|requisition|opening|position)s?[ \t]+"
    r"(?:(?:is|was|has been|got|went|now|already)[ \t]+){0,2}" + _DEAD_WORD + r"\b(?![-\s]*(?:loop|door|caption|beta))"
    r"|\bpassed on (?:(?:this|that|the)[ \t]+(?:role|job|posting|opening|position|req|one|company|offer)|it)\b",
    re.I | re.M)
# On a line that already carries a dated submission marker the question is narrower (was this a
# submission that later died?), so the bare words count there, except a check that "passed".
_SUBMIT_LINE_DEAD = re.compile(
    r"\brejected\b|\bwithdrawn\b|\bclosed\b|\bdead\b|\bghosted\b|\bpassed\s+on\b|\bpassed\s+20\d\d", re.I)


def _visible(text: str) -> str:
    """A dossier as its reader sees it. The starter README's comment explains what to do "when this
    dossier is dead (rejected/withdrawn)", and a status check must not read that as the status."""
    return re.sub(r"(?s)<!--.*?-->", "", text)


# A RECRUITER RÉSUMÉ-SEND is a legitimate terminal state that is NOT a portal application: an inbound
# recruiter asks for a résumé, you send it, and there is no form and no cover-letter field at all.
# Such a dossier has a rendered résumé PDF but will never have an "applied" tracker row or a cover
# PDF, so ready-but-never-sent and cover-missing both false-fire on it. A DATED "résumé sent" record
# is the honest, hard-to-fabricate signal it was actually sent.
_RESUME_SENT = re.compile(r"r[ée]sum[ée]\s+sent\b\s*[:\-\u2014]?\s*(?:on\s+)?20\d\d-\d\d-\d\d", re.I)

# EXAMPLE-*/TEMPLATE-* dossiers are scaffolding (verify_claims.py's own fixture, and the blank
# starter copy-from), never a real application. Every check below that sweeps applications/* for
# things that were "supposed to be sent" must skip these, or it fails forever on a fresh clone for
# work nobody ever intended to submit.
SCAFFOLD_DOSSIER_PREFIXES = ("EXAMPLE-", "TEMPLATE-")


def is_scaffold_dossier(folder_name: str) -> bool:
    return folder_name.startswith(SCAFFOLD_DOSSIER_PREFIXES)


@dataclass
class Finding:
    severity: str
    kind: str
    what: str
    why: str

    def render(self) -> str:
        return f"  [{self.severity}] {self.kind}\n      {self.what}\n      → {self.why}"


def sh(cmd: list[str]) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, timeout=20)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as e:
        return -1, f"{type(e).__name__}: {e}"



def ready_but_never_sent() -> list[Finding]:
    """A finished résumé PDF that never reached an employer.

    This is often the most expensive habit in a job search: dossier-building feels like progress
    because it's tractable and ends in a visible artifact; applying is ambiguous and higher-friction.
    A session can produce five dossiers and zero applications and honestly feel productive.
    """
    # The tracker is the repo's designated source of truth for status (CLAUDE.md §9, kept live as a
    # reflex), so ask IT whether an application went out, don't infer it from prose. A dossier's own
    # notes can describe which résumé VERSION went out without being a dated submission record, and
    # the tracker may already correctly say applied/rejected, and a gate that argues with the source of
    # truth instead of deferring to it is the gate that's wrong.
    sent_folders = set()
    tracker = REPO / "pipeline" / "tracker.html"
    if tracker.is_file():
        src = plain_quotes(tracker.read_text(encoding="utf-8", errors="replace"))
        for rec in re.split(r"\n\s*\{", src):
            fm = re.search(r'folder:\s*"(applications/[^"]+)"', rec)
            sm = re.search(r'status:\s*"([^"]+)"', rec)
            if fm and sm and sm.group(1) in {"applied", "rejected", "interview", "offer", "passed", "ghosted"}:
                sent_folders.add(fm.group(1).rstrip("/"))

    out: list[Finding] = []
    for pdf in sorted(REPO.glob("applications/*/resume/*.pdf")):
        d = pdf.parent.parent
        if is_scaffold_dossier(d.name):
            continue
        if f"applications/{d.name}" in sent_folders:
            continue
        app = d / "application.md"
        readme = d / "README.md"
        blob = ""
        for f in (app, readme):
            if f.is_file():
                blob += _visible(f.read_text(encoding="utf-8", errors="replace"))
        if not blob:
            # A rendered résumé with NO application.md and NO README is MORE suspicious, not less:
            # it means no record of this application exists anywhere. The first version of this
            # check did `continue` here and so skipped two of the eight idle dossiers, failing
            # open on the strongest signal it had. Absence of a record is a finding.
            out.append(Finding(
                "HIGH", "ready-but-never-sent",
                f"{d.name}: has a rendered résumé PDF and NO application.md or README.md at all",
                "no record exists that this was ever sent, or ever will be. §13.3 requires both."))
            continue
        if SUBMITTED.search(blob) or DEAD.search(blob) or _RESUME_SENT.search(blob):
            continue
        out.append(Finding(
            "HIGH", "ready-but-never-sent", f"{d.name}: has a rendered résumé PDF, no submit recorded",
            "finished work sitting idle. §0: progress is interviews booked, not artifacts produced."))
    return out


def _tracker_dead_folders() -> set[str]:
    """Dossier folder names whose tracker row says the application is over. The tracker is the source
    of truth for status, so a dead row is dead whatever the dossier's prose says."""
    dead: set[str] = set()
    tracker = REPO / "pipeline" / "tracker.html"
    if tracker.is_file():
        src = plain_quotes(tracker.read_text(encoding="utf-8", errors="replace"))
        for rec in re.split(r"\n\s*\{", src):
            fm = re.search(r'folder:\s*"applications/([^"/]+)', rec)
            sm = re.search(r'status:\s*"([^"]+)"', rec)
            if fm and sm and sm.group(1) in {"rejected", "passed", "withdrawn", "closed", "ghosted"}:
                dead.add(fm.group(1))
    return dead


FACTS_FILE = "knowledge-base/00-facts.md"
CANON_FILE = "scripts/canon.py"
CANON_ENTRY = r'^[[:space:]]*"(id|pattern)":'
FACT_LINE = re.compile(r"^- \*\*F-")


def _fact_text(line: str) -> str:
    """An F- line's fact text: HTML comments removed, whitespace collapsed."""
    return " ".join(re.sub(r"<!--.*?-->", "", line).split())


def _fact_commit(depth: int = 60, purge_only: bool = False) -> tuple[int, str] | None:
    """(time, sha) of the newest commit whose 00-facts.md diff touched a fact: a `- **F-` line, or a
    line inside a fenced block under `## 9. Machine block`. Returns None when 00-facts.md is absent
    or the folder is not a git repo. With purge_only=True, adding `- **F-` lines outside `## 9.`
    does not count because it retires nothing a built PDF already says."""
    if not (REPO / FACTS_FILE).is_file():
        return None
    rc, out = sh(["git", "log", f"-n{depth}", "--format=@@COMMIT %ct %h", "-p", "-U100000", "--", FACTS_FILE])
    if rc != 0:
        return None
    for chunk in out.split("@@COMMIT ")[1:]:
        lines = chunk.splitlines()
        head = lines[0].split()
        state = {"-": [False, False], "+": [False, False]}   # per side: [inside ## 9., inside a fence]
        body = False
        gone: Counter = Counter()
        came: Counter = Counter()
        came9: set = set()
        hit = False
        for ln in lines[1:]:
            if ln.startswith("@@"):
                body = True
                continue
            if not body or not ln or ln[0] not in " +-":
                continue
            text, sides = ln[1:], ("-", "+") if ln[0] == " " else (ln[0],)
            for sd in sides:
                st = state[sd]
                if text.startswith("## "):
                    st[0], st[1] = text.startswith("## 9."), False
                fence = st[0] and text.startswith("```")
                if ln[0] != " ":
                    if FACT_LINE.match(text):
                        norm = _fact_text(text)
                        if ln[0] == "-":
                            gone[norm] += 1
                        else:
                            came[norm] += 1
                            if st[0]:
                                came9.add(norm)
                    elif st[0] and (st[1] or fence):
                        hit = True
                if fence:
                    st[1] = not st[1]
            if hit:
                break
        removed, added = gone - came, came - gone
        if hit or removed or any(not purge_only or n in came9 for n in added):
            return int(head[0]), head[1]
    return None


def _unsent_dossiers() -> list[Path]:
    """Dossiers with a rendered résumé PDF that never went out (skipping scaffold dossiers and HTML comments)."""
    sent = set()
    tracker = REPO / "pipeline" / "tracker.html"
    if tracker.is_file():
        for rec in re.split(r"\n\s*\{", plain_quotes(tracker.read_text(encoding="utf-8", errors="replace"))):
            fm = re.search(r'folder:\s*"(applications/[^"]+)"', rec)
            sm = re.search(r'status:\s*"([^"]+)"', rec)
            if fm and sm and sm.group(1) in {"applied", "rejected", "interview", "offer", "passed", "ghosted"}:
                sent.add(fm.group(1).rstrip("/"))
    out = []
    for d in sorted({p.parent.parent for p in REPO.glob("applications/*/resume/*.pdf")}):
        if is_scaffold_dossier(d.name) or f"applications/{d.name}" in sent:
            continue
        blob = "".join(_visible(f.read_text(encoding="utf-8", errors="replace"))
                       for f in (d / "application.md", d / "README.md") if f.is_file())
        if blob and (SUBMITTED.search(blob) or DEAD.search(blob) or _RESUME_SENT.search(blob)):
            continue
        out.append(d)
    return out


_PDF_PATHS = ("applications/x/resume/x.pdf", "applications/x/cover-letter/x.pdf")


def _canon_added(sha: str) -> list[dict] | None:
    """Whole new RETIRED entries added by a canon.py commit, or None if it edits/removes any entry."""
    rc, diff = sh(["git", "show", "-U0", "--format=", sha, "--", CANON_FILE])
    if rc != 0:
        return None
    entries: list[dict] = []
    cur: dict | None = None
    for ln in diff.splitlines():
        if ln.startswith("@@"):
            cur = None
            continue
        if ln.startswith(("+++", "---")):
            continue
        if ln.startswith("-") and re.search(r'"(?:id|pattern)":', ln):
            return None
        if not ln.startswith("+"):
            continue
        txt = ln[1:]
        m = re.search(r'"id":\s*(?:"([^"]*)")?', txt)
        if m:
            cur = {"id": m.group(1) or None, "scope": None, "scope_any": None}
            entries.append(cur)
        elif cur is None:
            if re.search(r'"pattern":', txt):
                return None
            continue
        m = re.search(r'"scope":\s*"([^"]*)"', txt)
        if m:
            cur["scope"] = m.group(1)
        m = re.search(r'"scope_any":\s*\(([^)]*)\)', txt)
        if m:
            cur["scope_any"] = re.findall(r'"([^"]*)"', m.group(1))
    return entries or None


def _canon_commit_misses_pdfs(sha: str) -> bool:
    """True only when a canon.py commit only adds entries scoped away from résumé/cover paths."""
    entries = _canon_added(sha)
    if not entries:
        return False

    def reaches(e: dict, p: str) -> bool:
        return not (e["scope"] and e["scope"] not in p) and not (e["scope_any"] and not any(s in p for s in e["scope_any"]))
    return not any(reaches(e, p) for e in entries for p in _PDF_PATHS)


def _canon_registry() -> dict | None:
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import canon
        return {e.get("id"): e for e in canon.RETIRED}
    except Exception:
        return None


def _canon_marks(depth: int = 40) -> tuple[tuple[int, str] | None, list[tuple[int, str, list[str]]]]:
    """Walk canon.py registry commits newest first: returns (time mark, pure additions newer than it)."""
    if not (REPO / CANON_FILE).is_file():
        return None, []
    rc, out = sh(["git", "log", f"-n{depth}", "--format=%ct %h", "-E", "-G", CANON_ENTRY, "--", CANON_FILE])
    if rc != 0:
        return None, []
    registry = _canon_registry()
    adds: list[tuple[int, str, list[str]]] = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) != 2 or not parts[0].isdigit() or _canon_commit_misses_pdfs(parts[1]):
            continue
        entries = _canon_added(parts[1])
        ids = [e["id"] for e in entries or []]
        if entries and registry is not None and all(i and i in registry for i in ids):
            adds.append((int(parts[0]), parts[1], ids))
            continue
        return (int(parts[0]), parts[1]), adds
    return None, adds


def _canon_mark(depth: int = 40) -> tuple[int, str] | None:
    return _canon_marks(depth)[0]


_PDF_TEXT: dict[tuple[str, int, int], str | None] = {}
_PDF_NORM: dict[tuple[str, int, int], str] = {}
_PDF_HITS: dict[tuple[str, int, int, str], set] = {}


def _pdf_text(pdf: Path) -> str | None:
    """The PDF's text via PyMuPDF, cached per path/mtime/size; None if unreadable or PyMuPDF absent."""
    st = pdf.stat()
    key = (str(pdf), st.st_mtime_ns, st.st_size)
    if key not in _PDF_TEXT:
        try:
            import fitz  # PyMuPDF
            with fitz.open(str(pdf)) as doc:
                _PDF_TEXT[key] = "\n".join(pg.get_text() for pg in doc)
        except Exception:
            _PDF_TEXT[key] = None
    return _PDF_TEXT[key]


def _pdf_carries(pdf: Path, rel_html: str, ids: list[str]) -> list[str] | None:
    """Added canon rule ids asserted by this PDF's text, or None if text/canon cannot be read."""
    text = _pdf_text(pdf)
    if text is None:
        return None
    st = pdf.stat()
    key = (str(pdf), st.st_mtime_ns, st.st_size, rel_html)
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import canon
        reg = {e.get("id"): e for e in canon.RETIRED}
        if key[:3] not in _PDF_NORM:
            _PDF_NORM[key[:3]] = canon.normalise(text)[0]
        norm = _PDF_NORM[key[:3]]
        if not any(re.search(reg[i]["pattern"], norm, re.I) for i in ids):
            return []
        if key not in _PDF_HITS:
            _PDF_HITS[key] = {f.rule_id for f in canon.scan_text(rel_html, text)}
    except Exception:
        return None
    return [i for i in ids if i in _PDF_HITS[key]]


RERENDER_STAMP = re.compile(
    r"re-rendered byte-identical @(\d{9,11}) ((?:resume|cover-letter)/[^\n]+?\.pdf) "
    r"sha256:([0-9a-f]{16})\b"
)


def stale_after_purge() -> list[Finding]:
    """Flag unsent dossier résumé/cover PDFs rendered before a fact edit in 00-facts.md, an edited/removed
    canon.py RETIRED entry, or a newly added RETIRED entry whose pattern the PDF text asserts.
    A matching `re-rendered byte-identical @<epoch> <subpath> sha256:<16 hex>` line in README.md clears it."""
    cm, adds = _canon_marks()
    marks = [(cm[0], cm[1], "canon registry")] if cm else []
    fc = _fact_commit(purge_only=True)
    if fc:
        marks.append((fc[0], fc[1], "a fact in " + FACTS_FILE))
    tmark = max(marks) if marks else None
    adds = [a for a in adds if not tmark or a[0] > tmark[0]]
    if not tmark and not adds:
        return []
    dossiers = _unsent_dossiers()
    if not dossiers:
        return []
    pdfs = {d: sorted(list(d.glob("resume/*.pdf")) + list(d.glob("cover-letter/*.pdf"))) for d in dossiers}
    oldest = min([a[0] for a in adds] + ([tmark[0]] if tmark else []))
    _, log = sh(["git", "log", f"--since=@{oldest}", "--format=@@ %ct", "--name-only", "--",
                 ":(glob)applications/*/resume/*.pdf", ":(glob)applications/*/cover-letter/*.pdf"])
    committed: dict[str, int] = {}
    t = 0
    for ln in log.splitlines():
        if ln.startswith("@@ "):
            t = int(ln[3:])
        elif ln.strip():
            committed[ln.strip()] = max(committed.get(ln.strip(), 0), t)
    recent = [str(p.relative_to(REPO)) for ps in pdfs.values() for p in ps if p.stat().st_mtime >= oldest]
    dirty_set = set()
    if recent:
        _, dirty = sh(["git", "status", "--porcelain", "-uall", "--", *recent])
        dirty_set = {ln[3:].strip().strip('"') for ln in dirty.splitlines() if ln.endswith(".pdf")}
    out: list[Finding] = []
    for d in dossiers:
        readme = d / "README.md"
        stamps = RERENDER_STAMP.findall(readme.read_text(encoding="utf-8", errors="replace")) if readme.is_file() else []
        timed, carried = [], []
        for pdf in pdfs[d]:
            rel = str(pdf.relative_to(REPO))
            sub = pdf.parent.name + "/" + pdf.name

            def older(when: int) -> bool:
                if committed.get(rel, 0) >= when or (rel in dirty_set and pdf.stat().st_mtime >= when):
                    return False
                return not any(int(ep) >= when and name == sub
                               and hashlib.sha256(pdf.read_bytes()).hexdigest()[:16] == h for ep, name, h in stamps)
            if tmark and older(tmark[0]):
                timed.append(sub)
                continue
            html = f"applications/{d.name}/" + ("resume/resume.html" if pdf.parent.name == "resume"
                                                 else "cover-letter/cover-letter.html")
            for when, sha, ids in adds:
                if not older(when):
                    continue
                hit = _pdf_carries(pdf, html, ids)
                if hit is None:
                    carried.append(f"{sub} (unreadable, rendered before canon registry changed ({sha}))")
                    break
                if hit:
                    carried.append(f"{sub} (carries retired `{'`, `'.join(hit)}`, added in {sha})")
                    break
        parts = []
        if timed:
            parts.append(f"{', '.join(timed)} rendered before {tmark[2]} changed ({tmark[1]})")
        parts.extend(carried)
        if parts:
            out.append(Finding(
                "MEDIUM", "stale-after-purge",
                f"{d.name}: " + "; ".join(parts),
                "re-render and re-gate before sending: the change may retire a line this PDF still carries."))
    return out


def resume_fails_gate(gate=None) -> list[Finding]:
    """Flag unsent dossier résumé PDFs that fail resume_gate (uses check_cached when present, else check_pdf)."""
    pdfs = [p for d in _unsent_dossiers() for p in sorted((d / "resume").glob("*.pdf"))]
    if not pdfs:
        return []
    if gate is None:
        import resume_gate
        gate = getattr(resume_gate, "check_cached", None) or (
            lambda ps: [resume_gate.check_pdf(p) for p in ps]
        )
    out: list[Finding] = []
    for pdf, f in zip(pdfs, gate(pdfs) if pdfs else []):
        if f and f.is_fail():
            out.append(Finding(
                "HIGH", "resume-fails-gate",
                f"{pdf.parent.parent.name}: {pdf.name} fails resume_gate: {f.problems[0][:140]}",
                "rebuild it from resume/resume.html before filling or sending, or mark the dossier dead."))
    return out


OUTBOUND = ("application.md", "cover-letter/cover-note.md", "cover-letter/short-message.md",
            "resume/resume.html", "resume/tailoring.md")


def _changed_at(rel: str) -> int | None:
    """File mtime if uncommitted edits exist, else time of the newest commit that added a line."""
    p = REPO / rel
    if not p.is_file():
        return None
    _, st = sh(["git", "status", "--porcelain", "--", rel])
    if st.strip():
        return int(p.stat().st_mtime)
    rc, log = sh(["git", "log", "--format=@%ct", "--numstat", "--", rel])
    ct = None
    for line in log.splitlines() if rc == 0 else []:
        if line.startswith("@"):
            ct = line[1:].strip()
        elif ct and line.strip() and line.split("\t")[0] not in ("0", "-"):
            return int(ct)
    return int(p.stat().st_mtime)


def outbound_older_than_map() -> list[Finding]:
    """In an unsent dossier with a jd-map.md, flag OUTBOUND files older than jd-map.md or newest 00-facts change."""
    fc = _fact_commit()
    out: list[Finding] = []
    for d in _unsent_dossiers():
        if not (d / "jd-map.md").is_file():
            continue
        base = f"applications/{d.name}/"
        mapped = _changed_at(base + "jd-map.md") or 0
        stale = []
        no_cover = _safe_cover_slot(d) == "none"
        for rel in OUTBOUND:
            if no_cover and rel.startswith("cover-letter/"):
                continue
            t = _changed_at(base + rel)
            if t is None:
                continue
            why = [w for w, ok in (("jd-map.md", t < mapped), (f"00-facts ({fc[1]})" if fc else "", bool(fc) and t < fc[0]))
                   if ok]
            if why:
                stale.append(f"{rel} (older than {' and '.join(why)})")
        if stale:
            out.append(Finding(
                "HIGH", "outbound-older-than-map",
                f"{d.name}: {'; '.join(stale)}",
                "re-derive it from jd-map.md or add a dated 're-checked against jd-map.md' line before handoff."))
    return out


MASTER_REVIEW = "resume/master-review.md"
_MASTER_SHA = re.compile(r"^master sha256:\s*([0-9a-f]{64})\s*$", re.M)


def master_review_note() -> str | None:
    """Optional note when resume/master-review.md is missing or stale against resume/resume.html.
    Never blocks or refuses (exit 0 unaffected)."""
    master = REPO / "resume" / "resume.html"
    if not master.is_file():
        return None
    want = hashlib.sha256(master.read_bytes()).hexdigest()
    rev = REPO / MASTER_REVIEW
    m = _MASTER_SHA.search(rev.read_text(encoding="utf-8", errors="replace")) if rev.is_file() else None
    if m and m.group(1) == want:
        return None
    if not rev.is_file():
        what = f"{MASTER_REVIEW} is missing"
    elif not m:
        what = f"{MASTER_REVIEW} records no 'master sha256:' line"
    else:
        what = f"{MASTER_REVIEW} reviewed master {m.group(1)[:12]}; resume/resume.html is now {want[:12]}"
    return f"master review (optional note): {what} (run /wave master-review to refresh it)."


def _safe_cover_slot(d: Path) -> str:
    """Read application.md's `Cover slot:` marker via fill_ready.cover_slot when available, else 'unknown'."""
    try:
        from fill_ready import cover_slot
    except (ImportError, AttributeError):
        return "unknown"
    try:
        return cover_slot(d)
    except Exception:
        return "unknown"


def cover_missing() -> list[Finding]:
    """A dossier with a rendered résumé PDF but NO cover-letter PDF, where the application can carry one.

    A cover is written whenever application.md's `Cover slot:` is not `none` (`unknown` or no marker
    writes one). Dead dossiers, scaffold dossiers, and recruiter résumé-sends are exempt.
    """
    out: list[Finding] = []
    dead_folders = _tracker_dead_folders()
    for pdf in sorted(REPO.glob("applications/*/resume/*.pdf")):
        d = pdf.parent.parent
        if is_scaffold_dossier(d.name) or d.name in dead_folders:
            continue
        blob = ""
        for f in (d / "application.md", d / "README.md"):
            if f.is_file():
                blob += _visible(f.read_text(encoding="utf-8", errors="replace"))
        if DEAD.search(blob) or _RESUME_SENT.search(blob):
            continue
        cover_dir = d / "cover-letter"
        covers = list(cover_dir.glob("*.pdf")) if cover_dir.is_dir() else []
        if not covers and _safe_cover_slot(d) != "none":
            out.append(Finding(
                "HIGH", "cover-missing",
                f"{d.name}: has a résumé PDF but NO cover-letter PDF",
                "a cover letter PDF is expected whenever application.md's `Cover slot:` is not `none`. "
                "Render and gate the cover BEFORE the form is filled."))
    return out


def _norm_ats_url(u: str) -> str:
    """Normalize an ATS apply/JD URL to a comparison key: host+path, no scheme/query/fragment.

    The tracker holds real malformed URLs a prior session wrote (`job-job-boards.greenhouse.io`),
    and the same Greenhouse req is reachable at both `boards.greenhouse.io` and
    `job-boards.greenhouse.io`. Collapse those so two records of the SAME posting compare equal.
    """
    if not u:
        return ""
    u = u.strip().lower()
    u = re.sub(r"^https?://", "", u)
    # The job id can live in the QUERY (a company page that embeds its hiring system: /jobs/search?gh_jid=1234567).
    # Stripping the whole query would make every posting on that page one key. Keep a query id when the path
    # carries no id of its own.
    qid = re.search(r"[?&](?:gh_jid|jid|jobid|job_id|token)=([0-9a-z-]{5,})", u)
    path = re.sub(r"[?#].*$", "", u)
    if qid and not re.search(r"\d{3,}|[0-9a-f]{8}-[0-9a-f]{4}", path):
        path = path.rstrip("/") + "/jid-" + qid.group(1)
    u = path.rstrip("/")
    # Collapse every Greenhouse board-host variant to one token in a SINGLE pass. Two sequential
    # str.replace()s cannot: "job-boards.greenhouse.io" contains "boards.greenhouse.io", so replacing
    # the latter re-introduces the "job-job-" typo it was meant to remove (the selftest caught this).
    u = re.sub(r"(?:job-)*boards\.greenhouse\.io", "greenhouse.io", u)
    return u


# A dedup key is only meaningful for a JOB-SPECIFIC apply/JD URL. A shared login page, a generic
# careers landing page, or a free-text placeholder is NOT a req, so keying on it collides unrelated
# companies and shouts "do NOT re-apply" at genuinely-new roles: lost applications, the exact harm
# this file exists to prevent. In real use this produced false "already applied" HIGHs from three
# shapes: a shared authentication/login page used identically by many otherwise-unrelated postings
# on the same platform (a job board's own applicant login page is the common case),
# a free-text recruiter placeholder written in place of a real apply URL, and a bare
# generic /careers landing page shared by two different roles at two different companies. A
# non-req value returns "" and makes no dedup claim.
_LOGINISH = re.compile(r"(?:^|/)(?:authenticate|login|signin|sign-in|sso|account)(?:/|$)", re.I)
_GENERIC_LANDING = re.compile(
    r"/(?:careers|jobs|about-us/careers|about/careers|company/careers|work-with-us|opportunities)/?$", re.I)
_REQ_ID_SIGNAL = re.compile(
    r"\d{5,}"                                                           # long numeric id (Greenhouse/Lever/Workday)
    r"|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"    # Ashby/Lever uuid
    r"|\br-?\d{3,}\b|\bjr\d{3,}\b"                                      # e.g. R-100234 / JR55019 requisitions
    r"|gh_jid|/jobs?/[^/]|/postings?/[^/]|/job-detail"                 # a specific ATS posting path
    r"|ashbyhq\.com/[^/]+/[^/]|lever\.co/[^/]+/[^/]",                   # org + a posting segment
    re.I)


def _req_key(u: str) -> str:
    """A comparison key ONLY for a job-specific apply/JD URL; '' for anything shared or non-req."""
    raw = (u or "").strip()
    if not raw or " " in raw:
        return ""                      # a normalized URL never contains a space (kills free-text)
    k = _norm_ats_url(raw)             # strips scheme/query/fragment, lowercases
    if not k or "/" not in k:
        return ""                      # a bare host is a landing page, not a specific req
    if _LOGINISH.search(k) or _GENERIC_LANDING.search(k):
        return ""                      # a shared auth page or a generic careers/jobs landing page
    if not _REQ_ID_SIGNAL.search(k):
        return ""                      # no job/req id means not specific enough to claim a duplicate
    return k


def duplicate_application() -> list[Finding]:
    """A fill-ready dossier that points at a req you have ALREADY applied to.

    Applying twice to the same posting wastes an application slot and reads to a recruiter as
    spray-and-pray. A board sweep that dedupes only on company+title can miss this if the same
    posting gets re-surfaced as a "fresh lead" under a slightly different URL. So the authoritative
    key here is the req URL (its ATS job id); company+title is a weaker secondary signal (one
    company posts many distinct roles), reported only at MEDIUM.
    """
    tracker = REPO / "pipeline" / "tracker.html"
    if not tracker.is_file():
        return []
    src = plain_quotes(tracker.read_text(encoding="utf-8", errors="replace"))

    APPLIED = {"applied", "rejected", "passed", "interview", "offer", "ghosted"}
    applied_url: dict[str, tuple[str, str, str]] = {}
    applied_cr: dict[tuple[str, str], tuple[str, str, str]] = {}
    # every req key seen under one company+title, so a same-title row on a DIFFERENT, known req is not a
    # duplicate (a large employer posts many openings under one title).
    applied_cr_keys: dict[tuple[str, str], list[str]] = {}
    rows: list[dict] = []
    for rec in re.split(r"\n\s*\{", src):
        co = re.search(r'co:\s*"([^"]*)"', rec)
        role = re.search(r'role:\s*"([^"]*)"', rec)
        st = re.search(r'status:\s*"([^"]*)"', rec)
        if not (co and role and st):
            continue
        ap = re.search(r'apply:\s*"([^"]*)"', rec)
        jd = re.search(r'jd:\s*"([^"]*)"', rec)
        fl = re.search(r'folder:\s*"(applications/[^"]+)"', rec)
        row = {"co": co.group(1), "role": role.group(1), "status": st.group(1),
               "apply": ap.group(1) if ap else "", "jd": jd.group(1) if jd else "",
               "folder": fl.group(1).rstrip("/") if fl else ""}
        rows.append(row)
        if row["status"] in APPLIED:
            for u in (row["apply"], row["jd"]):
                k = _req_key(u)
                if k:
                    applied_url[k] = (row["co"], row["role"], row["status"])
            applied_cr[(row["co"].lower().strip(), row["role"].lower().strip())] = (
                row["co"], row["role"], row["status"])
            applied_cr_keys.setdefault((row["co"].lower().strip(), row["role"].lower().strip()), []).append(
                _req_key(row["apply"]) or _req_key(row["jd"]))

    out: list[Finding] = []
    for row in rows:
        # Only rows we might still act on: fill-ready (active) or an un-worked lead with a dossier.
        if row["status"] not in {"active", "lead"} or not row["folder"]:
            continue
        key = _req_key(row["apply"]) or _req_key(row["jd"])
        hit = applied_url.get(key) if key else None
        if hit:
            out.append(Finding(
                "HIGH", "duplicate-application",
                f'{row["folder"]} → a req ALREADY {hit[2]}: {hit[0]} / {hit[1]} (same apply URL)',
                "same posting twice wastes a slot and reads as spray-and-pray; do NOT re-apply "
                "If it is genuinely a different req, the apply URL is wrong; fix it."))
            continue
        crhit = applied_cr.get((row["co"].lower().strip(), row["role"].lower().strip()))
        other_keys = applied_cr_keys.get((row["co"].lower().strip(), row["role"].lower().strip()), [])
        if crhit and key and other_keys and all(k and k != key for k in other_keys):
            crhit = None  # same title, but every earlier row is a known, different req: a new posting
        if crhit:
            out.append(Finding(
                "MEDIUM", "duplicate-application",
                f'{row["folder"]}: {row["co"]} / {row["role"]} matches an already-{crhit[2]} row by '
                "company+title (apply URLs differ)",
                "likely the same posting re-listed, or a real second role; confirm the two apply "
                "URLs are different reqs before applying."))
    return out


def status_contradicts_itself() -> list[Finding]:
    """A dossier that asserts both a real submission and NOT-APPLIED, in either order.

    A wave reads a dossier's status to rank what to work on, so a dossier that says NOT APPLIED
    somewhere and SUBMITTED somewhere else gets re-worked, or worse, re-applied. This check is
    whole-document and bidirectional (not a fixed header-vs-body split), since in real use both
    arrangements occur: a stale NOT-APPLIED marker left near the top after a later submission, or
    a dated submission banner added near the top while an older status row below still reads
    NOT-APPLIED.

    DEAD dossiers (tracker status rejected/passed/withdrawn/closed) are EXEMPT: a wave never
    re-works them and CLAUDE.md §13.8 rule 3 makes them read-only forever, so an internal header/body
    disagreement there is harmless to the one decision this check protects, while flagging a defect
    that is by-rule unfixable just trains agents to scroll past a red gate. A rejected dossier whose
    header still says "active" and a passed one whose body still reads "in progress" are the standing
    examples of the shape this exemption covers.
    """
    dead_folders = _tracker_dead_folders()

    out: list[Finding] = []
    for f in sorted(REPO.glob("applications/*/README.md")) + sorted(REPO.glob("applications/*/application.md")):
        if f.parent.name in dead_folders or is_scaffold_dossier(f.parent.name):
            continue
        text = _visible(f.read_text(encoding="utf-8", errors="replace"))
        # BIDIRECTIONAL, whole-doc. A head/body split only catches NOT-APPLIED-in-header +
        # SUBMITTED-in-body. In real use a fill wave can produce the REVERSE just as easily: a
        # dated "applied" banner near the top while a status ROW further down still reads "NOT YET
        # APPLIED, prepared earlier", or a shape where both markers sit in the same short header
        # a 12-line head/body split can't separate. A dossier that asserts BOTH a real submission
        # and NOT-APPLIED is contradicting itself in EITHER arrangement; a wave reads it to decide
        # what to (re-)work. `_SELF_NOT_APPLIED` (not the looser `NOT_APPLIED`) keeps this from
        # firing on prose ABOUT a sibling req or a correction timeline (see its own comment).
        sub = SUBMITTED.search(text)
        naa = _SELF_NOT_APPLIED.search(text)
        if sub and naa and text[:sub.start()].count("\n") != text[:naa.start()].count("\n"):
            out.append(Finding(
                "HIGH", "status-contradiction",
                f"{f.parent.name}/{f.name}: asserts BOTH a submission and 'NOT APPLIED'",
                "one is stale. Make the status say one thing: applied? drop the NOT-APPLIED row; "
                "not applied? drop the submission banner. A wave reads this to decide what to work on."))
    return out


# A REAL, dated submission record, deliberately TIGHTER than the module-level SUBMITTED that
# ready_but_never_sent uses. That one anchors on "a date OR a by-hand marker OR ✅ somewhere near
# the word", which can misread "To be submitted by hand once it's ready" (a genuinely UNSENT
# dossier) as a submission, because that marker sits in its window. For a check that will FLIP
# a tracker row that governs the §0 count, that false positive is unacceptable, so this requires
# SUBMITTED (or "Applied on") to be immediately followed by an ISO date, and refuses a future lead-in.
_SUB_DATED = re.compile(
    r"\bSUBMITTED\b\s*(?:on\b\s*)?[:\-\u2014]?\s*20\d\d-\d\d-\d\d"
    r"|\bApplied on:?\**\s*20\d\d-\d\d-\d\d"
    r"|\bapplied_on\s*:\s*20\d\d-\d\d-\d\d", re.I)
_FUTURE_LEADIN = re.compile(
    r"\b(?:to be|will be|once|after|before this is|not yet|going to|plan(?:ned)? to)\b", re.I)


def _own_status_line(blob: str, m) -> bool:
    """True when the dated marker sits at the START of its own line's meaningful content, a
    heading/status line the dossier declares about ITSELF ('## ✅ SUBMITTED 2031-05-14 by hand',
    '**Status: SUBMITTED …**', '**Applied on:** …'), NOT a submission attributed to a SIBLING role
    in mid-sentence prose.

    A dossier that cross-references a sibling role in prose can carry that sibling's own dated
    submission mid-sentence: '(the weekday post, submitted 2031-05-24)', or
    'the Tulsa depot opening, SUBMITTED 2031-05-14. **This** one is the Reno depot.' Every such
    marker is buried MID-LINE inside a reference to a DIFFERENT role; every REAL submission record
    BEGINS its line with the marker (a `##`/`**Status:` heading). Anchoring to the line start
    separates the two.
    """
    ls = blob.rfind("\n", 0, m.start()) + 1
    prefix = blob[ls:m.start()]
    # strip leading markdown / list / quote / emoji decoration
    p = re.sub(r"^[\s>#*_`·•\-✅🟢🔴🟡🎯]+", "", prefix)
    # an optional "Status:" / "Status \u2014" label may precede the marker on its own status line
    p = re.sub(r"^status\s*[:\-\u2014]\s*[*_`✅🟢🔴🟡\s]*", "", p, flags=re.I)
    return p == ""


def _dated_submission(blob: str):
    """The first REAL dated-submission marker in a dossier, or None.

    A submission record here is a heading or status line carrying a date: '✅ SUBMITTED 2031-05-24
    by hand', '**Applied on:** 2031-04-11', 'applied_on: 2031-04-12'. Future-tense prose ('To be
    submitted by hand once it's ready') is not one, so a ~24-char future lead-in vetoes the match;
    and a SIBLING role's submission mentioned in this dossier's prose is not one either, so the
    marker must sit at the start of its own status/heading line (`_own_status_line`).
    """
    for m in _SUB_DATED.finditer(blob):
        if _FUTURE_LEADIN.search(blob[max(0, m.start() - 24):m.start()]):
            continue
        if not _own_status_line(blob, m):
            continue
        # A submission marker on a line that ALSO records rejected/withdrawn/closed/passed/dead is
        # describing a DEAD role, a sibling thread, or a submit-then-reject, never an undercount to
        # flip to "applied". A dossier can restate its own dead sibling's status line-start as
        # "**Submitted 2031-03-04, rejected 2031-03-09.** Dead, read-only, not touched again", which the
        # line-start anchor alone would misread as a live submission.
        ls = blob.rfind("\n", 0, m.start()) + 1
        le = blob.find("\n", m.end())
        if _SUBMIT_LINE_DEAD.search(blob[ls: le if le != -1 else len(blob)]):
            continue
        return m
    return None


def tracker_behind_dossier() -> list[Finding]:
    """A dossier that records a REAL submission while its tracker row still says lead/active.

    This guards against a failure mode: a tracker regeneration that reverts `applied → lead`
    without reading the dossiers first, so real submissions sit mislabeled as leads: an undercount of
    the ONE metric §0 cares about, and it makes throughput's own `ready-but-never-sent` flag fire on
    applications that had ALREADY gone out. There is no script that reverts a status (crawl.py only
    APPENDS deduped `lead` rows), so the defence is not a source patch but a reconciliation that fails
    LOUD the moment the tracker disagrees with a dossier's own submission record. A hand-regenerated
    tracker can flip many rows back correctly and still miss one whose object carries a `folder:null`
    decoy BEFORE the real folder key, which is exactly why this must be mechanical, not manual.

    Only FOLDER-LINKED rows are checked. A large number of legitimately-applied rows carry an empty
    `folder:` and are still counted correctly, so keying an "undercount" on a missing folder would
    fire on every correctly-counted application with no folder yet. The narrow, zero-false-positive
    signal is: the row is linked to a dossier, its status is pre-submit, and that dossier records a
    DATED submission (the tight detector above, which excludes the not-yet-submitted shape below).
    """
    tracker = REPO / "pipeline" / "tracker.html"
    if not tracker.is_file():
        return []
    src = plain_quotes(tracker.read_text(encoding="utf-8", errors="replace"))
    PRESUBMIT = {"lead", "sponsor", "active"}
    SUBMITTED_STATUS = {"applied", "rejected", "interview", "offer", "passed", "ghosted"}
    # Guard 2: a folder already linked to a submitted-status row is NOT undercounted, a SEPARATE
    # lead/active row for the SAME folder is a stale DUPLICATE row (the tracker carries both an
    # "applied" row and a "lead" row for one dossier), so its own submission record is real but the
    # application is already counted. Flagging it "flip to applied" would double-count. The
    # duplicate itself is surfaced by duplicate_application; it is not an undercount, which is the
    # only thing this check exists to catch.
    submitted_folders: set[str] = set()
    for rec in re.split(r"\n\s*\{", src):
        fm = re.search(r'folder:\s*"(applications/[^"]+)"', rec)
        sm = re.search(r'status:\s*"([^"]+)"', rec)
        if fm and sm and sm.group(1) in SUBMITTED_STATUS:
            submitted_folders.add(fm.group(1).rstrip("/"))
    out: list[Finding] = []
    for rec in re.split(r"\n\s*\{", src):
        fm = re.search(r'folder:\s*"(applications/[^"]+)"', rec)
        sm = re.search(r'status:\s*"([^"]+)"', rec)
        if not (fm and sm) or sm.group(1) not in PRESUBMIT:
            continue
        folder = fm.group(1).rstrip("/")
        if folder in submitted_folders:
            continue  # already counted by its own applied/rejected/.../passed row: a duplicate lead row
        d = REPO / folder
        blob = ""
        for f in (d / "application.md", d / "README.md"):
            if f.is_file():
                blob += _visible(f.read_text(encoding="utf-8", errors="replace"))
        m = _dated_submission(blob)
        if not m:
            continue
        marker = blob[max(0, blob.rfind("\n", 0, m.start()) + 1):blob.find("\n", m.end())].strip()
        out.append(Finding(
            "HIGH", "tracker-behind-dossier",
            f'{folder}: dossier records a real submission, tracker row says "{sm.group(1)}"',
            f"the tracker UNDERCOUNTS a sent application (dossier says sent, tracker still says "
            f"{sm.group(1)!r}). Flip the row to applied (or its true later status). Marker: {marker[:80]}"))
    return out


def tracker_renders() -> list[Finding]:
    """The tracker's embedded <script> must PARSE, or the page is blank in a browser.

    What this guards against: an unescaped double quote inside one NETWORK row's name (a
    nickname written in quotes) terminates the JS string, throws inside the <script>, and renders
    the whole tracker BLANK. hooks.py reads the arrays by regex and never executes the JS, so every
    session's counts stay correct and the break is invisible to all of them. The fix is one
    character; the lesson is that a data file the browser RUNS needs a syntax gate, or it can lie
    silently for as long as no human happens to open it. Best-effort: where node is absent (cron/CI)
    the guard simply does not run, rather than blocking.
    """
    import os
    import shutil
    import tempfile
    tracker = REPO / "pipeline" / "tracker.html"
    if not tracker.is_file() or not shutil.which("node"):
        return []
    src = plain_quotes(tracker.read_text(encoding="utf-8", errors="replace"))
    scripts = re.findall(r"<script[^>]*>(.*?)</script>", src, re.S | re.I)
    if not scripts:
        return []
    tf = tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8")
    try:
        tf.write("\n;\n".join(scripts))
        tf.close()
        rc, out = sh(["node", "--check", tf.name])
    finally:
        os.unlink(tf.name)
    if rc == 0:
        return []
    first = next((l.strip() for l in out.splitlines() if "Error" in l or ".js:" in l),
                 out.strip()[:160])
    return [Finding(
        "HIGH", "tracker-unparseable",
        f"pipeline/tracker.html <script> has a SYNTAX ERROR, the page renders BLANK: {first[:110]}",
        "hooks.py parses the arrays by regex and never runs the JS, so a broken string is invisible "
        "to every session (one unescaped quote in a name is enough to blank the page). Fix the "
        "string; a data file the browser executes needs a syntax gate.")]


# Optional: set LIVE_RESUME_URL in scripts/config.py to the exact URL a recruiter downloads your
# résumé from on your published site (e.g. "https://your-site.example/resume/your-resume.pdf").
# When set, site_matches_repo() fetches that URL directly and checks the DEPLOYED artifact itself,
# not just a local checkout of the site repo, the strongest version of this check, since a local
# checkout can itself silently drift from what is actually live. Left unset (the default, and the
# fallback used if config.py has never defined it at all), this feature is a no-op and the check
# falls back to the SITE_CHECKOUT_PATH comparison below (also optional).
LIVE_RESUME_URL: str | None = getattr(config, "LIVE_RESUME_URL", None)


def _fetch_live_resume(url: str, timeout: float = 4.0):
    """(sha256[:12], raw_bytes) for the résumé at `url`, or None if it could not be fetched.

    Best-effort and fully guarded: any failure (offline, timeout, a moved/404 URL) returns None so
    the gate degrades to a Finding instead of hanging or crashing.
    """
    try:
        import urllib.request
        req = urllib.request.Request(url, headers={"User-Agent": "throughput-gate"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read()
        return hashlib.sha256(data).hexdigest()[:12], data
    except Exception:
        return None


def _canon_scan_pdf_bytes(data: bytes, label: str):
    """Retired-claim findings (canon.py) inside a PDF's text, or None if it could not be scanned.

    Best-effort: canon.py and PyMuPDF are both optional dependencies of this ONE extra check; a
    missing import degrades to "not scanned" rather than failing the whole gate.
    """
    try:
        import fitz  # PyMuPDF
        import tempfile
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import canon
        with tempfile.NamedTemporaryFile(suffix=".pdf") as tf:
            tf.write(data)
            tf.flush()
            text = "\n".join(pg.get_text() for pg in fitz.open(tf.name))
        return canon.scan_text(label, text)
    except Exception:
        return None


def site_matches_repo(check_live: bool = True) -> list[Finding]:
    """The artifact a recruiter downloads vs the artifact this repo believes it ships.

    A repo can assert that its built résumé PDF IS the live-site file while that assertion is
    quietly false, and nothing catches it if every other check here reads only files inside this
    repo. Two independent ways this check can verify the deployed artifact, both optional and both
    configured in scripts/config.py:

      1. LIVE_RESUME_URL: fetch the résumé from the actual live URL and (a) canon-scan it for a
         retired/fabricated claim, and (b) hash-compare it against this repo's own résumé of the
         same filename. This is the strongest version, since only the live URL proves what a
         recruiter really receives.
      2. SITE_CHECKOUT_PATH: hash-compare against a sibling checkout of your site repo (no network
         needed). Used when LIVE_RESUME_URL is not set, or when the live fetch above fails.

    Left fully unset (the default), this whole check is a silent no-op, exactly like the rest of
    this repo's optional config-driven checks: a fresh clone with no customization stays clean.
    `check_live=False` skips the network fetch even when LIVE_RESUME_URL is set (used by the
    selftest, to stay deterministic and offline).
    """
    live_attempted = bool(LIVE_RESUME_URL) and check_live
    if live_attempted:
        fname = LIVE_RESUME_URL.rsplit("/", 1)[-1] or "resume.pdf"
        fetched = _fetch_live_resume(LIVE_RESUME_URL)
        if fetched is not None:
            live_hash, data = fetched
            findings = _canon_scan_pdf_bytes(data, f"LIVE/{fname}")
            if findings:  # a retired claim is LIVE on the résumé an employer downloads.
                fam = ", ".join(sorted({f.rule_id for f in findings}))
                return [Finding(
                    "HIGH", "live-site-fabrication",
                    f"the LIVE résumé at {LIVE_RESUME_URL} asserts retired claim(s): {fam}",
                    "a recruiter downloading your résumé right now gets the fabrication. The repo "
                    "copy is not what is deployed; redeploy the clean résumé to the public site.")]
            repo_pdf = REPO / "resume" / fname
            if repo_pdf.is_file():
                repo_hash = hashlib.sha256(repo_pdf.read_bytes()).hexdigest()[:12]
                if repo_hash != live_hash:
                    return [Finding(
                        "HIGH", "live-site-drift",
                        f"resume/{fname}: repo {repo_hash} ≠ LIVE {live_hash}",
                        "every recruiter downloads the LIVE copy. Redeploy the repo file to the "
                        "public site, or a correction you made here never reaches an employer.")]
            return []  # live fetch succeeded, clean, and (where comparable) matches the repo copy
        # The live fetch failed (offline, URL changed, timeout): fall through rather than silently
        # reporting nothing, since the operator explicitly asked this to be checked.

    if SITE is None:
        if live_attempted:
            return [Finding("HIGH", "live-site-unchecked",
                            f"could NOT verify the LIVE résumé ({LIVE_RESUME_URL}): the fetch failed "
                            f"and no SITE_CHECKOUT_PATH is configured as a fallback",
                            "the file a recruiter actually downloads was not checked this run. Check "
                            "the URL by hand, or set SITE_CHECKOUT_PATH to a local checkout.")]
        return []  # neither knob configured: optional feature, degrades gracefully (see config.py)
    if not SITE.is_dir():
        return [Finding("MEDIUM", "site-unchecked",
                        f"public site checkout not found at {SITE}",
                        "cannot compare; clone it beside this repo or check the live URL by hand.")]
    out: list[Finding] = []
    for pdf in sorted(REPO.glob("resume/*.pdf")):
        site_pdf = SITE / "resume" / pdf.name
        if not site_pdf.is_file():
            continue
        ha = hashlib.sha256(pdf.read_bytes()).hexdigest()[:12]
        hb = hashlib.sha256(site_pdf.read_bytes()).hexdigest()[:12]
        if ha != hb:
            out.append(Finding(
                "HIGH", "live-site-drift",
                f"resume/{pdf.name}: repo {ha} ≠ live site {hb} "
                f"({pdf.stat().st_size}B vs {site_pdf.stat().st_size}B)",
                "your published site still serves the SITE copy, not the repo copy. Copy the repo "
                "file over and push the site, or the correction you made here never happened."))
    return out


def unpushed() -> list[Finding]:
    """Commits sitting locally that a parallel or future session can't see.

    Whether you push automatically or hold for review is your own call (CLAUDE.md §10); this
    check doesn't take a position on that. The rule: it runs ONLY when scripts/config.py names
    PUSH_REMOTE, the remote you push your own copy to, and compares the current branch against
    <PUSH_REMOTE>/<branch>. Unset, or that ref missing (never pushed, no such remote), it is
    skipped. "origin" is never assumed: on a fresh clone it is the public template you must not
    push to, so a count against it could never clear.
    """
    remote = getattr(config, "PUSH_REMOTE", None)
    if not remote:
        return []
    rc, br = sh(["git", "rev-parse", "--abbrev-ref", "HEAD"])
    br = br.strip()
    if rc != 0 or not br or br == "HEAD":
        return []
    ref = f"{remote}/{br}"
    rc, _ = sh(["git", "rev-parse", "--verify", "--quiet", ref])
    if rc != 0:
        return []
    rc, out_s = sh(["git", "rev-list", "--count", f"{ref}..HEAD"])
    if rc != 0:
        return []
    try:
        n = int(out_s.strip())
    except ValueError:
        return []
    if n == 0:
        return []
    return [Finding("MEDIUM", "unpushed-commits", f"{n} commit(s) not on {ref}",
                    "not necessarily a problem (see your own §10 preference), but worth knowing "
                    "about before it grows into a real gap.")]


# "<you> filled/typed" if OPERATOR_NAME is set in config.py, else name-independent first-person
# phrasing ("filled it myself"), sharpens with zero configuration required, same pattern as
# _OPERATOR_BY above.
_OPERATOR_FILLED = (re.escape(_OPERATOR_NAME) + r" (?:filled|typed)") if _OPERATOR_NAME \
    else r"(?:filled|typed) it myself"

AGENT_FILL = re.compile(r"agent (?:filled|drove)|chrome-devtools|automation (?:chrome|browser)", re.I)
NOT_AGENT_FILL = re.compile(
    r"no agent fill|not an agent fill|" + _OPERATOR_FILLED, re.I)
# A paste kit is a last resort for a NAMED reason (CLAUDE.md §14), and even then the agent fills
# everything it can first. So the words "paste kit" alone no longer exempt a dossier from the
# fill-evidence check: only a paste kit whose record also names one of the reasons does.
PASTE_KIT = re.compile(r"paste[- ]kit", re.I)
PASTE_KIT_REASON = re.compile(
    r"\b(?:h|re)?captcha\b"
    r"|\b(?:log ?in|sign[- ]?in)\b[^.\n]{0,60}\b(?:required|must|only (?:you|the user)|declin\w*|user'?s? hands?)"
    r"|\b(?:terms|tos|terms of (?:service|use))\b[^.\n]{0,60}\b(?:ban|bans|prohibit\w*|forbid\w*|disallow\w*)\b[^.\n]{0,40}\bautomat\w*"
    r"|\breject\w*\b[^.\n]{0,60}\b(?:automation|automated)\b[^.\n]{0,20}\b(?:browser|submit\w*)"
    r"|error verifying your application"
    r"|\beasy apply\b|\bemail(?:ed)? (?:apply|application)\b|\bapply by email\b", re.I)


def not_agent_fill(text: str) -> bool:
    """True when the record says the agent did NOT fill this form (so no agent DOM check applies)."""
    if NOT_AGENT_FILL.search(text):
        return True
    return bool(PASTE_KIT.search(text) and PASTE_KIT_REASON.search(text))
DOM_EVIDENCE = re.compile(
    r"_valueTracker|DOM[- ]verified|required[- ]empty|value[- ]tracker|react[- ]registered"
    r"|form_(?:blanks|persist)(?:\.js)?`?\W{0,4}(?:(?:only|leaves|left|showed|flags)\b|(?:blanks|mismatched)\b\W{0,4}(?:none|\[\]|=|only|\w+\s*\())"
    r"|handover (?:gate )?exit 0"
    r"|read back from the (?:\w+ ){0,2}DOM", re.I)

_SENT_STATUS = {"applied", "interview", "offer", "rejected", "ghosted"}


def _sent_folders(tracker_src: str) -> set[str]:
    """Dossier names whose tracker row carries a sent status."""
    out: set[str] = set()
    for rec in re.split(r"\n\s*\{", tracker_src):
        fm = re.search(r'folder:\s*"applications/([^"/]+)', rec)
        sm = re.search(r'status:\s*"([^"]+)"', rec)
        if fm and sm and sm.group(1) in _SENT_STATUS:
            out.add(fm.group(1))
    return out


def _fill_unevidenced(text: str) -> bool:
    """True when the record claims an agent fill (not exempted by a reasoned paste kit) with no DOM result."""
    return bool(AGENT_FILL.search(text) and not not_agent_fill(text) and not DOM_EVIDENCE.search(text))


def fill_claims_split() -> tuple[list[str], list[str]]:
    """(open, left_behind): unevidenced agent-fill dossiers, split by whether already sent."""
    tracker = REPO / "pipeline" / "tracker.html"
    sent = _sent_folders(plain_quotes(tracker.read_text(encoding="utf-8", errors="replace"))) if tracker.is_file() else set()
    open_: list[str] = []
    behind: list[str] = []
    for app in sorted(REPO.glob("applications/*/application.md")):
        if is_scaffold_dossier(app.parent.name):
            continue
        if _fill_unevidenced(app.read_text(encoding="utf-8", errors="replace")):
            (behind if app.parent.name in sent else open_).append(app.parent.name)
    return open_, behind


def agent_fill_without_dom_evidence() -> list[Finding]:
    """A dossier claiming the AGENT filled a form, with no evidence the DOM was ever checked.

    §14 documents the class in blunt terms: **the tool lies.** `fill_form` and `click` return
    "Successfully filled" / "Successfully clicked" for operations that did not happen.

    If you filled it in yourself, or it went out via a paste kit whose record names its reason
    (CAPTCHA, a login only you may do, terms that ban automation, an ATS that rejects
    automation-browser submits), no agent-side DOM check applies and this stays quiet. Sent
    dossiers are separated into `behind` (counted in main()) instead of listed as open items.
    """
    out: list[Finding] = []
    open_, _behind = fill_claims_split()
    for name in open_:
        out.append(Finding(
            "MEDIUM", "fill-claimed-not-evidenced",
            f"{name}: records an agent-driven fill with no DOM-verification evidence",
            "§14: the tool reports success for fills that did not happen. Record the check "
            "(required-empty count, _valueTracker parity, file bytes) or say you filled it "
            "yourself."))
    return out


# Recruiter-list availability is an AUTH-WALLED-surface claim.
#
# A recruiter's own curated shortlist platform, of the kind several exist in the market, is something only the
# operator can actually see; the agent has no login and cannot check it. A stale name carried
# forward from an earlier note and silently assumed still-current, never re-checked, can turn into
# a real recommendation built on a phantom. This is the CLAUDE.md §0.1 grounding law applied to the
# tracker: a positive availability claim about a surface the agent cannot see must cite the operator
# (a screenshot / "per me" / a live check) or be marked UNCONFIRMED / OPERATOR-VERIFY / NOT FOUND.
# It must NOT rest on the agent's own assumption. A remembered preference for a role is not the same
# as a check on whether it's still open, and deliberately does not count as a source.
_AVAIL_POS = re.compile(
    r"\bAVAILABLE\b"
    r"|\bon (?:the )?(?:current )?(?:recruiter|curated) list\b"
    r"|\bstill (?:open|available)\b", re.I)
# "per <you>" / "<you> confirmed" only matches your own configured name; with no config.py, this
# degrades to name-agnostic phrasing, so a fresh clone's selftest exercises exactly what a default
# install actually recognizes.
_OPERATOR_VERIFY_WORDS = (
    r"|\bper " + re.escape(_OPERATOR_NAME) + r"\b"
    r"|\b" + re.escape(_OPERATOR_NAME) + r" (?:confirmed|could not|cannot|couldn'?t)\b"
    r"|" + re.escape(_OPERATOR_NAME) + r"'?s (?:live )?(?:check|screenshot)\b"
    r"|\bconfirmed (?:by|via) " + re.escape(_OPERATOR_NAME) + r"\b"
) if _OPERATOR_NAME else (
    r"|\bper (?:me|the operator)\b"
    r"|\b(?:I|the operator) (?:confirmed|could not|cannot|couldn'?t)\b"
    r"|\bmy (?:live )?(?:check|screenshot)\b"
    r"|\bconfirmed (?:by|via) (?:me|hand)\b"
)
_AVAIL_VERIFIED = re.compile(
    r"\bscreenshot\b"
    + _OPERATOR_VERIFY_WORDS +
    r"|\bOPERATOR-VERIFY\b"
    r"|\bNOT FOUND\b"
    r"|\bNOT (?:on|confirmed)\b"
    r"|\bUNCONFIRMED\b"
    r"|\bunverified\b"
    r"|\bcould not find\b", re.I)


# Recruiter/agency platform keywords this repo cannot see for itself (config-driven, see
# scripts/config.py), empty by default. "recruiter" is checked unconditionally below as the
# generic fallback that already covers most cases; add your own platform's name in config.py
# only if you use one by name and want the check to recognize it too.
_recruiter_setting = getattr(config, "RECRUITER_PLATFORM_KEYWORDS", ())
_RECRUITER_KEYWORDS = ([str(kw).lower() for kw in _recruiter_setting]
                       if isinstance(_recruiter_setting, (list, tuple, set)) else [])


def _availability_claim_unsourced(source: str, freetext: str) -> bool:
    """True when a recruiter-channel row asserts list availability with no operator-confirmed source.

    Kept a pure text function so the selftest can drive it directly with realistic fixture strings,
    the same way the SUBMITTED detector is tested.
    """
    src = source.lower()
    if "recruiter" not in src and not any(kw in src for kw in _RECRUITER_KEYWORDS):
        return False
    return bool(_AVAIL_POS.search(freetext) and not _AVAIL_VERIFIED.search(freetext))


def recruiter_availability_unsourced() -> list[Finding]:
    """An agent claim about an auth-walled recruiter surface asserted as fact (CLAUDE.md §0.1)."""
    out: list[Finding] = []
    tracker = REPO / "pipeline" / "tracker.html"
    if not tracker.is_file():
        return out
    src = plain_quotes(tracker.read_text(encoding="utf-8", errors="replace"))
    for rec in re.split(r"\n\s*\{", src):
        sm = re.search(r'source:\s*"([^"]*)"', rec)
        if not sm:
            continue
        freetext = ""
        for fld in ("next", "notes", "fit"):
            m = re.search(fld + r':\s*"([^"]*)"', rec)
            if m:
                freetext += " " + m.group(1)
        if _availability_claim_unsourced(sm.group(1), freetext):
            co = re.search(r'co:\s*"([^"]*)"', rec)
            out.append(Finding(
                "HIGH", "recruiter-availability-unsourced",
                f'{co.group(1) if co else "?"}: recruiter-list availability asserted with no operator-confirmed source',
                "auth-walled surface: only you can see it. Cite a screenshot / your own live check "
                "/ 'confirmed by me', or mark UNCONFIRMED. Never let a remembered preference stand "
                "in for a live check (CLAUDE.md §0.1)."))
    return out


# A paste kit must be complete, and an ATS known to reject automation-browser submits needs one.
#
# Some ATS forms refuse a submit that comes from the automation browser (an "error verifying your
# application" after the user clicks Submit there, or a CAPTCHA on submit), so the handover for such
# a form is its direct link plus a paste kit the user copies into their own browser. List those
# hosts in scripts/config.py `PASTE_KIT_ATS_HOSTS` (empty by default: this part is then off). Any
# `## Paste kit` section, on any host, must carry the direct form URL and the dossier must name the
# reason the kit exists (CLAUDE.md §14).
_FILLED = re.compile(r"^## Exact form answers \(as filled", re.M)
_KIT = re.compile(r"^## Paste kit\b(.*?)(?=^## |\Z)", re.M | re.S | re.I)
_SENT_MARK = re.compile(r"✅\s*(?:APPLIED|SUBMITTED)|^## SUBMITTED\b|^\*\*Status: ✅", re.M)
_URL = re.compile(r"https?://[^\s)>\]`'\"]+", re.I)


def _paste_kit_problem(text: str, hosts: tuple[str, ...]) -> str | None:
    """Why this record's paste-kit handover is incomplete, or None. A pure text function so the
    selftest drives it directly."""
    if _SENT_MARK.search(text) or SUBMITTED.search(text) or DEAD.search(text):
        return None
    kit = _KIT.search(text)
    if kit:
        if not _URL.search(kit.group(1)):
            return "a '## Paste kit' section with no direct form URL in it"
        if not PASTE_KIT_REASON.search(text):
            return "a paste kit with no named reason (CAPTCHA, login, terms, an ATS that rejects automation submits)"
        return None
    if not _FILLED.search(text):
        return None
    for host in hosts:
        h = re.escape(host.lower())
        if re.search(r"https?://(?:[\w-]+\.)*" + h + r"\b", text, re.I):
            return f"a filled, unsent form on {host} (listed in PASTE_KIT_ATS_HOSTS) with no '## Paste kit' section"
    return None


def paste_kit_incomplete() -> list[Finding]:
    """A paste-kit handover missing its link or reason, or missing where the ATS needs one."""
    hosts = tuple(getattr(config, "PASTE_KIT_ATS_HOSTS", ()) or ())
    out: list[Finding] = []
    for app in sorted(REPO.glob("applications/*/application.md")):
        if is_scaffold_dossier(app.parent.name):
            continue
        why = _paste_kit_problem(_visible(app.read_text(encoding="utf-8", errors="replace")), hosts)
        if why:
            out.append(Finding(
                "HIGH", "paste-kit-incomplete", f"{app.parent.name}: {why}",
                "Fill and DOM-verify everything first, then add a '## Paste kit' section to "
                "application.md: the direct form URL on its own line, every field label with its exact "
                "value in form order, the résumé and cover file paths, and the reason the kit exists "
                "(CLAUDE.md §14)."))
    return out


# A work image sent to a person must have a recorded source, and must not be an outdated one.
#
# An image of your work attached to an application or a message (a screenshot, a snippet) is a
# claim about what your work looks like NOW. Every image in a dossier's snippets/ or attachments/
# folder needs a SOURCES.md entry with a `source:` line. Sources you know to be outdated (for
# example a live page that still shows an old version of the work) go in scripts/config.py
# `STALE_WORK_SOURCES` as regex patterns; an image from one of them is flagged. Only the `source:`
# line is read, so a `replaces:` line naming the old source is fine.
_SAMPLE_DIRS = ("snippets", "attachments")
_SAMPLE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif"}


def _stale_samples(files: list[str], sources_md: str | None,
                   stale: tuple[str, ...]) -> list[tuple[str, str]]:
    """(file, reason) for each image with no provenance or with an outdated source."""
    out: list[tuple[str, str]] = []
    for f in files:
        if sources_md is None:
            out.append((f, "no SOURCES.md in the folder"))
            continue
        m = re.search(r"^[-*]\s*`?" + re.escape(f) + r"`?\s*\n(.*?)(?=^[-*]\s|\Z)", sources_md, re.M | re.S)
        sm = re.search(r"^\s*source:\s*(\S.*)$", m.group(1), re.M) if m else None
        if not sm:
            out.append((f, "no SOURCES.md entry with a source: line"))
            continue
        if any(re.search(p, sm.group(1), re.I) for p in stale):
            out.append((f, "its source is on your STALE_WORK_SOURCES list (outdated work)"))
    return out


def stale_work_sample() -> list[Finding]:
    """An image of your work, queued to send, with no provenance or an outdated source."""
    stale = tuple(getattr(config, "STALE_WORK_SOURCES", ()) or ())
    out: list[Finding] = []
    for d in sorted(REPO.glob("applications/*")):
        if not d.is_dir() or is_scaffold_dossier(d.name):
            continue
        for sub in _SAMPLE_DIRS:
            folder = d / sub
            if not folder.is_dir():
                continue
            files = sorted(p.name for p in folder.iterdir() if p.suffix.lower() in _SAMPLE_EXT)
            if not files:
                continue
            src = folder / "SOURCES.md"
            text = src.read_text(encoding="utf-8", errors="replace") if src.exists() else None
            for f, why in _stale_samples(files, text, stale):
                out.append(Finding(
                    "HIGH", "stale-work-sample", f"{d.name}/{sub}/{f}: {why}",
                    "Record each image's subject, source and capture date in that folder's "
                    "SOURCES.md, and capture it from the current version of the work."))
    return out


CHECKS = [
    ("ready-but-never-sent", ready_but_never_sent),
    ("stale-after-purge", stale_after_purge),
    ("resume-fails-gate", resume_fails_gate),
    ("outbound-older-than-map", outbound_older_than_map),
    ("paste-kit-incomplete", paste_kit_incomplete),
    ("stale-work-sample", stale_work_sample),
    ("duplicate-application", duplicate_application),
    ("cover-missing", cover_missing),
    ("fill-claimed-not-evidenced", agent_fill_without_dom_evidence),
    ("status-contradiction", status_contradicts_itself),
    ("tracker-behind-dossier", tracker_behind_dossier),
    ("tracker-unparseable", tracker_renders),
    ("recruiter-availability-unsourced", recruiter_availability_unsourced),
    ("live-site-drift", site_matches_repo),
    ("unpushed-commits", unpushed),
]



def selftest() -> int:
    """Every case is a synthetic record shape. Includes a coverage assertion so a rule cannot
    be silently neutered while this still prints OK, the failure a red team proved on the other
    gates by deleting a fixture and watching the denominator shrink to match."""
    import tempfile, os, shutil
    passed = failed = 0
    results: list[tuple[str, bool, str]] = []

    def check(label: str, ok: bool):
        nonlocal passed, failed
        passed, failed = (passed + 1, failed) if ok else (passed, failed + 1)
        results.append((label, ok, ""))

    # SUBMITTED / NOT-APPLIED detection against the shapes a record takes.
    real_submitted = [
        "SUBMITTED 2031-04-10 by hand", "**Applied on:** 2031-03-05 (morning) \u2014 SUBMITTED",
        "SUBMITTED 2031-04-11 (portal \u2014 thank-you p", "applied_on: 2031-04-12",
    ]
    for s in real_submitted:
        check(f"reads as submitted: {s[:38]!r}", bool(SUBMITTED.search(s)))
    check("reads as NOT applied: 'NOT APPLIED'", bool(NOT_APPLIED.search("Status: NOT APPLIED")))
    check("'not yet applied' also reads as not applied",
          bool(NOT_APPLIED.search("Status: not yet applied")))
    check("a rejected dossier is not 'never sent'", bool(DEAD.search("Status: rejected 2031-04-03")))
    check("a ghosted dossier is not 'never sent'", bool(DEAD.search("Status: ghosted 2031-04-03")))
    for s in ("**Status:** REJECTED", "Status: passed", "Status: passed on this role, pay too low",
              "Status: applied, then rejected", "## Rejected", "## \u274c REJECTED 2031-03-09", "## PASSED (too far)",
              "Dead, read-only, not touched again.", "PASSED 2031-03-09", "Submitted 2031-03-04, rejected 2031-03-09.",
              "We passed on this role.", "This posting is closed.", "The role was closed by Globex.",
              "Application withdrawn"):
        check(f"a real dead status: {s!r}", bool(DEAD.search(s)))
    for s in ("All gates passed", "verify_claims passed on the final copy", "Result: passed", "Gate status: passed",
              "Status: all gates passed", "Passed all five review lenses", "Closed captions on the training video",
              "Closed-loop referral process", "Dead link fixed on page 2", "**Rejected:** the second opening line",
              "Reviewed three drafts and rejected the second", "The ATS rejected my first upload",
              "If the posting is closed, mark it here", "When the role is closed, say so",
              "Status: posting not closed", "Deadline is 2031-03-09"):
        check(f"not a dead status: {s!r}", not DEAD.search(s))
    check("a dated submission line that says the gates passed is still a submission",
          bool(_dated_submission("## SUBMITTED 2031-03-04 after all gates passed")))
    check("a live paste-kit record saying 'all gates passed' is still checked for its handover",
          _paste_kit_problem("All gates passed.\n## Paste kit\nNo link yet.\n", ("example.com",)) is not None)
    check("plain prose does not read as submitted",
          not SUBMITTED.search("We will submit once the operator confirms the salary field."))
    # 🔴 two fail-open shapes: a negated or future submission must not count as one.
    check("'NOT SUBMITTED' does NOT read as submitted",
          not SUBMITTED.search("**NOT SUBMITTED.** Waiting on the hiring manager to confirm the shift pattern."))
    check("'not yet submitted' does NOT read as submitted",
          not SUBMITTED.search("Status: not yet submitted"))
    # Lines that mention submitting without recording a submission.
    check("'Nothing was submitted' is not a submission",
          not SUBMITTED.search("Only looked at the page. Every box is still blank and nothing was submitted."))
    check("'before this is submitted' is future tense, not a record",
          not SUBMITTED.search("Re-point into the platform team req before this is submitted"))
    check("an em dash right before 'NOT SUBMITTED' after a date does not read as submitted",
          not SUBMITTED.search("shift-lead form (typed in on 2031-04-10, draft two) \u2014 NOT SUBMITTED"))
    check("a real dated record still reads as submitted",
          bool(SUBMITTED.search("✅ SUBMITTED 2031-04-11 by hand \u2014 thank-you page shown")))

    # The self-contradiction shape.
    with tempfile.TemporaryDirectory() as td:
        d = Path(td) / "applications" / "probe"
        d.mkdir(parents=True)
        (d / "README.md").write_text(
            "# Probe \u2014 Operations Analyst\nStatus: **NOT APPLIED**\n" + "\n" * 12 +
            "✅ SUBMITTED 2031-04-11 by hand\n", encoding="utf-8")
        global REPO
        saved = REPO
        REPO = Path(td)
        try:
            hits = status_contradicts_itself()
            check("catches header NOT APPLIED over body SUBMITTED", len(hits) == 1)
            (d / "README.md").write_text(
                "# Probe\nStatus: **SUBMITTED 2031-04-11**\n" + "\n" * 12 + "All good.\n",
                encoding="utf-8")
            check("a consistent dossier is not flagged", len(status_contradicts_itself()) == 0)
            # a DEAD dossier (tracker rejected/passed) is exempt: read-only per CLAUDE.md §13.8 rule 3,
            # and a wave never re-works it, so its internal contradiction is harmless once dead.
            (d / "README.md").write_text(
                "# Probe\nStatus: **NOT APPLIED**\n" + "\n" * 12 + "✅ SUBMITTED 2031-04-11 by hand\n",
                encoding="utf-8")
            pl = Path(td) / "pipeline"
            pl.mkdir(parents=True, exist_ok=True)
            (pl / "tracker.html").write_text(
                'APPLICATIONS=[\n  {co:"P", role:"D", status:"rejected", folder:"applications/probe"}\n]\n',
                encoding="utf-8")
            check("a DEAD (rejected) dossier's header/body contradiction is exempt",
                  len(status_contradicts_itself()) == 0)
        finally:
            REPO = saved

    # The agent-fill evidence rule.
    check("an agent-driven fill WITHOUT evidence is flagged",
          bool(AGENT_FILL.search("The agent filled this form in the automation Chrome."))
          and not DOM_EVIDENCE.search("The agent filled this form in the automation Chrome."))
    check("an agent-driven fill WITH evidence is not flagged",
          bool(DOM_EVIDENCE.search("agent filled and DOM-verified, 0 required-empty")))
    check("a paste kit WITH a named reason is exempt (hCaptcha on submit)",
          not_agent_fill("The agent filled it in the automation Chrome, then hit an hCaptcha on submit. "
                         "## Paste kit\nhttps://jobs.example.com/acme/123/apply"))
    check("a paste kit whose ATS rejects automation-browser submits is exempt",
          not_agent_fill("Paste kit: this ATS rejects a submit from the automation browser "
                         "(it answers \"submission could not be verified\")."))
    check("a BARE paste-kit mention with no reason is NOT exempt (the fill law changed)",
          not not_agent_fill("Agent filled via chrome-devtools. PASTE KIT below for the operator."))
    check("...so that bare paste-kit record with no DOM evidence is still flagged",
          bool(AGENT_FILL.search("Agent filled via chrome-devtools. PASTE KIT below for the operator."))
          and not DOM_EVIDENCE.search("Agent filled via chrome-devtools. PASTE KIT below for the operator."))
    check("'no agent filled this form' is exempt, not a claim",
          not_agent_fill("No agent filled this form; the applicant typed every box"))

    # Paste kit completeness, and the configured ATS hosts that need one.
    _filled = ("- Apply URL: https://jobs.example-ats.com/globex/aaaa1111-2222/apply\n"
               "## Exact form answers (as filled 2031-02-11; NOT submitted, the user submits)\n"
               "- Full name: Jordan Rivera\n")
    _hosts = ("example-ats.com",)
    check("paste-kit: a filled, unsent form on a configured host with no kit is flagged",
          _paste_kit_problem(_filled, _hosts) is not None)
    check("paste-kit: the same host is quiet when PASTE_KIT_ATS_HOSTS is empty (off by default)",
          _paste_kit_problem(_filled, ()) is None)
    check("paste-kit: a kit with the direct link and a named reason passes",
          _paste_kit_problem(_filled + "\n## Paste kit\nReason: this ATS rejects submits from the automation "
                             "browser.\nhttps://jobs.example-ats.com/globex/aaaa1111-2222/apply\n", _hosts) is None)
    check("paste-kit: a kit heading with no URL in it is flagged",
          _paste_kit_problem(_filled + "\n## Paste kit\nReason: CAPTCHA.\n- Full name: Jordan Rivera\n", _hosts)
          is not None)
    check("paste-kit: a kit with a URL but no named reason is flagged",
          _paste_kit_problem(_filled + "\n## Paste kit\nhttps://jobs.example-ats.com/globex/1/apply\n", ())
          is not None)
    check("paste-kit: a submitted record is quiet",
          _paste_kit_problem("**Status: ✅ APPLIED 2031-02-12**\n" + _filled, _hosts) is None)
    check("paste-kit: an unfilled record on a configured host is quiet",
          _paste_kit_problem("https://jobs.example-ats.com/globex/abc/apply\n"
                             "## Exact form answers: NOT captured yet\n", _hosts) is None)

    # Work samples: provenance required, configured outdated sources flagged.
    _stale_pats = (r"example\.com/old-case/",)
    _old = "- `2-dashboard.png`\n  source: https://example.com/old-case/dashboard.png (live page)\n"
    _new = ("- `2-dashboard-new.png`\n  source: local build v2, captured 2031-02-11\n"
            "  replaces: https://example.com/old-case/dashboard.png\n"
            "- `1-report.png`\n  source: https://example.com/case/report.webp\n")
    check("samples: an image from a configured outdated source is flagged",
          _stale_samples(["2-dashboard.png"], _old, _stale_pats) != [])
    check("samples: a current capture (old URL only on its replaces: line) passes",
          _stale_samples(["2-dashboard-new.png"], _new, _stale_pats) == [])
    check("samples: an image from a source not on the list passes",
          _stale_samples(["1-report.png"], _new, _stale_pats) == [])
    check("samples: an image with no SOURCES.md is flagged",
          _stale_samples(["3-other.png"], None, ()) != [])
    check("samples: an image missing from SOURCES.md is flagged",
          _stale_samples(["3-other.png"], _new, ()) != [])

    # The cover-missing rule (CLAUDE.md §13.3): a résumé PDF must travel with a cover PDF.
    with tempfile.TemporaryDirectory() as td:
        d = Path(td) / "applications" / "probe"
        (d / "resume").mkdir(parents=True)
        (d / "resume" / "Resume.pdf").write_text("pdf", encoding="utf-8")
        (d / "README.md").write_text("# Probe\nStatus: NOT APPLIED\n", encoding="utf-8")
        saved = REPO
        REPO = Path(td)
        try:
            check("a résumé PDF with NO cover PDF is flagged", len(cover_missing()) == 1)
            (d / "cover-letter").mkdir()
            (d / "cover-letter" / "Cover.pdf").write_text("pdf", encoding="utf-8")
            check("a bundle WITH a cover PDF is not flagged", len(cover_missing()) == 0)
            (d / "cover-letter" / "Cover.pdf").unlink()
            # The starter dossier as shipped: its README comment says "dead", "rejected", "withdrawn".
            # A copy that has removed it still tests the rule with the same comment shape.
            tpl = Path(__file__).resolve().parents[1] / "applications" / "TEMPLATE-company-role"
            for name, fallback in (("README.md", "# Probe\n<!-- When this dossier is dead (rejected/withdrawn), say so. -->\n"),
                                   ("application.md", "**Status: dossier built; form NOT filled, NOT submitted.**\n")):
                src = tpl / name
                (d / name).write_text(src.read_text(encoding="utf-8") if src.is_file() else fallback, encoding="utf-8")
            check("the shipped starter dossier with a résumé PDF is cover-missing, not read as dead",
                  len(cover_missing()) == 1)
            check("the shipped starter dossier with a résumé PDF is ready-but-never-sent",
                  len(ready_but_never_sent()) == 1)
            (d / "README.md").write_text("# Probe\n<!-- rejected -->\nStatus: rejected 2031-04-03\n", encoding="utf-8")
            check("a status outside the comment still reads as dead", len(cover_missing()) == 0)
            (d / "application.md").unlink()
            (d / "README.md").write_text("# Probe\nStatus: rejected 2031-04-03\n", encoding="utf-8")
            check("a DEAD dossier needs no cover (exempt)", len(cover_missing()) == 0)
            (d / "README.md").write_text("# Probe\nFinished.\n", encoding="utf-8")
            (d / "application.md").write_text("# Application\nAll gates passed. Form not opened yet.\n", encoding="utf-8")
            check("an unsent dossier saying 'all gates passed' is still ready-but-never-sent",
                  len(ready_but_never_sent()) == 1)
            check("an unsent dossier saying 'all gates passed' is still cover-missing", len(cover_missing()) == 1)
            (d / "application.md").write_text("# Application\n**Status:** REJECTED 2031-03-09\n", encoding="utf-8")
            check("a really rejected dossier is not ready-but-never-sent", len(ready_but_never_sent()) == 0)
            check("a really rejected dossier needs no cover", len(cover_missing()) == 0)
            (d / "application.md").write_text("# Application\nAll gates passed.\n", encoding="utf-8")
            tracker_probe = Path(td) / "pipeline" / "tracker.html"
            tracker_probe.parent.mkdir(parents=True, exist_ok=True)
            tracker_probe.write_text(
                f'APPLICATIONS=[\n  {{co:"P", role:"D", status:"rejected", folder:"applications/{d.name}"}}\n]\n',
                encoding="utf-8")
            check("a tracker-rejected dossier needs no cover whatever its prose says", len(cover_missing()) == 0)
            tracker_probe.unlink()
            (d / "application.md").unlink()
            # A recruiter résumé-send (no form, so no cover, and it WAS sent) is exempt from both.
            (d / "README.md").write_text(
                "# Probe\n> ✅ RÉSUMÉ SENT 2031-05-06 \u2014 sent straight to the agency, no form\n",
                encoding="utf-8")
            check("a recruiter RÉSUMÉ-SEND needs no cover (exempt)", len(cover_missing()) == 0)
            check("a recruiter RÉSUMÉ-SEND is not flagged 'never sent' (it was sent)",
                  len(ready_but_never_sent()) == 0)
        finally:
            REPO = saved

    # duplicate-application: an active dossier pointing at an already-applied req.
    # The dup row reaches the applied req by a DIFFERENT-looking URL (the job-job-boards typo, the
    # boards↔job-boards host, a stripped ?gh_jid query), so this also exercises _norm_ats_url.
    with tempfile.TemporaryDirectory() as td:
        pl = Path(td) / "pipeline"
        pl.mkdir(parents=True)
        applied = "https://boards.greenhouse.io/acme/jobs/123?gh_jid=123"
        dup = "https://job-job-boards.greenhouse.io/acme/jobs/123"
        newurl = "https://jobs.ashbyhq.com/beta/7c1c-2f44"
        # A shared NON-REQ value must never collide two distinct roles into a "do NOT re-apply"
        # HIGH: a shared login page, a generic careers landing page, and a free-text recruiter
        # placeholder are the three false-positive shapes this key is designed against.
        loginwall = "https://account.example-platform.com/authenticate?continue=x"
        careers = "https://www.example-health.com/about-us/careers"
        placeholder = "via a recruiter, do not cold-apply"
        rows = [
            '{co:"Acme", role:"Data Analyst", status:"applied", apply:"' + applied + '", jd:"", folder:"applications/acme-old"}',
            '{co:"Acme", role:"Data Analyst, Growth", status:"active", apply:"' + dup + '", jd:"", folder:"applications/acme-dup"}',
            '{co:"Beta", role:"Analyst", status:"active", apply:"' + newurl + '", jd:"", folder:"applications/beta-new"}',
            '{co:"Globex", role:"Founding Engineer", status:"applied", apply:"' + loginwall + '", jd:"", folder:"applications/globex-co"}',
            '{co:"Delta", role:"Support Engineer", status:"active", apply:"' + loginwall + '", jd:"", folder:"applications/delta-co"}',
            '{co:"Initech", role:"Staff Accountant", status:"applied", apply:"' + careers + '", jd:"", folder:"applications/initech-co"}',
            '{co:"Northwind", role:"Nurse Educator", status:"active", apply:"' + careers + '", jd:"", folder:"applications/northwind-co"}',
            '{co:"Umbrella", role:"Founding Analyst", status:"applied", apply:"' + placeholder + '", jd:"", folder:"applications/umbrella-co"}',
            '{co:"Hooli", role:"Data Analyst", status:"active", apply:"' + placeholder + '", jd:"", folder:"applications/hooli-co"}',
            '{co:"Umbrella", role:"Registered Nurse", status:"passed", apply:"https://umbrella.wd5.myworkdayjobs.com/External/job/X/Registered-Nurse_R-1001", jd:"", folder:""}',
            '{co:"Umbrella", role:"Registered Nurse", status:"lead", apply:"https://umbrella.wd5.myworkdayjobs.com/External/job/X/Registered-Nurse_R-2002", jd:"", folder:"applications/umbrella-new-req"}',
            '{co:"Initech", role:"Warehouse Lead", status:"ghosted", apply:"", jd:"", folder:"applications/initech-old"}',
            '{co:"Initech", role:"Warehouse Lead", status:"lead", apply:"https://jobs.ashbyhq.com/initech/1a2b3c4d-1111-2222-3333-444455556666", jd:"", folder:"applications/initech-new"}',
        ]
        (pl / "tracker.html").write_text("APPLICATIONS=[\n  " + ",\n  ".join(rows) + "\n]\n", encoding="utf-8")
        saved = REPO
        REPO = Path(td)
        try:
            hits = duplicate_application()
            check("a re-application to an already-applied req is caught by URL (HIGH), across host/typo/query normalization",
                  any(h.severity == "HIGH" and "acme-dup" in h.what for h in hits))
            check("two postings that differ only in ?gh_jid= are different reqs",
                  _req_key("https://example.com/jobs/search?gh_jid=1234567") != _req_key("https://example.com/jobs/search?gh_jid=7654321"))
            check("a job id in the path still wins: a tracking query id does not split one req",
                  _req_key("https://boards.greenhouse.io/acme/jobs/123?gh_jid=99999") == _req_key("https://job-boards.greenhouse.io/acme/jobs/123"))
            check("same company+title on a DIFFERENT known req is not a duplicate",
                  not any("umbrella-new-req" in h.what for h in hits))
            check("same company+title where the earlier (ghosted) row has no req URL still warns (MEDIUM)",
                  any(h.severity == "MEDIUM" and "initech-new" in h.what for h in hits))
            check("a genuinely new req is NOT flagged as a duplicate",
                  not any("beta-new" in h.what for h in hits))
            check("two companies sharing a login/auth wall URL do NOT collide into a HIGH duplicate",
                  not any(h.severity == "HIGH" and "delta-co" in h.what for h in hits))
            check("two roles sharing a generic /about-us/careers page do NOT collide into a HIGH duplicate",
                  not any(h.severity == "HIGH" and "northwind-co" in h.what for h in hits))
            check("a free-text recruiter placeholder is not a req URL, no HIGH duplicate",
                  not any(h.severity == "HIGH" and "hooli-co" in h.what for h in hits))
        finally:
            REPO = saved

    # Recruiter-list availability must cite the operator, never the agent's own assumption.
    src_para = "recruiter (Jordan Rivera / Acme Staffing, curated list)"
    check("an unsourced 'AVAILABLE on a recruiter list' claim is caught",
          _availability_claim_unsourced(src_para,
              "AVAILABLE 2031-05-15 on the curated list; part of the agency's spring batch. Could go in beside Beta Co."))
    check("a corrected row (NOT FOUND in the portal) is clean",
          not _availability_claim_unsourced(src_para,
              "NOT FOUND in the agency's portal on 2031-05-23 \u2014 could not find this opening there."))
    check("a 'NOT ON THE LIST (operator screenshot)' row is clean",
          not _availability_claim_unsourced(src_para,
              "NOT ON THE CURRENT LIST (a 2031-05-15 screenshot shows other clinics). Swapped for Beta Co."))
    check("a descriptive 'skill-match on the recruiter's list' (no availability claim) is clean",
          not _availability_claim_unsourced(src_para, "Closest fit on the recruiter's list. Waiting for the next batch."))
    check("an availability claim WITH an operator screenshot source is clean",
          not _availability_claim_unsourced("recruiter (Jordan, Acme Staffing)", "AVAILABLE on the list (screenshot from 2031-05-15)."))
    check("a non-recruiter source is out of scope (no false positive on crawl finds)",
          not _availability_claim_unsourced("crawl-jobs", "opening AVAILABLE now, taking names"))

    # tracker-behind-dossier. The tight detector must accept a dated record and REJECT the
    # not-yet-submitted shape ("To be submitted by hand once ready", a genuinely-unsent dossier) that
    # the looser SUBMITTED reads as sent because "by hand" is in its matched range.
    check("a dated 'SUBMITTED 2031-05-24 by hand' reads as a real submission",
          bool(_dated_submission("## ✅ SUBMITTED 2031-05-24 by hand (read back on the page).")))
    check("'**Applied on:** 2031-04-11' reads as a real submission",
          bool(_dated_submission("**Applied on:** 2031-03-05 (morning)")))
    check("the not-yet-submitted shape 'To be submitted by hand once ready' does NOT read as submitted",
          not _dated_submission("- Not yet applied. To be submitted by hand once ready"))
    check("'will be submitted 2031-06-02' (future tense + a date) does NOT read as submitted",
          not _dated_submission("The form goes in later and will be submitted 2031-06-02 after a last read."))
    check("'NOT SUBMITTED: still drafting' does NOT read as submitted",
          not _dated_submission("**Status: NOT SUBMITTED \u2014 still drafting.**"))
    # A SIBLING role's dated submission mentioned in this dossier's PROSE is not THIS dossier's
    # submission: the marker sits MID-LINE inside a cross-reference to a different role, while a
    # record of a submission BEGINS its own line.
    check("a sibling '(the weekday post, submitted ...)' mid-line is NOT this dossier's submission",
          not _dated_submission("Separate from `acme-days` (the weekday post, submitted 2031-05-24)."))
    check("a sibling '(Night Charge Nurse,\" SUBMITTED ...)' mid-line is NOT a submission",
          not _dated_submission('Not the opening at `applications/x-nights` (Night Charge Nurse," SUBMITTED 2031-05-14).'))
    check("'the Tulsa depot opening, SUBMITTED ... **This** one ...' is NOT a submission",
          not _dated_submission("the Tulsa depot opening, SUBMITTED 2031-05-14. **This** one is the Reno depot."))
    check("'Submitted 2031-03-04, rejected 2031-03-09. Dead,' mid-prose is NOT a submission",
          not _dated_submission("An older thread with Hooli, Submitted 2031-03-04, rejected 2031-03-09. Dead,"))
    check("'**Submitted 2031-03-04, rejected ...** Dead, read-only' (line-start but DEAD) is NOT a submission",
          not _dated_submission("**Submitted 2031-03-04, rejected 2031-03-09.** Dead, read-only, not touched again."))
    check("the dossier's OWN heading '## ✅ SUBMITTED ... - sent through the portal' still reads as one",
          bool(_dated_submission("## ✅ SUBMITTED 2031-05-14 - sent through the portal; thank-you page shown")))
    with tempfile.TemporaryDirectory() as td:
        pl = Path(td) / "pipeline"
        pl.mkdir(parents=True)
        for name, body in (
            # the folder:null-decoy shape: a lead row whose object carries a folder:null key BEFORE
            # the real folder key: the exact structure a naive "has a folder key" check would miss.
            ("acme-analyst", "**Status: SUBMITTED 2031-05-24 by hand (read back on the page).**\n"),
            ("beta-analyst", "**Status: NOT SUBMITTED.**\n- To be submitted by hand once ready.\n"),
            ("globex-analyst", "✅ SUBMITTED 2031-05-06 by hand \u2014 thank-you page shown\n"),
            # Guard 1: this dossier's own status is NOT submitted; the only dated marker is a
            # SIBLING role's submission in prose. Must NOT be flagged.
            ("delta-analyst",
             "**Status: DOSSIER BUILT ONLY, NOT submitted.**\n"
             "Not the opening at `applications/delta-nights` (Night Shift Lead, SUBMITTED 2031-05-14).\n"),
            # Guard 2: this dossier DID submit (own status line) but its folder ALSO carries an
            # `applied` row: a stale duplicate lead row, not an undercount.
            ("northwind-analyst", "## ✅ SUBMITTED 2031-05-15 by hand (portal)\n"),
        ):
            dd = Path(td) / "applications" / name
            dd.mkdir(parents=True)
            (dd / "application.md").write_text(body, encoding="utf-8")
        rows = [
            '{co:"Acme", role:"Analyst", status:"lead", folder:null, folder:"applications/acme-analyst"}',
            '{co:"Beta", role:"Analyst", status:"active", folder:"applications/beta-analyst"}',
            '{co:"Globex", role:"Analyst", status:"applied", folder:"applications/globex-analyst"}',
            '{co:"Delta", role:"Analyst", status:"lead", folder:"applications/delta-analyst"}',
            '{co:"Northwind", role:"Analyst", status:"applied", folder:"applications/northwind-analyst"}',
            '{co:"Northwind", role:"Analyst", status:"lead", folder:"applications/northwind-analyst"}',
        ]
        (pl / "tracker.html").write_text("APPLICATIONS=[\n  " + ",\n  ".join(rows) + "\n]\n", encoding="utf-8")
        saved = REPO
        REPO = Path(td)
        try:
            hits = tracker_behind_dossier()
            check("a submitted dossier whose row still says lead (folder:null decoy) IS caught",
                  any("acme-analyst" in h.what for h in hits))
            check("the not-yet-submitted shape (active row + 'to be submitted') is NOT flagged",
                  not any("beta-analyst" in h.what for h in hits))
            check("Guard 1: a sibling role's submission in prose does NOT flag this lead dossier",
                  not any("delta-analyst" in h.what for h in hits))
            check("Guard 2: a lead row whose folder ALSO has an applied row is NOT flagged (dup row)",
                  not any("northwind-analyst" in h.what for h in hits))
            check("a correctly-applied row is NOT flagged", not any("globex-analyst" in h.what for h in hits))
        finally:
            REPO = saved

    # unpushed-commits: off unless PUSH_REMOTE is set; never counts against an assumed "origin".
    _saved_pr = getattr(config, "PUSH_REMOTE", None)
    try:
        config.PUSH_REMOTE = None
        check("unpushed-commits is skipped when PUSH_REMOTE is unset (a fresh clone)", unpushed() == [])
        config.PUSH_REMOTE = "no-such-remote-xyz"
        check("unpushed-commits is skipped when <PUSH_REMOTE>/<branch> does not exist", unpushed() == [])
    finally:
        config.PUSH_REMOTE = _saved_pr

    # tracker-unparseable: an unescaped quote inside a name blanks the whole page.
    if shutil.which("node"):
        with tempfile.TemporaryDirectory() as td:
            pl = Path(td) / "pipeline"
            pl.mkdir(parents=True)
            saved = REPO
            REPO = Path(td)
            try:
                (pl / "tracker.html").write_text(
                    '<script>const NETWORK=[{name:"Ann "Annie" Alpha"}];</script>', encoding="utf-8")
                check("a broken tracker <script> (an unescaped quote inside a name) is caught",
                      len(tracker_renders()) == 1)
                (pl / "tracker.html").write_text(
                    '<script>const NETWORK=[{name:"Ann Alpha"}];</script>', encoding="utf-8")
                check("a clean tracker <script> is not flagged", len(tracker_renders()) == 0)
            finally:
                REPO = saved
    else:
        check("tracker-unparseable selftest skipped (node absent); the guard is best-effort", True)

    # live-site: the résumé an employer downloads, if the operator has configured either
    # LIVE_RESUME_URL or SITE_CHECKOUT_PATH. Neither is set on a fresh clone, so this must be a
    # silent no-op there, exactly like the SITE_CHECKOUT_PATH-only check has always been. The two
    # config-driven module globals are monkeypatched directly (there is no setter function), the
    # same pattern this selftest already uses for REPO itself.
    global LIVE_RESUME_URL, SITE
    saved_url, saved_site = LIVE_RESUME_URL, SITE
    try:
        LIVE_RESUME_URL, SITE = None, None
        check("live-site: with NEITHER knob configured, this is a silent no-op (a fresh clone stays clean)",
              site_matches_repo() == [])
        # An unreachable loopback URL is a deterministic, offline-safe stand-in for "the fetch
        # failed": it refuses the connection immediately, with no dependency on real network access.
        LIVE_RESUME_URL = "http://127.0.0.1:9/none-such-resume.pdf"
        check("live-site: LIVE_RESUME_URL configured but unreachable, no SITE fallback, is a LOUD "
              "'live-site-unchecked' finding, never silent",
              any(f.kind == "live-site-unchecked" and f.severity == "HIGH"
                  for f in site_matches_repo()))
    finally:
        LIVE_RESUME_URL, SITE = saved_url, saved_site
    check("live-site: an unreachable URL degrades _fetch_live_resume to None, it never raises",
          _fetch_live_resume("http://127.0.0.1:9/none.pdf", timeout=0.5) is None)

    # Coverage: every registered check must be exercised above.
    # Additional checks: DOM evidence results / fill_claims_split, cover-slot none,
    # resume-fails-gate, outbound-older-than-map, stale-after-purge, master_review_note.
    check("DOM_EVIDENCE accepts form_blanks result and handover exit 0",
          bool(DOM_EVIDENCE.search("form_blanks: blanks none, mismatched none; handover exit 0")))
    check("DOM_EVIDENCE accepts read back from DOM",
          bool(DOM_EVIDENCE.search("read back from the Review page DOM")))
    check("DOM_EVIDENCE rejects bare tool name without result",
          not DOM_EVIDENCE.search("We used form_blanks.js during review."))
    check("_fill_unevidenced still flags bare paste kit with no reason",
          _fill_unevidenced("Agent filled via chrome-devtools. Paste kit below."))

    with tempfile.TemporaryDirectory() as td:
        tp = Path(td)
        (tp / "pipeline").mkdir()
        (tp / "pipeline" / "tracker.html").write_text(
            'APPLICATIONS=[\n'
            '  {co:"SentCo", role:"RN", status:"applied", folder:"applications/sent-rn"},\n'
            '  {co:"OpenCo", role:"RN", status:"active", folder:"applications/open-rn"},\n'
            '];\n', encoding="utf-8")
        for slug in ("sent-rn", "open-rn", "none-slot", "unk-slot"):
            dd = tp / "applications" / slug
            (dd / "resume").mkdir(parents=True)
            (dd / "resume" / "r.pdf").write_text("pdf", encoding="utf-8")
        (tp / "applications" / "sent-rn" / "application.md").write_text("Agent filled in automation chrome.\n")
        (tp / "applications" / "open-rn" / "application.md").write_text("Agent filled in automation chrome.\n")
        (tp / "applications" / "none-slot" / "application.md").write_text("Cover slot: none\n")
        (tp / "applications" / "unk-slot" / "application.md").write_text("Cover slot: unknown\n")
        (tp / "applications" / "EXAMPLE-demo" / "resume").mkdir(parents=True)
        (tp / "applications" / "EXAMPLE-demo" / "resume" / "r.pdf").write_text("pdf", encoding="utf-8")

        saved_repo = REPO
        REPO = tp
        try:
            open_, behind = fill_claims_split()
            check("fill_claims_split puts sent dossier in behind, unsent in open_",
                  open_ == ["open-rn"] and behind == ["sent-rn"])

            import types
            stub_fr = types.SimpleNamespace(
                cover_slot=lambda d: "none" if d.name == "none-slot" else "unknown"
            )
            saved_fr = sys.modules.get("fill_ready")
            sys.modules["fill_ready"] = stub_fr
            try:
                miss = {f.what.split(":")[0] for f in cover_missing()}
            finally:
                if saved_fr is None:
                    sys.modules.pop("fill_ready", None)
                else:
                    sys.modules["fill_ready"] = saved_fr
            check("cover-missing skips Cover slot: none and keeps unknown/missing",
                  "none-slot" not in miss and "unk-slot" in miss and "open-rn" in miss)

            # resume_fails_gate with a stub gate callback
            class _StubFinding:
                def __init__(self, probs):
                    self.problems = probs

                def is_fail(self):
                    return bool(self.problems)

            rfg = resume_fails_gate(gate=lambda ps: [_StubFinding(["missing employer"]) if "open-rn" in str(p) else None for p in ps])
            check("resume-fails-gate emits HIGH for failing unsent PDF",
                  len(rfg) == 1 and rfg[0].severity == "HIGH" and "open-rn" in rfg[0].what)
            check("resume-fails-gate quiet when gate passes",
                  resume_fails_gate(gate=lambda ps: [_StubFinding([]) for _ in ps]) == [])

            # master_review_note (optional, non-blocking)
            (tp / "resume").mkdir()
            check("master_review_note quiet when no master resume.html", master_review_note() is None)
            (tp / "resume" / "resume.html").write_text("<h1>Resume</h1>", encoding="utf-8")
            check("master_review_note reports missing review file", "missing" in (master_review_note() or ""))
            want_sha = hashlib.sha256((tp / "resume" / "resume.html").read_bytes()).hexdigest()
            (tp / "resume" / "master-review.md").write_text(f"master sha256: {want_sha}\n", encoding="utf-8")
            check("master_review_note quiet on matching sha256", master_review_note() is None)
            (tp / "resume" / "master-review.md").write_text("notes only\n", encoding="utf-8")
            check("master_review_note reports missing sha256 line", "no 'master sha256:'" in (master_review_note() or ""))
            (tp / "resume" / "master-review.md").write_text("master sha256: " + ("0" * 64) + "\n", encoding="utf-8")
            check("master_review_note reports stale sha256", "now " + want_sha[:12] in (master_review_note() or ""))

            # outbound_older_than_map + stale_after_purge in a temp git repo
            (tp / "knowledge-base").mkdir()
            facts = tp / "knowledge-base" / "00-facts.md"
            facts.write_text("# Facts\n- **F-ONE:** Old claim.\n\n## 9. Machine block\n```text\nAcme\n```\n", encoding="utf-8")
            canon_f = tp / "scripts" / "canon.py"
            canon_f.parent.mkdir(parents=True, exist_ok=True)
            canon_f.write_text("RETIRED = []\n", encoding="utf-8")
            od = tp / "applications" / "mapped-acct"
            (od / "resume").mkdir(parents=True)
            (od / "resume" / "r.pdf").write_text("old pdf bytes", encoding="utf-8")
            (od / "application.md").write_text("Old answer.\n", encoding="utf-8")
            (od / "README.md").write_text("# Mapped\n", encoding="utf-8")
            (od / "jd-map.md").write_text("# Map\n", encoding="utf-8")
            if sh(["git", "--version"])[0] == 0:
                import time as _time
                subprocess.run(["git", "init", "-q"], cwd=tp, check=True)
                subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=tp, check=True)
                subprocess.run(["git", "config", "user.name", "t"], cwd=tp, check=True)
                subprocess.run(["git", "add", "."], cwd=tp, check=True)
                subprocess.run(["git", "commit", "-qm", "init"], cwd=tp, check=True)
                init_fc = _fact_commit()
                _time.sleep(1.1)
                # non-fact edit to 00-facts.md does not move _fact_commit
                facts.write_text("# Facts\nA prose note.\n- **F-ONE:** Old claim.\n\n## 9. Machine block\n```text\nAcme\n```\n", encoding="utf-8")
                subprocess.run(["git", "add", FACTS_FILE], cwd=tp, check=True)
                subprocess.run(["git", "commit", "-qm", "prose"], cwd=tp, check=True)
                check("_fact_commit ignores non-fact prose edit", _fact_commit() == init_fc)
                _time.sleep(1.1)
                # comment-only edit on F- line does not move _fact_commit
                facts.write_text("# Facts\nA prose note.\n- **F-ONE:** Old claim. <!-- canon:allow x -->\n\n## 9. Machine block\n```text\nAcme\n```\n", encoding="utf-8")
                subprocess.run(["git", "add", FACTS_FILE], cwd=tp, check=True)
                subprocess.run(["git", "commit", "-qm", "comment"], cwd=tp, check=True)
                check("_fact_commit ignores comment-only edit on F- line", _fact_commit() == init_fc)
                _time.sleep(1.1)
                # real edit inside ## 9. Machine block triggers _fact_commit and stale_after_purge
                facts.write_text("# Facts\nA prose note.\n- **F-ONE:** New claim.\n\n## 9. Machine block\n```text\nAcme Corp\n```\n", encoding="utf-8")
                subprocess.run(["git", "add", FACTS_FILE], cwd=tp, check=True)
                subprocess.run(["git", "commit", "-qm", "fact"], cwd=tp, check=True)
                fc = _fact_commit(purge_only=True)
                check("_fact_commit detects real fact and ## 9. machine-block edit", fc is not None)
                sap = stale_after_purge()
                check("stale-after-purge flags unsent PDFs predating fact change",
                      any("mapped-acct" in f.what for f in sap) and not any("EXAMPLE-demo" in f.what for f in sap))
                # matching RERENDER_STAMP clears mapped-acct
                h16 = hashlib.sha256((od / "resume" / "r.pdf").read_bytes()).hexdigest()[:16]
                (od / "README.md").write_text(
                    f"# Mapped\nre-rendered byte-identical @{int(_time.time()) + 5} resume/r.pdf sha256:{h16}\n",
                    encoding="utf-8",
                )
                check("stale-after-purge clears on matching byte-identical stamp",
                      not any("mapped-acct" in f.what for f in stale_after_purge()))
                # wrong hash stays flagged
                (od / "README.md").write_text(
                    f"# Mapped\nre-rendered byte-identical @{int(_time.time()) + 5} resume/r.pdf sha256:{'0' * 16}\n",
                    encoding="utf-8",
                )
                check("stale-after-purge stays flagged on wrong stamp hash",
                      any("mapped-acct" in f.what for f in stale_after_purge()))
                # outbound-older-than-map flags application.md older than fact change
                oom = outbound_older_than_map()
                check("outbound-older-than-map flags file older than 00-facts change",
                      any("mapped-acct" in f.what and "application.md" in f.what for f in oom))
                check("outbound-older-than-map ignores referrals.md",
                      not any("referrals.md" in f.what for f in oom))
                # _canon_commit_misses_pdfs skips deck-scoped addition
                canon_f.write_text(
                    'RETIRED = [\n    {"id": "deck-only", "pattern": r"xyz", "scope": "deck/"},\n]\n',
                    encoding="utf-8",
                )
                subprocess.run(["git", "add", CANON_FILE], cwd=tp, check=True)
                subprocess.run(["git", "commit", "-qm", "deck rule"], cwd=tp, check=True)
                rc_s, sha_s = sh(["git", "rev-parse", "--short", "HEAD"])
                check("_canon_commit_misses_pdfs skips deck-scoped entry",
                      rc_s == 0 and _canon_commit_misses_pdfs(sha_s.strip()))
            else:
                check("stale-after-purge / outbound-older-than-map git checks skipped (git absent)", True)
        finally:
            REPO = saved_repo

    exercised = {"ready-but-never-sent", "stale-after-purge", "resume-fails-gate",
                 "outbound-older-than-map", "paste-kit-incomplete", "stale-work-sample",
                 "status-contradiction", "live-site-drift",
                 "unpushed-commits", "fill-claimed-not-evidenced", "cover-missing",
                 "duplicate-application", "recruiter-availability-unsourced",
                 "tracker-behind-dossier", "tracker-unparseable"}
    # No site configured is "not checked", never a match.
    _su, _ss = LIVE_RESUME_URL, SITE
    try:
        LIVE_RESUME_URL, SITE = None, None
        _line = live_site_status()
        check("live-site: no site configured reads NOT checked, never 'matches the repo'",
              "NOT checked" in _line and "no site configured" in _line)
        LIVE_RESUME_URL = "https://example.com/resume.pdf"
        check("live-site: a configured URL reads as checked", live_site_status().startswith("live site: checked"))
    finally:
        LIVE_RESUME_URL, SITE = _su, _ss
    registered = {name for name, _ in CHECKS}
    missing = registered - exercised
    check(f"every registered check is exercised (missing: {sorted(missing) or 'none'})", not missing)

    # No tracker, or a broken config.py: said plainly, exit 3, never CLEAN and never a traceback.
    def _run_copy(config_body: str | None, tracker: bool) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as td:
            scripts = Path(td) / "scripts"
            scripts.mkdir()
            shutil.copy(Path(__file__), scripts / "throughput.py")
            shutil.copy(Path(__file__).with_name("records.py"), scripts / "records.py")
            if config_body is not None:
                (scripts / "config.py").write_text(config_body, encoding="utf-8")
            if tracker:
                (Path(td) / "pipeline").mkdir()
                (Path(td) / "pipeline" / "tracker.html").write_text("APPLICATIONS=[\n]\nNETWORK=[\n]\n", encoding="utf-8")
            r = subprocess.run([sys.executable, str(scripts / "throughput.py")], capture_output=True, text=True)
            return r.returncode, r.stdout + r.stderr
    rc, out = _run_copy(None, False)
    check("no tracker: says not checked and exits 3, no CLEAN, no traceback",
          rc == 3 and out.strip() == NO_TRACKER)
    rc, out = _run_copy(None, True)
    check("a tracker with no rows and no config.py still runs the checks (exit 0)", rc == 0 and "CLEAN" in out)
    rc, out = _run_copy("X = 1\nOPERATOR_NAME = = 'Jordan'\n", True)
    check("broken config.py (syntax): exit 3, names the file and line 2, no traceback",
          rc == 3 and "scripts/config.py line 2" in out and "Traceback" not in out)
    rc, out = _run_copy("X = 1\n\nY = undefined_name\n", True)
    check("broken config.py (error while it runs): exit 3, names line 3, no traceback",
          rc == 3 and "scripts/config.py line 3" in out and "Traceback" not in out)
    rc, out = _run_copy("OPERATOR_NAME = 5\nSITE_CHECKOUT_PATH = 7\n", True)
    check("settings of the wrong type or missing ones do not crash it", rc == 0 and "Traceback" not in out)

    print("throughput.py selftest: real shapes from this repo\n")
    for label, ok, _ in results:
        print(f"  {'✓' if ok else '✗'} {label}")
    print()
    if failed:
        print(f"SELFTEST FAILED: {failed} of {passed + failed} wrong")
        return 1
    print(f"SELFTEST OK: {passed}/{passed + failed}")
    return 0


def live_site_status() -> str:
    """One honest line on the live-site check: checked, or not checked and why. A copy with no site
    configured has nothing to compare, and that is never reported as a match."""
    if not LIVE_RESUME_URL and not SITE:
        return ("live site: NOT checked: no site configured (set LIVE_RESUME_URL or SITE_CHECKOUT_PATH "
                "in scripts/config.py if you publish a résumé).")
    return "live site: checked against " + (LIVE_RESUME_URL or str(SITE))


NO_TRACKER = "throughput: no tracker yet: not checked (pipeline/tracker.html is missing)"


def main(argv: list[str]) -> int:
    if "--selftest" in argv:
        return selftest()
    if CONFIG_ERROR:
        print(f"throughput: not checked: {CONFIG_ERROR}")
        print("  Fix that line and run this again. NOT a pass: nothing was checked.")
        return 3
    if not (REPO / "pipeline" / "tracker.html").is_file():
        print(NO_TRACKER)
        return 3
    findings: list[Finding] = []
    for _, fn in CHECKS:
        findings.extend(fn())

    print("throughput.py: the gates that guard the GOAL (interview calls), not the truth")
    print("  checks: a finished résumé that never went out · a dossier that contradicts itself ·")
    print("          the live site drifting from the repo · commits held back")
    print("  NOT checked: whether a submitted application was any good, and whether a form's fields")
    print("               were really filled; only a browser sees that (§14 DOM verification).")
    site_line = live_site_status()
    print(f"  {site_line}")
    mr_note = master_review_note()
    if mr_note:
        print(f"  {mr_note}")
    _open_fc, _behind_fc = fill_claims_split()
    if _behind_fc:
        print(f"  fill evidence: {len(_behind_fc)} already-sent dossier(s) left behind (not listed)")
    if not findings:
        tail = ("and the live site matches the repo." if site_line.startswith("live site: checked")
                else "(the live site was not checked; see above).")
        print(f"\nCLEAN: nothing finished is sitting idle {tail}")
        return 0
    order = {"HIGH": 0, "MEDIUM": 1}
    print(f"\n{len(findings)} ITEM(S) COSTING YOU APPLICATIONS:\n")
    for f in sorted(findings, key=lambda x: order.get(x.severity, 9)):
        print(f.render())
        print()
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
