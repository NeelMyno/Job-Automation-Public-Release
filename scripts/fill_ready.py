#!/usr/bin/env python3
"""fill_ready.py: the application-form gate, from pre-fill checks through handover.

Subcommands:
  pre <dossier> [--dom <readback.json>] [--tabs-file <tabs.txt>]
      Before opening or refilling a form. Blocks on:
        - cover/resume bundle checks (missing cover unless `Cover slot: none`,
          voice_check floor on cover source note, stale cover PDF vs note, resume_gate);
        - unchecked `- [ ] BLOCKING:` lines under `OPERATOR ACTIONS` in review-passes.md;
        - a dossier already submitted (`## SUBMITTED` or tracker row in a submitted state);
        - duplicate applied job under another tracker row, or `--dom` showing submitted/wrong job;
        - open submitted tab when `--tabs-file` is passed (skipped with a note when omitted);
        - cover PDF text mismatch vs cover-letter.html or cover-note.md;
        - resume PDF text mismatch vs fresh render of resume.html;
        - tailored resume `résumé sha256:` missing or stale in resume/review-passes.md;
        - an ATS whose routing in scripts/ats_routing.json is explicitly set to `paste-kit-only`.
      Master resume review is optional: when missing or stale, prints one note and never refuses.

  handover <dom.json|dir> ... [--dossier <d>]
      After filling, checks scripts/form_blanks.js read-back JSON(s):
        - submission confirmation page or already-submitted dossier;
        - uploads (resume/cover attached, exact filename and byte size, Cover slot matching,
          resume combobox picks, no_resume_field hosts);
        - blanks outside the allowed list (salary, captcha, legal employer name, social handles,
          referral name, middle name, address line 3, tax district, optional alt phone,
          e-signature USER note, conditional follow-up note, honeypot);
        - empty cover-equivalent and additional-notes boxes;
        - additional-notes box short casual-note check (no employer/project name, work claim,
          digit, or over 60 words);
        - React controlled-field mismatches (`mismatched`);
        - work-history description boxes matching resume bullets verbatim;
        - work-authorization DOM values checked via visa_gate.py against 12-application-answers.md;
        - generic proximity-No relocation check and filled KB-12 section 5c Yes/No rows;
        - typed free text appearing word-for-word in the dossier's writer files and in the right field;
        - warning when `unreadableFrames > 0`.

  tabs [--file <path> | -]
      Labels a list of open browser tab URLs against pipeline/tracker.html (APPLICATIONS only).
      Never opens, drives, or closes a browser; pass text from the browser tool's `list_pages`.

  report --requested N <dom.json|dir> ... [--dossier <d>, for one form]
      The only fill count to report: "filled X of N, verified by DOM".

  bullets [<dossier>]
      Prints each role's resume bullets (dossier resume first, then master, then a legacy 07-master-resume.md if present).

  gates <dossier> [--writing]
      Runs verify_claims, resume_gate, voice_check --sendable, resume-current,
      outreach_format (only when referrals.md exists), pre, and seniority_gate in one call.

  resume-current <dossier>
      Compares the dossier resume PDF text against a fresh render of resume.html.

  restamp <dossier>
      Updates `résumé sha256:` at top of resume/review-passes.md after resume_gate and
      verify_claims both exit 0. Uses config.local_stamp().

  master
      Reports whether resume/master-review.md matches the current master resume (optional note).

  <dossier>
      Legacy cover + resume bundle check only.

  --selftest
      Runs sandboxed tests across multiple fields (zero reads of live user files).

Exit codes:
  0 = pass (or optional note)
  1 = tabs: submitted tab open; gates: a gate failed; resume-current: mismatch
  2 = BLOCKED (pre, handover, report, restamp, legacy)
  3 = usage error or NOT CHECKED (missing read-back, missing tab list/tracker, missing renderer)
"""
from __future__ import annotations

import collections
import contextlib
import hashlib
import html
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

if __name__ == "__main__" and "--selftest" in sys.argv:  # a throwaway copy that holds none of your files
    import voice_check
    voice_check.selftest_in_sandbox(__file__)

REPO = Path(__file__).resolve().parent.parent
VOICE_CHECK = REPO / "scripts" / "voice_check.py"
TRACKER = REPO / "pipeline" / "tracker.html"
RESUME = REPO / "resume" / "resume.html"
FACTS = REPO / "knowledge-base" / "00-facts.md"
KB07 = REPO / "knowledge-base" / "07-master-resume.md"
KB12 = REPO / "knowledge-base" / "12-application-answers.md"
ATS_ROUTING = Path(__file__).resolve().parent / "ats_routing.json"
sys.path.insert(0, str(REPO / "scripts"))
from records import plain_quotes  # noqa: E402

SUBMITTED_STATES = {"applied", "interview", "offer", "rejected", "ghosted"}

# Scratch copies of a dossier live here; they are never filled or sent.
TMP_ROOT: Path | None = REPO / ".claude" / "tmp"
TRIAL_ROOT: Path | None = TMP_ROOT / "voice-trial"

NOTE_NAMES = ("cover-note.md", "cover-letter.md", "message.md")


def _resolves_under(path, root: Path | None) -> bool:
    if root is None or path is None:
        return False
    try:
        return Path(path).resolve().is_relative_to(root.resolve())
    except (OSError, RuntimeError, ValueError):
        return False


def is_trial_copy(dossier) -> bool:
    """True when dossier resolves under TRIAL_ROOT (skips only the tracker-row submit match)."""
    return _resolves_under(dossier, TRIAL_ROOT)


def tmp_copy_fails(dossier) -> list[str]:
    """Blocks filling or sending a scratch copy under TMP_ROOT."""
    if dossier is not None and _resolves_under(dossier, TMP_ROOT):
        return [
            f"{dossier} is a scratch copy under {TMP_ROOT}: it is never filled or sent. "
            "Fill the real dossier under applications/."
        ]
    return []


def _forward_exempt(dossier: Path | None) -> bool:
    """True for a dossier built before the word-for-word rule on typed text began (forward_only.py)."""
    if dossier is None:
        return False
    try:
        import forward_only
        return bool(forward_only.exempt(dossier, "typed-on-record"))
    except Exception:
        return False


def _local_stamp() -> str:
    try:
        import config  # type: ignore
        return config.local_stamp()
    except Exception:
        from datetime import datetime
        t = datetime.now().astimezone()
        return f"{t:%Y-%m-%d} {t.strftime('%I:%M %p').lstrip('0')} {t.tzname() or ''}".rstrip()


def resolve_dossier(arg) -> Path:
    d = Path(arg)
    return d if d.is_absolute() else REPO / d


def dossier_rel(dossier: Path) -> str:
    try:
        return str(dossier.resolve().relative_to(REPO.resolve()))
    except ValueError:
        return str(dossier)


# ============================ bundle (cover + resume) ============================

def find_cover_note(cover_dir: Path) -> Path | None:
    for name in NOTE_NAMES:
        p = cover_dir / name
        if p.is_file():
            return p
    mds = sorted(cover_dir.glob("*.md"))
    if mds:
        return max(mds, key=lambda p: p.stat().st_size)
    return None


def sendable_body(text: str) -> str:
    """The cover note's sendable body, delegated to voice_check.sendable_prose() so both agree."""
    import voice_check
    return voice_check.sendable_prose(text).strip()


def voice_hits(path: Path) -> list[str]:
    """voice_check.py floor hits on the note's sendable body ([] = clean)."""
    body = sendable_body(path.read_text(encoding="utf-8", errors="replace"))
    r = subprocess.run(
        [sys.executable, str(VOICE_CHECK), "-"],
        input=body, capture_output=True, text=True,
    )
    if r.returncode == 0:
        return []
    hits = [ln.strip() for ln in r.stdout.splitlines() if re.match(r"\s*\[[^\]]+\]", ln)]
    return hits or [f"voice_check exit {r.returncode}"]


def voice_clean(path: Path) -> bool:
    return not voice_hits(path)


COVER_SLOTS = ("upload", "attachment", "text", "none", "unknown")
COVER_SLOT_RX = re.compile(
    r"(?im)^[\s*_>-]*cover slot[*_]*\s*:[*_]*\s*(" + "|".join(COVER_SLOTS) + r")\b(?:\W*field\s+(\d+))?"
)
PORTFOLIO_FILE = re.compile(
    r"portfolio|case\s*stud|work\s*samples?|samples?\s+of\s+(?:your\s+)?work|shows?\s+your\s+work",
    re.I,
)
WHY_US_FILE = re.compile(
    r"^\W*why\b|\bwhat\s+(?:excites|draws|interests)\s+you\b|\binterested\s+in\s+joining\b",
    re.I,
)


def file_field_kind(label: str) -> str:
    """`portfolio`, `why-us`, or `attachment` for a non-resume, non-cover file field."""
    if PORTFOLIO_FILE.search(label or ""):
        return "portfolio"
    if WHY_US_FILE.search(label or ""):
        return "why-us"
    return "attachment"


def captured_label(text: str, n: str) -> str:
    """Field n's label from application.md's `## Form fields` section, or ''."""
    sec = re.search(r"(?ms)^## Form fields.*?(?=^## |\Z)", text)
    m = re.search(rf"(?m)^\s*{re.escape(str(n))}\.\s*(.+)$", sec.group(0)) if sec else None
    return m.group(1) if m else ""


def cover_slot(dossier: Path) -> str:
    """Reads `Cover slot: upload|attachment|text|none|unknown (field N)` from application.md."""
    f = dossier / "application.md"
    text = f.read_text(encoding="utf-8", errors="replace") if f.is_file() else ""
    m = COVER_SLOT_RX.search(text)
    if not m:
        return ""
    slot = m.group(1).lower()
    if slot == "attachment" and m.group(2) and file_field_kind(captured_label(text, m.group(2))) != "attachment":
        return "none"
    return slot


def resume_format_fails(dossier: Path) -> list[str]:
    """Checks every resume PDF and resume*.html in dossier/resume/ via resume_gate."""
    rdir = dossier / "resume"
    if not rdir.is_dir():
        return []
    import resume_gate
    is_res_pdf = getattr(resume_gate, "is_resume_artifact", lambda p: "cover" not in p.name.lower())
    pdfs = [p for p in sorted(rdir.glob("*.pdf")) if is_res_pdf(p)]
    htmls = sorted(rdir.glob("resume*.html"))
    out = []
    for f in pdfs:
        found = resume_gate.check_pdf(f)
        for p in (list(found.problems) if found else []):
            out.append(f"resume {f.name}: {p}")
    fmt_fn = getattr(resume_gate, "format_problems", None)
    trace_fn = getattr(resume_gate, "tailoring_trace", None)
    is_dos_fn = getattr(resume_gate, "is_dossier_resume", None)
    for f in htmls:
        if callable(fmt_fn):
            raw = re.sub(r"<style.*?</style>", "", f.read_text(encoding="utf-8", errors="replace"), flags=re.S)
            raw = re.sub(r"<(div|li|h\d|p|br)\b", r"\n<\1", raw)
            plain = html.unescape(re.sub(r"<[^>]+>", "", raw))
            for p in fmt_fn(plain, f):
                out.append(f"resume {f.name}: {p}")
        if callable(trace_fn) and (not callable(is_dos_fn) or is_dos_fn(f)):
            res = trace_fn(f)
            probs = res[0] if isinstance(res, tuple) else res
            for p in probs:
                out.append(f"resume {f.name}: {p}")
    return out


def dossier_pdf(dossier: Path, sub: str) -> Path | None:
    d = dossier / sub
    if not d.is_dir():
        return None
    pdfs = sorted(d.glob("*.pdf"))
    if sub == "resume" and pdfs:
        try:
            import resume_gate
            is_res = getattr(resume_gate, "is_resume_artifact", None)
            if callable(is_res):
                res_pdfs = [p for p in pdfs if is_res(p)]
                if res_pdfs:
                    return res_pdfs[0]
        except Exception:
            pass
    return pdfs[0] if pdfs else None


def check_dossier(dossier: Path) -> list[str]:
    """Return a list of bundle failure strings (empty == ready to fill)."""
    fails = resume_format_fails(dossier)
    cover_dir = dossier / "cover-letter"
    pdfs = sorted(cover_dir.glob("*.pdf")) if cover_dir.is_dir() else []

    if not pdfs and cover_slot(dossier) == "none":
        return fails
    if not pdfs:
        fails.append(
            "no cover-letter PDF in the bundle (written whenever application.md's `Cover slot:` is not "
            "`none`). Render and check a cover before filling the form."
        )
        note = find_cover_note(cover_dir) if cover_dir.is_dir() else None
        if note and not voice_clean(note):
            hits = voice_hits(note)
            fails.append(f"cover source {note.name} also fails voice_check: {'; '.join(hits[:3])}.")
        return fails

    cover_pdf = pdfs[0]
    note = find_cover_note(cover_dir)
    if note is None:
        fails.append(
            "cover-letter PDF present but no source note found to voice-check "
            "(expected cover-note.md). Cannot confirm the copy is clean."
        )
        return fails

    hits = voice_hits(note)
    if hits:
        fails.append(
            f"cover source {note.name} fails voice_check: {'; '.join(hits[:3])}. "
            "Fix that line in the note, then re-render before filling."
        )

    if cover_pdf.stat().st_mtime + 1 < note.stat().st_mtime:
        fails.append(
            f"cover PDF ({cover_pdf.name}) is OLDER than its note ({note.name}): "
            "the note was edited but not re-rendered. Re-render before filling."
        )
    return fails


def run(dossier_arg: str) -> int:
    dossier = resolve_dossier(dossier_arg)
    if not dossier.is_dir():
        print(f"fill_ready: usage error, no such dossier: {dossier_arg}")
        return 3
    fails = tmp_copy_fails(dossier) + check_dossier(dossier)
    name = dossier.name
    if fails:
        print(f"fill_ready: BLOCKED, {name} is NOT ready to fill ({len(fails)} issue(s)). Do not open the browser.")
        for f in fails:
            print(f"  [BLOCK] {f}")
        return 2
    print(f"fill_ready: OK, {name} has a present, voice-clean, current cover-letter PDF.")
    return 0


# ============================ pre: blocking actions ============================

HEADING_RE = re.compile(r"^(#{1,6})\s")
SECTION_MARK = "OPERATOR ACTIONS"
UNCHECKED_RE = re.compile(r"^\s*-\s\[ \]\sBLOCKING:\s*(.+)$")


def scan_blocking(text: str, label: str) -> list[tuple[str, int, str]]:
    """[(label, lineno, item_text)] for unchecked BLOCKING lines under an OPERATOR ACTIONS heading."""
    hits = []
    in_section = False
    section_level = 0
    for lineno, line in enumerate(text.splitlines(), 1):
        m = HEADING_RE.match(line)
        if m:
            level = len(m.group(1))
            if SECTION_MARK in line.upper():
                in_section = True
                section_level = level
            elif in_section and level <= section_level:
                in_section = False
        elif in_section:
            u = UNCHECKED_RE.match(line)
            if u:
                hits.append((label, lineno, u.group(1).strip()))
    return hits


def blocking_fails(dossier: Path) -> list[str]:
    out = []
    for f in sorted(set(dossier.rglob("review-passes.md"))):
        for label, lineno, item in scan_blocking(f.read_text(encoding="utf-8", errors="replace"), str(f)):
            out.append(f"unchecked operator action {label}:{lineno}  - [ ] BLOCKING: {item}")
    return out


# ============================ tracker, tab matching, submitted checks ============================

URL_RX = re.compile(r"""https?://[^\s"'<>`\]\)]+""", re.I)
FORM_TAILS = {"application", "apply", "applications", "thanks", "thank-you", "confirmation"}


def tab_urls(text: str) -> list[str]:
    """Every URL in the input, in order. Takes a plain list or pasted browser tool output."""
    return [u.rstrip(".,;") for u in URL_RX.findall(text or "")]


def job_ids(url: str) -> set[str]:
    out = set(re.findall(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", url or ""))
    out |= set(re.findall(r"(?<![0-9A-Za-z])\d{6,}(?![0-9])", url or ""))
    out |= set(re.findall(r"am9icG9zdD[A-Za-z0-9_-]{10,}", url or ""))
    out |= set(re.findall(r"/p/([0-9a-f]{8,}[^/?#]*)", url or ""))
    return out


def page_key(url: str) -> str | None:
    """Host plus path, without query, trailing slash, or form-step tail. None for bare site root."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    host = host[4:] if host.startswith("www.") else host
    segs = [s for s in parts.path.split("/") if s]
    while segs and segs[-1].lower() in FORM_TAILS:
        segs.pop()
    return f"{host}/{'/'.join(segs)}".lower() if host and segs else None


def tracker_rows(text: str) -> list[dict]:
    """Reads const APPLICATIONS rows only; NETWORK rows are people, never jobs."""
    m = re.search(r"const APPLICATIONS\s*=\s*\[(.*?)\n\s*\];", plain_quotes(text or ""), re.S)
    if not m:
        return []
    rows = []
    for r in re.findall(r"\{\s*co:.*?(?=\n\s*\{\s*co:|\Z)", m.group(1), re.S):
        co = re.search(r'co:\s*"([^"]*)"', r)
        st = re.search(r'status:\s*"([^"]*)"', r)
        role = re.search(r'role:\s*"([^"]*)"', r)
        folder = re.search(r'folder:\s*"(?:applications/)?([^"]+)"', r)
        urls = URL_RX.findall(r)
        rows.append({
            "co": co.group(1).replace("\\u0022", '"') if co else "?",
            "role": role.group(1).replace("\\u0022", '"') if role else "?",
            "status": st.group(1) if st else "?",
            "folder": folder.group(1) if folder else None,
            "urls": urls,
            "pages": {k for k in (page_key(u) for u in urls) if k},
            "apply": (re.search(r'apply:\s*"([^"]*)"', r).group(1)
                      if re.search(r'apply:\s*"([^"]*)"', r) else ""),
        })
    return rows


def has_submitted_heading(folder: str | None) -> bool:
    if not folder:
        return False
    p = REPO / "applications" / folder / "application.md"
    try:
        return "\n## SUBMITTED" in "\n" + p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def _id_in(job_id: str, text: str) -> bool:
    return re.search(r"(?<![0-9A-Za-z])" + re.escape(job_id) + r"(?![0-9A-Za-z])", text) is not None


def classify_tab(url: str, rows: list[dict], heading=has_submitted_heading) -> tuple[str, list[dict]]:
    ids = job_ids(url)
    key = page_key(url)
    hits = [
        r for r in rows
        if any(_id_in(i, " ".join(r.get("urls", []))) for i in ids)
        or (key and key in r.get("pages", set()))
    ]
    if any(r["status"] in SUBMITTED_STATES or heading(r["folder"]) for r in hits):
        return "SUBMITTED", hits
    if hits and all(r["status"] == "passed" for r in hits):
        return "CLOSED", hits
    return ("OPEN" if hits else "NO MATCH"), hits


def submitted_fails(dossier: Path, rows: list[dict] | None = None) -> list[str]:
    """Blocks opening or refilling an already-submitted dossier."""
    out = []
    app = dossier / "application.md"
    if app.is_file() and "\n## SUBMITTED" in "\n" + app.read_text(encoding="utf-8", errors="replace"):
        out.append(
            f"{dossier.name} is already SUBMITTED (application.md carries `## SUBMITTED`). "
            "Never open or refill it."
        )
    if rows is None:
        rows = tracker_rows(TRACKER.read_text(encoding="utf-8", errors="replace")) if TRACKER.is_file() else []
    if is_trial_copy(dossier):
        return out
    for r in rows:
        if r["folder"] == dossier.name and r["status"] in SUBMITTED_STATES:
            out.append(
                f"tracker row {r['co']} / {r['role']} is status `{r['status']}`: already submitted. "
                "Never open or refill it."
            )
    return out


# ============================ ATS routing (data: scripts/ats_routing.json) ============================

def load_routing() -> dict:
    try:
        return json.loads(ATS_ROUTING.read_text(encoding="utf-8"))["ats"]
    except (OSError, ValueError, KeyError):
        return {}


def ats_of(url: str, routing: dict | None = None):
    routing = load_routing() if routing is None else routing
    for name, r in routing.items():
        if any(h in (url or "") for h in r.get("hosts", [])):
            return name, r
    return None, None


def dossier_apply_url(dossier: Path, rows: list[dict] | None = None) -> str:
    if rows is None:
        rows = tracker_rows(TRACKER.read_text(encoding="utf-8", errors="replace")) if TRACKER.is_file() else []
    for r in rows:
        if r["folder"] == dossier.name and r.get("apply"):
            return r["apply"]
    return ""


def routing_fails(url: str, routing: dict | None = None) -> list[str]:
    """Blocks only hosts explicitly opted into `paste-kit-only` in ats_routing.json."""
    name, r = ats_of(url, routing)
    if r and r.get("route") == "paste-kit-only":
        why = r.get("why", "")
        return [
            f"{name} ({url[:70]}) is routed paste-kit-only: {why} "
            f"Write `## {name} paste kit` and hand the user the direct link."
        ]
    return []


# ============================ form state before fill ============================

def form_state_fails(
    dossier: Path,
    rows: list[dict],
    dom: dict | None = None,
    urls: list[str] | None = None,
    heading=has_submitted_heading,
) -> list[str]:
    """Checks duplicate applied job, --dom state/match, and open submitted tabs (when urls are supplied)."""
    out = []
    url = dossier_apply_url(dossier, rows)
    ids = job_ids(url) if url else set()
    key = page_key(url) if url else None

    def _row_ids(r):
        return job_ids(" ".join(r.get("urls", [])))

    hits = [
        r for r in rows
        if r["folder"] != dossier.name
        and (
            (ids and (ids & _row_ids(r)))
            or (key and key in r.get("pages", set()))
        )
        and (r["status"] in SUBMITTED_STATES or heading(r["folder"]))
    ]
    if hits:
        desc = "; ".join(f'{h["co"]} / {h["role"]} / {h["status"]}' for h in hits)
        out.append(f"this job ({url[:70]}) is already applied to under {desc}. Apply only once.")

    if dom is not None:
        if dom.get("_error"):
            out.append(f"cannot read the form read-back {dom.get('_file')}: {dom['_error']}")
        else:
            turl = dom.get("url") or ""
            if dom.get("submitted"):
                out.append(
                    f"the tab ({turl[:70]}) shows a submission confirmation: it is submitted. "
                    "Close it; never refill it."
                )
            kind, tab_hits = classify_tab(turl, rows, heading=heading)
            if kind == "SUBMITTED" and not dom.get("submitted"):
                desc = "; ".join(f'{h["co"]} / {h["role"]} / {h["status"]}' for h in tab_hits)
                out.append(f"the tab ({turl[:70]}) is a submitted job: {desc}. Never refill it.")
            tids = job_ids(turl)
            if ids and tids and not (ids & tids):
                out.append(
                    f"the tab ({turl[:70]}) is not this dossier's job ({url[:70]}). "
                    "A stale or wrong tab gets the wrong answers."
                )

    if urls:
        sub = [u for u in urls if classify_tab(u, rows, heading=heading)[0] == "SUBMITTED"]
        if sub:
            out.append(
                f"{len(sub)} open tab(s) are submitted jobs ({sub[0][:70]}). "
                "Close them with the browser tool (close_page) before filling."
            )
    return out


# ============================ cover PDF & resume PDF currency ============================

def _norm_text(t: str) -> str:
    return re.sub(r"\s+", " ", t or "").strip().casefold()


def _pdf_text(pdf: Path) -> str:
    """The PDF's text, from pdftotext, or from PyMuPDF where poppler is not installed."""
    try:
        r = subprocess.run(["pdftotext", "-layout", str(pdf), "-"], capture_output=True, text=True, timeout=60)
        return r.stdout if r.returncode == 0 else ""
    except FileNotFoundError:
        try:
            import fitz
        except ImportError:
            raise FileNotFoundError("pdftotext and PyMuPDF are both missing") from None
        with fitz.open(str(pdf)) as doc:
            return "\n".join(page.get_text() for page in doc)


_GREETING = re.compile(r"(?im)^\s*(?:hi|hey|hello|dear)\b[^\n,]{0,60},[ \t]*")
_GENERIC_SIGNOFF = re.compile(
    r"(?i)(?:^|[\s\n])(?:thanks|thank you|many thanks|best regards|kind regards|warm regards|"
    r"best|regards|sincerely|cheers|talk soon|yours)\s*[,.!]?\s+[A-Z][\w' .-]{0,60}\s*$"
)
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"'(\[])")


def _clean_prose(text: str) -> str:
    s = (text or "").replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _split_sentences(body: str) -> list[str]:
    b = _clean_prose(body)
    if not b:
        return []
    return [x.strip() for x in _SENT_SPLIT.split(b) if x.strip()]


def _cover_body(text: str, need_greeting: bool) -> list[str] | None:
    """Body sentences (greeting and closing sign-off removed), or None when structure is unreadable."""
    greeting = _GREETING.search(text or "")
    if greeting is None and need_greeting:
        return None
    body = _clean_prose(text[greeting.end():] if greeting else text)
    m = _GENERIC_SIGNOFF.search(body)
    if m is None:
        return None
    return _split_sentences(body[:m.start()])


def _letter_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(style|script|head)\b[^>]*>.*?</\1>", " ", raw)
    return "\n\n".join(
        html.unescape(re.sub(r"<[^>]+>", "", p)).strip()
        for p in re.findall(r"(?is)<p\b[^>]*>(.*?)</p>", raw)
    )


def writer_letters(dossier: Path) -> list[str]:
    cover = dossier / "cover-letter"
    out = []
    html_f = cover / "cover-letter.html"
    if html_f.is_file():
        raw = re.sub(r"(?i)<br\s*/?>", " ", html_f.read_text(encoding="utf-8", errors="replace"))
        letter = _letter_text(raw).strip()
        if letter:
            out.append(letter)
    note = find_cover_note(cover) if cover.is_dir() else None
    if note is not None:
        body = sendable_body(note.read_text(encoding="utf-8", errors="replace"))
        if body:
            out.append(body)
    return out


def cover_pdf_fails(dossier: Path, totext=_pdf_text) -> list[str]:
    """Rendered cover PDF body sentences must match cover-letter.html or cover-note.md verbatim."""
    pdf = dossier_pdf(dossier, "cover-letter")
    if pdf is None:
        return []
    try:
        extracted = totext(pdf)
    except FileNotFoundError:
        return [
            f"cover PDF {pdf.name}: pdftotext is missing, so rendered text could not be checked "
            "(install poppler)."
        ]
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [f"cover PDF {pdf.name}: could not extract text ({exc})."]
    extracted = re.sub(r"-\n[ \t]*(?=[a-z])", "-", extracted)
    if _GREETING.search(extracted) is None:
        return [f"cover PDF {pdf.name}: could not identify the greeting."]
    sentences = _cover_body(extracted, need_greeting=True)
    if sentences is None:
        return [f"cover PDF {pdf.name}: could not identify the sign-off."]
    if not sentences:
        return [f"cover PDF {pdf.name}: no body sentences extracted."]
    best, best_hit = None, -1
    for text in writer_letters(dossier):
        expected = _cover_body(text, need_greeting=False) or []
        if expected == sentences:
            return []
        hit = sum(1 for a, b in zip(expected, sentences) if a == b)
        if expected and hit > best_hit:
            best, best_hit = expected, hit
    if best is None:
        return [
            f"cover PDF {pdf.name}: no writer letter (cover-letter.html or cover-note.md with "
            "a greeting and sign-off) to compare against."
        ]
    for i, sentence in enumerate(sentences):
        if i >= len(best) or best[i] != sentence:
            return [f"cover PDF {pdf.name}: sentence {i + 1} differs from the writer's letter: {sentence}"]
    return [
        f"cover PDF {pdf.name}: rendered letter stops after sentence {len(sentences)} of {len(best)} "
        f"(missing: {best[len(sentences)]})."
    ]


def resume_pdf_check(dossier: Path, render=None, totext=_pdf_text) -> tuple[str, list[str]]:
    """Returns (status, messages): status in ('ok', 'fail', 'not_checked')."""
    html_p = dossier / "resume" / "resume.html"
    pdf_p = dossier_pdf(dossier, "resume")
    if not html_p.is_file() or pdf_p is None:
        missing = "resume.html" if not html_p.is_file() else "resume PDF"
        return "fail", [f"resume: {missing} is missing."]
    if render is None:
        from resume_gate import _render_html as render
    fresh = render(html_p)
    if fresh is None:
        return "not_checked", ["resume: could not render resume.html (weasyprint missing or failed); NOT checked."]
    try:
        try:
            a, b = _norm_text(totext(pdf_p)), _norm_text(totext(fresh))
        except FileNotFoundError:
            return "not_checked", ["resume: pdftotext is missing (install poppler); NOT checked."]
    finally:
        Path(fresh).unlink(missing_ok=True)
    if a == b:
        return "ok", []
    i = next((k for k in range(min(len(a), len(b))) if a[k] != b[k]), min(len(a), len(b)))
    return "fail", [
        f'resume PDF does not match resume.html: PDF reads "...{a[max(0, i - 40):i + 60]}..." '
        f'where a fresh render reads "...{b[max(0, i - 40):i + 60]}...". '
        f'Re-render resume.html to "{pdf_p.name}".'
    ]


def resume_pdf_fails(dossier: Path, render=None, totext=_pdf_text) -> list[str]:
    status, msgs = resume_pdf_check(dossier, render=render, totext=totext)
    return msgs if status == "fail" else []


def resume_current(d: str) -> int:
    dossier = resolve_dossier(d.rstrip("/"))
    if not dossier.is_dir():
        print(f"resume-current: no such dossier: {d}")
        return 3
    status, msgs = resume_pdf_check(dossier)
    if status == "not_checked":
        print("resume-current: NOT CHECKED: " + "; ".join(msgs))
        return 3
    if status == "fail":
        print("\n".join(msgs))
        return 1
    print("resume-current: OK, the PDF text matches a fresh render of resume.html.")
    return 0


def master_review_notes(note=None) -> list[str]:
    """Optional master resume review: at most one note, never a refusal (throughput.py owns the check)."""
    if note is None:
        try:
            from throughput import master_review_note as note
        except Exception:
            return []
    try:
        said = note()
    except Exception:
        return []
    return [said] if said else []


REVIEW_SHA = re.compile(r"r[eé]sum[eé] sha256[*_]*:[*_\s]*`?([0-9a-fA-F]{64})`?", re.I)
TRACE_TABLE = re.compile(r"(?m)^##\s+Changed lines\b[^\n]*$")


def review_sha_fails(dossier: Path) -> list[str]:
    """Requires top `résumé sha256:` in resume/review-passes.md for tailored resumes."""
    rdir = dossier / "resume"
    tail = rdir / "tailoring.md"
    if not tail.is_file() or not TRACE_TABLE.search(tail.read_text(encoding="utf-8", errors="replace")):
        return []
    html_p = rdir / "resume.html"
    if not html_p.is_file():
        return ["tailored resume (Changed lines table present) but resume/resume.html is missing."]
    now = hashlib.sha256(html_p.read_bytes()).hexdigest()
    rp = rdir / "review-passes.md"
    m = REVIEW_SHA.search(rp.read_text(encoding="utf-8", errors="replace")) if rp.is_file() else None
    if not m:
        return [
            "the tailored resume has no `résumé sha256:` line in resume/review-passes.md: "
            "run application-review (or restamp after review) so the hash matches resume.html."
        ]
    if m.group(1).lower() != now:
        return [
            f"the resume changed after its review (review-passes.md sha256 {m.group(1)[:12]}, "
            f"resume.html now {now[:12]}): run `python3 scripts/fill_ready.py restamp {dossier_rel(dossier)}`."
        ]
    return []


def restamp(d: str, runner=None) -> int:
    """Writes a new `résumé sha256:` section on top of resume/review-passes.md when gates pass."""
    runner = runner or _run_cmd
    dossier = resolve_dossier(d)
    rdir = dossier / "resume"
    html_p = rdir / "resume.html"
    if not html_p.is_file():
        print(f"fill_ready restamp: no {html_p}")
        return 2
    rel = dossier_rel(dossier)
    py = sys.executable
    bad = []
    for name, argv in (
        ("resume_gate", [py, "scripts/resume_gate.py", f"{rel}/resume/resume.html"]),
        ("verify_claims", [py, "scripts/verify_claims.py", rel]),
    ):
        code, out = runner(argv)
        if code != 0:
            snippet = " | ".join(l.strip() for l in out.splitlines() if l.strip())[-400:]
            bad.append(f"{name} exit {code}: {snippet}")
    if bad:
        print("fill_ready restamp: NOT stamped, fix the resume first:\n  " + "\n  ".join(bad))
        return 2
    sha = hashlib.sha256(html_p.read_bytes()).hexdigest()
    now = _local_stamp()
    section = (
        f"## Re-stamp after a resume edit ({now})\n"
        "resume_gate.py exit 0; verify_claims.py exit 0; no new review.\n"
        f"résumé sha256: {sha}\n\n"
    )
    rp = rdir / "review-passes.md"
    old = rp.read_text(encoding="utf-8", errors="replace") if rp.is_file() else ""
    m = re.search(r"(?m)^## ", old)
    if m:
        rp.write_text(old[:m.start()] + section + old[m.start():], encoding="utf-8")
    else:
        prefix = (old.rstrip("\n") + "\n\n") if old else ""
        rp.write_text(prefix + section, encoding="utf-8")
    print(f"fill_ready restamp: stamped {rel} resume sha256 {sha[:12]} (resume_gate 0, verify_claims 0)")
    return 0


def pre(
    dossier_arg: str,
    dom_path: str | None = None,
    urls: list[str] | None = None,
    tabs_file: str | None = None,
    *,
    writing: bool = False,
) -> int:
    dossier = resolve_dossier(dossier_arg)
    if not dossier.is_dir():
        print(f"fill_ready pre: no such dossier: {dossier_arg}")
        return 3
    notes = []
    if tabs_file is not None:
        try:
            urls = tab_urls(Path(tabs_file).read_text(encoding="utf-8", errors="replace"))
        except OSError as e:
            print(f"fill_ready pre: cannot read --tabs-file {tabs_file}: {e.strerror or e}")
            return 3
    elif urls is None:
        notes.append("open-tab check skipped; pass --tabs-file <path> from list_pages.")

    if not TRACKER.is_file():
        print("fill_ready pre: NOT CHECKED: pipeline/tracker.html is missing, so an earlier submission cannot be ruled out. "
              "Restore it (git checkout -- pipeline/tracker.html, or copy it back) and run this again.")
        return 3
    rows = tracker_rows(TRACKER.read_text(encoding="utf-8", errors="replace"))
    dom = load_doms([dom_path])[0] if dom_path else None
    if dom_path and dom is None:
        dom = {"_file": dom_path, "_error": "not a JSON object"}

    fails = submitted_fails(dossier, rows) + form_state_fails(dossier, rows, dom, urls)
    if dom_path:
        fails = tmp_copy_fails(dossier) + fails
    fails += blocking_fails(dossier) + check_dossier(dossier)
    if not writing:  # the writer's pass runs before the review that stamps the résumé
        fails += review_sha_fails(dossier)
    if not writing and not _is_submitted_dossier(dossier):
        fails += cover_pdf_fails(dossier)
        r_status, r_msgs = resume_pdf_check(dossier)
        if r_status == "fail":
            fails += r_msgs
        elif r_status == "not_checked":
            notes.extend(r_msgs)
    fails += routing_fails(dossier_apply_url(dossier, rows))
    notes += master_review_notes()

    if dom and not dom.get("_error") and (dom.get("unreadableFrames") or 0) > 0:
        notes.append(f"warning: {dom['unreadableFrames']} unreadable iframe(s) on the tab were not swept.")

    if fails:
        print(f"fill_ready pre: BLOCKED, {dossier.name} ({len(fails)} issue(s)). Do not open the browser.")
        for f in fails:
            print(f"  [BLOCK] {f}")
        for n in notes:
            print(f"  [NOTE] {n}")
        return 2

    name, r = ats_of(dossier_apply_url(dossier, rows))
    ats_note = f" ATS {name}: route `{r['route']}`." if r else ""
    if _resolves_under(dossier, TMP_ROOT):
        ats_note += " SCRATCH COPY: gates only, never fill or send it."
    print(
        f"fill_ready pre: OK, {dossier.name}: not submitted"
        f"{', the tab read-back is this job and unsubmitted' if dom else ''}"
        f", no unchecked BLOCKING items, bundle current.{ats_note}"
    )
    for n in notes:
        print(f"  [NOTE] {n}")
    return 0


# ============================ work history ============================

STRONG_LABEL = re.compile(
    r"^\s*start date end date delete\s*$|work history|position description|job description|role description|"
    r"responsibilit|\bduties\b|describe (your|the) (role|position|job|work)(?=\s*(?:$|[.,:;?*(]|at\b|for\b|in\s+(?:this|that|the)\s+(?:role|position|job)|there\b|here\b|history|experience|you\b))",
    re.I,
)
BARE_LABEL = re.compile(r"^\s*description\s*\*?\s*$", re.I)
PLACEHOLDER = re.compile(
    r"\[|^\s*(employer name|previous employer|your title|project name|bullet\b|bullet one|bullet two|bullet three)",
    re.I,
)


def norm(s: str) -> str:
    s = (s or "").replace("\u2019", "'").replace("\u2013", "-").replace("\u2014", "-")
    s = re.sub(r"(?m)^\s*[\u2022\-*]\s*", "", s)
    return re.sub(r"\s+", " ", s).strip()


def _text(fragment: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", " ", fragment)).strip()


def _title(fragment: str) -> str:
    return re.sub(r"\s+", " ", _text(fragment)).split(" \u00b7 ")[0].strip()


def roles_from_html(s: str) -> list[dict]:
    """Each role in a resume built on resume/resume.html: {employer, titles, bullets}."""
    s = re.sub(r"<style.*?</style>|<!--.*?-->", "", s, flags=re.S)
    roles = []
    for block in re.split(r'<div class="job"[^>]*>', s)[1:]:
        block = re.split(r"<h2\b", block)[0]
        co = re.search(r'<span class="co">(.*?)</span>', block, re.S)
        if not co:
            continue
        employer = re.sub(r"\s+", " ", _text(co.group(1)))
        titles = [_title(t) for t in re.findall(r'<div class="role-title">(.*?)</div>', block, re.S)]
        if not titles:
            head = re.search(r'<div class="job-title">(.*?)</div>', block, re.S)
            tail = re.sub(r"\s+", " ", _text(head.group(1))).split(" \u00b7 ", 1) if head else []
            titles = [tail[1].strip()] if len(tail) == 2 else []
        bullets = [norm(_text(b)) for b in re.findall(r"<li[^>]*>(.*?)</li>", block, re.S)]
        bullets = [b for b in bullets if b and not PLACEHOLDER.search(b)]
        if bullets and not PLACEHOLDER.search(employer):
            roles.append({"employer": employer, "titles": titles, "bullets": bullets})
    return roles


def roles_from_kb(s: str) -> list[dict]:
    """Legacy KB-07 fallback parser: **Employer, Title** (dates), then '- ' bullets."""
    s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    m = re.search(r"^### WORK EXPERIENCE\s*$(.*?)(?=^### |\Z)", s, re.S | re.M)
    if not m:
        return []
    roles, cur = [], None
    for line in m.group(1).splitlines():
        head = re.match(r"\s*\*\*(.+?)\*\*", line)
        if head:
            parts = head.group(1).split(",", 1)
            cur = {
                "employer": parts[0].strip(),
                "titles": [parts[1].strip()] if len(parts) == 2 else [],
                "bullets": [],
            }
            roles.append(cur)
        elif cur is not None and re.match(r"\s*-\s+\S", line):
            b = norm(line)
            if not PLACEHOLDER.search(b):
                cur["bullets"].append(b)
    return [r for r in roles if r["bullets"] and not PLACEHOLDER.search(r["employer"])]


def load_roles(dossier: Path | None = None, resume: Path = RESUME, kb: Path = KB07) -> tuple[list[dict], str]:
    """(roles, source). Dossier resume.html beats master resume.html, then legacy KB-07."""
    if dossier is not None:
        dr = Path(dossier) / "resume" / "resume.html"
        if dr.is_file():
            roles = roles_from_html(dr.read_text(encoding="utf-8", errors="replace"))
            if roles:
                return roles, str(dr)
    if resume.is_file():
        roles = roles_from_html(resume.read_text(encoding="utf-8", errors="replace"))
        if roles:
            return roles, str(resume)
    if kb.is_file():
        roles = roles_from_kb(kb.read_text(encoding="utf-8", errors="replace"))
        if roles:
            return roles, str(kb)
    return [], f"no real role in {resume.name} (still the blank template?)"


def bullets_for(dossier: Path | None = None) -> list[dict]:
    roles, _ = load_roles(dossier=dossier)
    return roles


def earlier_line(role: dict) -> str:
    latest = role["titles"][0] if role.get("titles") else "most recent"
    return f"Earlier title at {role['employer']}. The work is described in the {latest} entry."


def _strip_bullets(v: str, role: dict) -> tuple[str, int]:
    rest, found = v, 0
    for b in sorted(role["bullets"], key=len, reverse=True):
        x = b.rstrip(".")
        if x and x in rest:
            rest, found = rest.replace(x, "", 1), found + 1
    return rest, found


def judge(value: str, roles: list[dict], strong: bool = True) -> tuple[str, str]:
    """('ok'|'fail'|'unsure', message) for one work-history description box."""
    v = norm(value)
    if not v:
        return "ok", ""
    for r in roles:
        if len(r.get("titles", [])) > 1 and v == norm(earlier_line(r)):
            return "ok", ""
    best, best_found, best_rest = None, 0, v
    for r in roles:
        rest, found = _strip_bullets(v, r)
        if found > best_found:
            best, best_found, best_rest = r, found, rest
    if best is None:
        best = next(
            (r for r in roles if re.search(r"(?<!\w)" + re.escape(r["employer"]) + r"(?!\w)", v)),
            None,
        )
    if best is None:
        if strong:
            return "fail", (
                "this description matches no role's resume bullets. Type one role's bullets verbatim "
                "(knowledge-base/12-application-answers.md section 1b; `fill_ready.py bullets` shows them)."
            )
        return "unsure", "a bare Description box that matches no role: read it by eye."
    if best_found and not re.sub(r"[\s.'\"\u2022*-]", "", best_rest):
        if best_found >= len(best["bullets"]):
            return "ok", ""
        return "unsure", (f"{best['employer']}: {best_found} of {len(best['bullets'])} bullets typed. Right only when the box "
                          "has a length limit the next bullet would pass; otherwise type them all.")
    return "fail", (
        f"{best['employer']}: the description is not the resume's bullets for this role "
        f"({len(v)} chars typed; the bullets are {len(' '.join(best['bullets']))} chars). "
        "Type every bullet verbatim, or whole bullets when the box has a limit "
        "(knowledge-base/12-application-answers.md section 1b; `fill_ready.py bullets` shows them)."
    )


def is_desc_label(label: str, kind: str = "text") -> bool:
    """A box for one job's description: typed text, never a question of its own ("Can you perform the duties of this job?")."""
    if kind in PICKS or re.match(r"\W*(?:" + CLOSED_Q.pattern + r"|(?:how|why|which|who|when|where)\b)", label or "", re.I):
        return False
    strong = bool(STRONG_LABEL.search(label or ""))
    bare = bool(BARE_LABEL.search(label or ""))
    return (strong or bare) and not re.search(r"summary", label or "", re.I) and len(label or "") <= 120


# ============================ work authorization (visa_gate.py) ============================

YESNO = re.compile(r'^\s*["\u201c]?(yes|no)\b', re.I)


def answer_token(value: str) -> str | None:
    m = YESNO.match(value or "")
    return m.group(1).upper() if m else None


BARE_YESNO = re.compile(r"\s*[\"\u201c]?(yes|no)[\"\u201d]?\s*[.!]?\s*", re.I)


def visa_token(value: str, vg, cfg, label: str = "") -> str | None:
    """Yes or No for a work-authorization answer: the bare word, or an option whose exact words the user
    recorded in KB-12 section 3. "No, I require sponsorship" is neither, so a person reads it."""
    m = BARE_YESNO.fullmatch(value or "")
    if m:
        return m.group(1).upper()
    return vg._wording_value(vg._clean(value or ""), cfg, label) if cfg else None


def _wording_help(label: str, value: str | None, got: str | None, known: bool = False) -> str:
    """The exact KB-12 section 3 line that settles this question once the user has said the answer is true."""
    if got is None and re.fullmatch(r"\W*(?:on|off|true|false|checked|\d+)?\W*(?:;.*)?", value or "", re.I):
        return "The page gave no words for that answer: read it on the page, write it into this field's `value` in the saved read-back, and run handover again."
    plain = lambda s: re.sub(r"\s+", " ", re.sub(r"[;|\"]|=>|\*", " ", s or "")).strip(" ?.:")
    # In quotes, so the line answers this question (and this option of it) and no other.
    parts = [f'"{p}"' for p in [plain(label)] + ([plain(value)] if got is None else []) if p]
    says = "[YES or NO, what that option means]" if known else got or "YES"
    return (f"If it is, add this line to the KB-12 section 3 block and run handover again: "
            f"wording: {'; '.join(parts)} => {says} | [the user's reason]")


def _shown(label: str) -> str:
    """A long label with its end kept: the question comes after the lead-in."""
    return label if len(label) <= 160 else f"{label[:40]} ... {label[-110:]}"


def check_visa(fields: list[tuple[str, str, str]], cfg: dict | None = None, kb12_path: Path = KB12) -> tuple[list[str], list[str]]:
    """Checks work-authorization DOM values via visa_gate.py against the user's KB-12 section 3 block.

    Returns (blocking_findings, notes). Never passes silently when a work-auth question is present
    and KB-12 section 3 is unconfigured.
    """
    import visa_gate as vg
    if cfg is None:
        orig_kb = vg.KB_ANSWERS
        try:
            vg.KB_ANSWERS = kb12_path
            cfg = vg.load_expected()
        finally:
            vg.KB_ANSWERS = orig_kb

    free_text = None
    if kb12_path.is_file():
        free_text = vg._free_text_answer(kb12_path.read_text(encoding="utf-8", errors="replace"))

    out, notes = [], []
    for label, value, kind in fields:
        cls = vg.classify(label)
        picked = kind in ("select", "radio", "combo", "yesno", "checkbox")
        if cls is None and picked and (value or "").strip().lower() not in ("checked", "unchecked") and vg._on_topic(value or ""):
            cls = (vg.Q_UNSURE, False)  # "Which of these describes you?" answered with a sentence about the right to work
        if cls is None:
            continue
        if cfg is None:
            notes.append(
                f'NOT CHECKED work-authorization field "{label[:80]}": '
                "knowledge-base/12-application-answers.md section 3 work-authorization block is not filled in."
            )
            continue
        qkind, inverted = cls
        if kind == "checkbox" and (value or "").strip().lower() in ("checked", "unchecked"):
            value = "Yes" if value.strip().lower() == "checked" else "No"  # a box says yes or no to its own words
        got = visa_token(value, vg, cfg, label)
        override = vg.wording_override(label, cfg)

        if qkind == vg.Q_UNSURE:
            if override is not None:
                want = override[0]
                if got is None or got != want:
                    out.append(
                        f'"{_shown(label)}" matches a recorded wording: rule saying {want}, '
                        f'form holds "{(value or "")[:50]}". Reset it and re-read.'
                    )
            else:
                out.append(
                    f'"{_shown(label)}" is a work-authorization question that visa_gate classifies UNVERIFIED; '
                    f'form holds "{(value or "")[:50]}". STOP and ask the user whether that answer is true. {_wording_help(label, value, got)}'
                )
            continue

        if qkind == vg.Q_SETTLED:
            # Answered directly by wording override or exact free text.
            if override is not None and got is not None and got == override[0]:
                continue
            if free_text and vg._norm_free(value or "") == free_text:
                continue
            out.append(
                f'"{_shown(label)}" holds "{(value or "")[:50]}", which does not match KB-12 section 3. '
                "STOP and ask the user."
            )
            continue

        if override is not None:
            want = override[0]
        elif qkind == vg.Q_CITIZEN:
            want = vg.citizenship_answer(cfg)
            if want is None:
                out.append(
                    f'"{_shown(label)}" is a citizenship question that KB-12 section 3 cannot settle '
                    f'(form holds "{(value or "")[:50]}"). STOP and ask the user. {_wording_help(label, value, got)}'
                )
                continue
        else:
            want = vg.expected_answer(qkind, inverted, cfg)

        if got is None:
            if free_text and kind in ("text", "textarea", "contenteditable") and vg._norm_free(value or "") == free_text:
                continue
            out.append(
                f'"{_shown(label)}" ({qkind}) holds "{(value or "")[:50]}", with no readable Yes/No. '
                f"Expected {want} per KB-12 section 3; if the control is a picker, STOP and ask the user which option is true. "
                + _wording_help(label, value, got, known=True)
            )
            continue

        if got != want:
            inv_note = ", inverted" if inverted else ""
            out.append(
                f'WORK AUTH "{_shown(label)}" ({qkind}{inv_note}) is {got}; '
                f"KB-12 section 3 says {want}. Reset it and re-read."
            )
    return out, notes


# ============================ generic KB-12 values ============================

PROXIMITY = re.compile(
    r"within\s+\d+\s+miles|\blive\s+(in|near|within)\b|reside\s+(in|near|within)|"
    r"located\s+(in|near|within)|based\s+(in|near)|commut",
    re.I,
)


def _kb12_relocate(kb12_path: Path = KB12) -> str | None:
    if not kb12_path.is_file():
        return None
    text = re.sub(r"<!--.*?-->", "", kb12_path.read_text(encoding="utf-8", errors="replace"), flags=re.S)
    m = re.search(r"^\|\s*Willing to relocate\s*\|\s*(.*?)\s*\|\s*$", text, re.M | re.I)
    if not m:
        return None
    val = m.group(1).strip().strip("*` ")
    if not val or val.startswith("["):
        return None
    return answer_token(val)


def _kb12_section5c_rules(kb12_path: Path = KB12) -> list[tuple[str, str]]:
    """Reads user-filled Yes/No rows from KB-12 section 5c (returns [(question, 'YES'|'NO')])."""
    if not kb12_path.is_file():
        return []
    text = re.sub(r"<!--.*?-->", "", kb12_path.read_text(encoding="utf-8", errors="replace"), flags=re.S)
    m = re.search(r"(?ms)^#{2,3}\s+5c\b.*?(?=^#{2,3}\s|\Z)", text)
    if not m:
        return []
    out = []
    for line in m.group(0).splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 2 or set(cells[0]) <= {"-", ":", " "}:
            continue
        q = _bare(cells[0].strip("*` "))
        ans = answer_token(cells[1].strip("*` "))
        if q and ans and not q.startswith("[") and not cells[1].strip().startswith("["):
            out.append((q, ans))
    return out


# Three standing answers forms word in many ways: the label and the KB-12 row are compared by what they ask.
_ADULT = re.compile(r"\b(?:at least|over|older than|minimum(?: age)?(?: of)?)\b\D{0,20}\b(18|21)\b|\b(18|21)\b\D{0,20}\b(?:or|and) (?:older|over|above)\b", re.I)
_WILLING = re.compile(r"\b(?:willing|able|open|prepared)\b.{0,25}?\b(relocat|travel)", re.I)


def _asks_about(text: str) -> str | None:
    m = _ADULT.search(text) or _WILLING.search(text)
    return next(g for g in m.groups() if g).lower() if m else None


def check_values(fields: list[tuple[str, str, str]], kb12_path: Path = KB12) -> list[str]:
    """Generic relocation check and user-filled KB-12 section 5c Yes/No checks."""
    out = []
    reloc_pref = _kb12_relocate(kb12_path)
    sec5c = _kb12_section5c_rules(kb12_path)
    known = {}  # what a row asks about -> (its answer, where it is)
    for q, want in sec5c:
        if _asks_about(q):
            known.setdefault(_asks_about(q), (want, "section 5c"))
    for _w, name, answer in kb12_rows(kb12_path):
        if _asks_about(name) and answer_token(answer):
            known.setdefault(_asks_about(name), (answer_token(answer), f'row "{name}"'))
    texts = " ".join(v for _, v, _ in fields if isinstance(v, str))
    reloc_on_form = any(re.search(r"relocat", l, re.I) and answer_token(v) == "YES" for l, v, _ in fields)
    if reloc_on_form:
        texts += " relocate"

    for label, value, _ in fields:
        got = answer_token(value)
        if got is None:
            continue
        if reloc_pref == "YES" and PROXIMITY.search(label) and got == "NO" and not re.search(r"relocat", texts, re.I):
            out.append(
                f'"{label[:70]}" is No and no answer on the form says you are willing to relocate. '
                "Add the relocation line in the nearest free-text field (KB-12 section 1)."
            )
        l_norm = re.sub(r"[^a-z0-9]+", " ", _bare(label).lower()).strip()
        for q, want in sec5c:
            q_norm = re.sub(r"[^a-z0-9]+", " ", q.lower()).strip()
            if len(q_norm) >= 12 and q_norm in l_norm and got != want:
                out.append(f'"{label[:70]}" is {got}; KB-12 section 5c says {want}.')
                break
        else:
            want, where = known.get(_asks_about(label) or "", (got, ""))
            # "Willing to travel 75% of the time?" or "relocate to Alaska?" can honestly be No beside a general Yes.
            narrower = got == "NO" and _WILLING.search(label) and re.search(r"\d|\brelocate to (?!this|the|our)", label)
            if got != want and not narrower:
                out.append(f'"{label[:70]}" is {got}; KB-12 {where} says {want}.')
    return out


# ============================ blanks ============================

ALLOWED_BLANK = re.compile(
    r"salary|compensation|pay expectation|base pay|desired pay|\bpay\b.*expect|"
    r"captcha|"
    r"legal (name of|employer name)|employer'?s legal name|"
    r"\b(twitter|x\.com|instagram)\b|\bx handle\b|"
    r"referr(ed|al) (by|name|contact)|who referred|"
    r"^\W*middle name|address line 3|tax district",
    re.I,
)
ALT_PHONE = re.compile(r"alternate phone|secondary phone|second phone|other phone", re.I)
USER_BLANK = re.compile(r"e-?signature", re.I)
COND_BLANK = re.compile(
    r"^\W*if\s+(?:yes|so|applicable|other|referr\w*|you\s+(?:selected|chose|picked|answered)\b|"
    r"you\s+have\s+(?:a\s+|any\s+)?(?:connection|referr\w*|relative|friend|family))\b",
    re.I,
)
HONEYPOT = re.compile(r"\bleave\s+this\s+(?:field|box|input)\s+(?:blank|empty)\b", re.I)


def _blank_parts(b) -> tuple:
    if isinstance(b, (list, tuple)):
        return tuple((list(b) + [None, "", False])[:3])
    return (b.get("kind"), b.get("label", ""), b.get("required", False))


def user_blanks(blanks) -> list[str]:
    return [label for _, label, _ in map(_blank_parts, blanks or []) if USER_BLANK.search(label or "")]


PAY_BLANK = re.compile(r"salary|compensation|pay expectation|base pay|desired pay|\bpay\b.*expect", re.I)


def pay_blanks(blanks) -> list[str]:
    """Required pay fields left blank: the number is the user's to give, so each is named at handover."""
    return [label for _, label, required in map(_blank_parts, blanks or []) if required and PAY_BLANK.search(label or "")]


NO_ANSWER = re.compile(r"(?:none|n/?a|blank|-+)(?:[ .,;(].*)?", re.I)
CLOSED_Q = re.compile(r"(?!.*\b(?:anything else|additional|about you|message)\b)(?:do|does|did|are|is|have|has|will|would|can|could|were|was)\b", re.I)
PROSE_BLANK = re.compile(r"\?|\b(?:why|describe|tell us|explain|cover letter|additional|anything else|about you|message)\b", re.I)
# Words forms use for a row that KB-12 names differently.
ROW_WORDS = {
    "current company, if you are between jobs": ("current company", "current employer"),
    "portfolio": ("website", "personal url"), "current address": ("street address", "home address", "address line 1"),
    "veteran status": ("veteran",), "disability status": ("disability",), "race": ("racial", "ethnic"),
    "willing to relocate": ("relocate", "relocation"), "earliest start date": ("start date", "available start"),
    "how did you hear about us": ("how did you hear",), "location": ("city",), "languages and fluency": ("languages",),
    "willing to travel": ("travel",),
}


def _words(s: str) -> frozenset:
    return frozenset(re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).split())


def kb12_rows(kb12_path: Path | None = None) -> list[tuple[frozenset, str, str]]:
    """[(words of the row's name, the row's name, its answer or "")] from every two-column table in KB-12."""
    path = kb12_path or KB12
    if not path.is_file():
        return []
    text = re.sub(r"<!--.*?-->", "", path.read_text(encoding="utf-8", errors="replace"), flags=re.S)
    out = []
    for name, value in re.findall(r"(?m)^\|\s*([^|\n]+?)\s*\|\s*([^|\n]*?)\s*\|\s*$", text):
        if set(name) <= set("-: ") or name.startswith("[") or name.lower() in ("field", "question", "consent", "other"):
            continue
        value = value.strip("*` ")
        empty = value.lower() in ("none", "n/a", "blank") if "name" in name.lower() else NO_ANSWER.fullmatch(value)
        answer = "" if not value or value.startswith("[") or empty else value  # "Na" is a real name
        for alt in re.split(r"\s*/\s*", re.sub(r"\([^)]*\)", "", name)):
            for words in (alt, *ROW_WORDS.get(alt.strip(" ?").lower(), ())):
                if _words(words):
                    out.append((_words(words), name, answer))
    return out


def _is_required(label: str, required) -> bool:
    return bool(required) or bool(re.search(r"\*\s*$|\(required\)", label or "", re.I))


def recorded_row(label: str, rows) -> tuple[str, str] | None:
    """The KB-12 row a form label asks for, by its most specific match: (row name, answer or "")."""
    have = _words(label)
    hits = [r for r in rows if r[0] <= have]
    if not hits:
        return None
    best = max(len(r[0]) for r in hits)
    return max(((n, a) for w, n, a in hits if len(w) == best), key=lambda x: bool(x[1]))


def left_blank(blanks, kb12_path: Path | None = None) -> list[str]:
    """Optional questions left empty on purpose: KB-12 holds no answer, so none may be typed."""
    import visa_gate as vg
    rows = kb12_rows(kb12_path)
    out = []
    for _, label, required in map(_blank_parts, blanks or []):
        if _is_required(label, required) or vg.classify(label or "") is not None:
            continue
        row = recorded_row(label, rows)
        if (row is not None and not row[1]) or (row is None and not PROSE_BLANK.search(label or "")):
            out.append(label or "?")
    return out


def check_blanks(blanks, kb12_path: Path | None = None) -> list[str]:
    out = []
    import visa_gate as vg
    rows = kb12_rows(kb12_path)
    open_ok = set(left_blank(blanks, kb12_path))
    for b in blanks or []:
        kind, label, required = _blank_parts(b)
        lab = label or ""
        required = _is_required(lab, required)
        if not required and (label or "?") in open_ok:
            continue
        if (
            (ALLOWED_BLANK.search(lab) and (not required or PAY_BLANK.search(lab) or re.search("captcha", lab, re.I)))
            or USER_BLANK.search(lab)
            or (COND_BLANK.search(lab) and not required)
            or HONEYPOT.search(lab)
        ):
            continue
        if ALT_PHONE.search(lab) and not required:
            continue
        if COND_BLANK.search(lab):
            out.append(f'blank follow-up "{lab[:90]}" (required): answer it, or if the question above it rules '
                       'it out and the form still asks, type "N/A".')
            continue
        prose = (PROSE_BLANK.search(lab) and not CLOSED_Q.match(lab.strip())
                 and kind not in ("radio", "yesno", "select", "combo", "checkbox")) or kind == "editor"
        out.append(
            f'blank {kind} "{(lab or "?")[:90]}"{" (required)" if required else ""}: '
            + ("answer it from KB-12 section 3, or ask the user where that has no answer." if vg.classify(lab) is not None else
               "agent work; fill it from the writer's draft before handover." if prose else
               "agent work; KB-12 has the answer, fill it before handover." if (recorded_row(lab, rows) or ("", ""))[1] else
               "read the question on the page. If KB-12 has no answer for it, ask the user once, record it in "
               "KB-12 section 5d, then fill it.")
            + (" If the page already shows an answer there, move it into `fields` with that answer in the saved read-back."
               if kind in ("yesno", "combo", "select", "checkbox") else "")
        )
    return out


_WHOSE = r"\W*(?:(?:your|contact|primary|preferred|personal|best|confirm|verify|re-?enter|candidate|applicant)(?:'s)? )*"
IDENTITY = (
    ("First name", re.compile(r"\W*(?:legal |given )?first name\W*", re.I)),
    ("Last name", re.compile(r"\W*(?:legal )?(?:last|family) name\W*|\W*surname\W*", re.I)),
    ("Email", re.compile(_WHOSE + r"e-?mail(?: address)?\W*", re.I)),
    ("Phone", re.compile(_WHOSE + r"(?:(?:mobile|cell|home) )?(?:(?:tele)?phone|mobile|cell)(?: (?:number|no\.?))?\W*", re.I)),
)
_THEIRS = ("If this field asks about someone else (a reference, an employer, an emergency contact), leave the page alone and write "
           'whose it is into its `label` in the saved read-back ("Reference phone").')
FULL_NAME = re.compile(_WHOSE + r"(?:full |complete )?(?:legal )?name\W*", re.I)


def identity_findings(fields, kb12_path: Path | None = None) -> list[str]:
    """Name, email and phone on the form against KB-12 section 1."""
    answers = {n: a for _, n, a in kb12_rows(kb12_path)}
    out = []
    for name, rx in IDENTITY:
        want = answers.get(name, "")
        typed = collections.defaultdict(list)
        for l, v, _ in fields:
            if rx.fullmatch(_bare(l)) and (v or "").strip():
                typed[l].append(v)
        if not want or not typed:
            continue
        key = (lambda s: re.sub(r"\D", "", s)[-10:]) if name == "Phone" else (lambda s: " ".join(s.split()).casefold())
        for label, values in typed.items():  # a repeated label (a reference's own "Email") needs one right value
            if not any(key(v) == key(want) for v in values):
                out.append(f'"{label[:60]}" holds "{values[0][:60]}"; KB-12 section 1 says "{want[:60]}". Retype it. ' + _THEIRS)
    first, last = answers.get("First name", ""), answers.get("Last name", "")
    split = any(rx.fullmatch(_bare(l)) for l, _, _ in fields for _, rx in IDENTITY[:2])
    whole = [(l, v) for l, v, _ in fields if FULL_NAME.fullmatch(_bare(l)) and (v or "").strip()]
    if first and last and whole and not split:  # beside First and Last, a lone "Name" is someone else's
        have = lambda v: all(f" {_name_key(p)} " in f" {_name_key(v)} " for p in (first, last))
        if not any(have(v) for _, v in whole):
            out.append(f'"{whole[0][0][:60]}" holds "{whole[0][1][:60]}"; KB-12 section 1 says "{first} {last}". Retype it. ' + _THEIRS)
    return out


def _bare(label: str | None) -> str:
    """A label without its bracketed help: "Phone (mobile)" and "Email (required)" name one thing each."""
    return re.sub(r"\([^)]*\)", "", label or "").strip()


def _name_key(s: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", s.casefold()))


# ============================ uploads ============================

def norm_files(dom: dict) -> list[dict]:
    out = []
    for f in dom.get("files") or []:
        if isinstance(f, str):
            out.append({"label": "", "name": None if f == "EMPTY" else f, "size": None, "picked": False, "shown": ""})
        elif isinstance(f, dict):
            name = re.sub(r"\s+Uploaded on\b.*$", "", f.get("name") or "", flags=re.I) or None
            out.append({
                "label": f.get("label") or "",
                "name": name,
                "size": f.get("size"),
                "picked": bool(f.get("picked")),
                "required": _is_required(f.get("label") or "", f.get("required")),
                "shown": f.get("shown") or "",  # a file name the page prints beside this very upload
            })
    return out


def cover_inputs(files: list[dict], dossier: Path, pdf: Path | None) -> list[dict]:
    app = dossier / "application.md"
    text = app.read_text(encoding="utf-8", errors="replace") if app.is_file() else ""
    m = COVER_SLOT_RX.search(text)
    slot = m.group(1).lower() if m else ""
    if slot in ("upload", "attachment") and m.group(2):
        k = field_key(captured_label(text, m.group(2)))
        hit = [
            f for f in files
            if len(k) >= 4 and (fk := field_key(f["label"])) and (k in fk or (len(fk) >= 4 and fk in k))
        ]
        if hit:
            return hit
    hit = [f for f in files if re.search(r"cover", f["label"], re.I)]
    if hit or slot not in ("", "unknown", "attachment") or pdf is None:
        return hit
    return [
        f for f in files
        if f["name"] and f["name"].lower() == pdf.name.lower()
        and not re.search(r"resume|r[eé]sum[eé]|\bcv\b", f["label"], re.I)
        and file_field_kind(f["label"]) == "attachment"
    ]


def check_uploads(dom: dict, dossier: Path, notes: list[str] | None = None) -> list[str]:
    out = []
    files = norm_files(dom)
    on_page = [
        re.sub(r"^\s*File\s+(.+?\.\w{2,4})(?:\s+uploaded\s+successfully\.?)?\s*$", r"\1", n, flags=re.I)
        for n in dom.get("fileNamesOnPage") or [] if isinstance(n, str)
    ]
    want = {"resume": dossier_pdf(dossier, "resume"), "cover letter": dossier_pdf(dossier, "cover-letter")}
    label_rx = {
        "resume": re.compile(r"resume|r[eé]sum[eé]|\bcv\b", re.I),
        "cover letter": re.compile(r"cover", re.I),
    }
    name_rx = {}
    for what, pdf in want.items():
        base = r"resume|r[eé]sum[eé]|\bcv\b" if what == "resume" else r"cover"
        if pdf is not None:
            base = base + "|" + re.escape(pdf.name)
        name_rx[what] = re.compile(base, re.I)

    cover_fields = cover_inputs(files, dossier, want["cover letter"])
    for what, pdf in want.items():
        inputs = [f for f in files if label_rx[what].search(f["label"])]
        attached = [
            f for f in files
            if f["name"] and (
                name_rx[what].search(f["name"])
                or (f.get("picked") and label_rx[what].search(f["label"]))
            )
        ]
        page = on_page
        if what == "cover letter":
            inputs = cover_fields
            attached = [f for f in cover_fields if f["name"]]
            elsewhere = {f["name"].lower() for f in files if f["name"] and f not in cover_fields}
            page = [n for n in on_page if n.lower() not in elsewhere]

        if what == "resume" and not inputs and not attached and (ats_of(dom.get("url", ""))[1] or {}).get("no_resume_field"):
            continue

        real = {(f["name"] or "").lower() for f in attached}
        attached += [{"name": n, "size": None} for n in page if name_rx[what].search(n) and n.lower() not in real]

        if what == "cover letter" and not inputs and not attached:
            boxes = [l for l, _v, _k in dom_fields(dom)] + [_blank_parts(b)[1] or "" for b in dom.get("blanks") or []]
            if notes is not None and pdf is not None and cover_slot(dossier) in ("upload", "attachment") and not any("cover" in b.lower() for b in boxes):
                notes.append("application.md records a cover-letter upload on this form and the read-back shows none. Look at the page "
                             "once: if there is no slot, correct `Cover slot:` in application.md.")
            continue
        if what == "cover letter" and pdf is None:
            out.append(
                "the live form has a cover-letter field but the dossier has no cover PDF. "
                "Draft and render the cover, upload it, and read input.files back."
            )
            continue
        if not attached:
            out.append(
                f"no {what} attached on the form. Upload "
                f"{pdf if pdf else 'the dossier PDF'} and read input.files back."
            )
            continue
        if pdf is None:
            out.append(f"the dossier has no {what} PDF to compare the upload with.")
            continue
        for f in attached:
            if f.get("picked") and not re.search(r"\.\w{2,4}$", f["name"] or ""):
                continue
            if (f["name"] or "").lower() != pdf.name.lower():
                out.append(f'{what} attached as "{f["name"]}", the dossier\'s is "{pdf.name}".')
            elif f.get("size") not in (None, pdf.stat().st_size):
                out.append(
                    f"{what} on the form is {f['size']} bytes, the dossier's current file is "
                    f"{pdf.stat().st_size}: a stale upload. Re-upload it."
                )
    for f in files:
        if f.get("required") and not f["name"] and f not in cover_fields and not label_rx["resume"].search(f["label"]) \
                and not f["shown"]:
            out.append(f'required upload "{(f["label"] or "?")[:90]}" is empty: attach the file it asks for.')
    return out


# ============================ cover-equivalent and additional-notes boxes ============================

COVER_EQUIVALENT = re.compile(
    r"cover\s*letter|additional\s+info(?:rmation)?|anything\s+else|about\s+(?:you\b|yourself)|"
    r"message\s+to\s+(?:the\s+)?hiring",
    re.I,
)
NOTES_LABEL = re.compile(
    r"additional\s+(?:notes?|info(?:rmation)?|context|comments?)|anything\s+else|^\s*(?:\d+\.\s*)?comments?\b|"
    r"message\s+to\s+(?:the\s+)?(?:team|hiring)",
    re.I,
)
NOTES_MAX_WORDS = 60
NOT_WORK = (
    r"(?!ran (?:into|across)\b|grew up\b|treated myself\b"
    r"|\w+ my (?:daughter|son|kids?|children|child|mother|mom|father|dad|parents?|husband|wife|grand\w+)\b"
    r"(?!(?:['\u2019]s?)? (?:store|shop|business|firm|practice|restaurant|farm|company|clinic|office|garage|bakery|salon)\b))"
)
NOTES_CLAIM = re.compile(
    r"\bI\s+" + NOT_WORK
    + r"(designed|built|shipped|led|launched|redesigned|created|owned|managed|ran|taught|treated|"
    r"installed|repaired|sold|audited|supervised|trained|implemented|delivered|reduced|increased|"
    r"grew|saved|coordinated|negotiated|cut|closed|worked\s+on)\b(?!\s+to\b)"
    r"|\bI\s+was\s+the\s+(?:only|sole|first|lead)\b"
    r"|\bcase\s+stud(?:y|ies)\b",
    re.I,
)
_SUFFIX = re.compile(r"[,\s]+(inc\.?|llc\.?|ltd\.?|corp\.?|corporation|co\.|plc|llp|lp)\s*$", re.I)


def _core_name(name: str) -> str:
    name = re.sub(r"\s*\(.*?\)", "", name or "").strip()
    while _SUFFIX.search(name):
        name = _SUFFIX.sub("", name).strip()
    return name


def _projects_from_html(s: str) -> list[str]:
    clean = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    return [
        re.sub(r"<[^>]+>", "", m).split(",")[0].strip()
        for m in re.findall(r'<li class="proj"[^>]*>\s*<b>(.*?)</b>', clean, re.S)
    ]


def _projects_from_kb07(s: str) -> list[str]:
    clean = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    m = re.search(r"^### KEY PROJECTS\s*$(.*?)(?=^#{2,3} |\Z)", clean, re.S | re.M)
    return [p.strip() for p in re.findall(r"^\s*-\s+(.+?):", m.group(1), re.M)] if m else []


def _names_from_facts(s: str) -> list[str]:
    """Reads employer and project names from 00-facts.md (`resume-employment`, F-EMP-*, F-PROJ-*)."""
    clean = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    names = []
    m = re.search(r"(?m)^[ \t]*```resume-employment[ \t]*\n(.*?)^[ \t]*```", clean, re.S)
    if m:
        for line in m.group(1).splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            emp = line.split("|", 1)[0].strip()
            if emp and not PLACEHOLDER.search(emp):
                names.append(emp)
    for line in re.findall(r"^-\s+\*\*F-(?:EMP|PROJ)-\d+\*\*\s*(.+)$", clean, re.M):
        head = re.split(r"[|,;:\u2014\u2013]|(?:\s+\()", line, maxsplit=1)[0].strip().strip("*` ")
        if head and not PLACEHOLDER.search(head):
            names.append(head)
    return names


def own_names(
    dossier: Path | None = None,
    resume: Path = RESUME,
    kb07: Path = KB07,
    facts: Path = FACTS,
) -> list[str]:
    """Your employers and projects from resume.html, 00-facts.md, and legacy KB-07."""
    roles, _ = load_roles(dossier=dossier, resume=resume, kb=kb07)
    names = [r["employer"] for r in roles]
    if resume.is_file():
        names += _projects_from_html(resume.read_text(encoding="utf-8", errors="replace"))
    if dossier is not None and (Path(dossier) / "resume" / "resume.html").is_file():
        names += _projects_from_html((Path(dossier) / "resume" / "resume.html").read_text(encoding="utf-8", errors="replace"))
    if facts.is_file():
        names += _names_from_facts(facts.read_text(encoding="utf-8", errors="replace"))
    if kb07.is_file():
        names += _projects_from_kb07(kb07.read_text(encoding="utf-8", errors="replace"))
    return sorted({_core_name(n) for n in names if not PLACEHOLDER.search(n) and len(_core_name(n)) >= 3})


def _squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def without_own(names: list[str], *contexts: str) -> list[str]:
    ctx = _squash(" ".join(contexts))
    return [n for n in names if _squash(n) not in ctx]


def has_cover_file_field(dom: dict) -> bool:
    files = norm_files(dom)
    return (
        any(re.search(r"cover", f["label"], re.I) for f in files)
        or any(f["name"] and re.search(r"cover", f["name"], re.I) for f in files)
        or any(re.search(r"cover", n, re.I) for n in dom.get("fileNamesOnPage") or [])
    )


def check_cover_equivalent(dom: dict) -> list[str]:
    """An empty cover-equivalent or additional-notes box blocks handover; a cover file never excuses a notes box."""
    is_box = lambda l: bool(COVER_EQUIVALENT.search(l or "") or NOTES_LABEL.search(l or ""))
    empty = [
        l for l, v, k in dom_fields(dom)
        if is_box(l) and not (v or "").strip() and k in ("textarea", "text", "contenteditable")
    ]
    for b in dom.get("blanks") or []:
        _, label, _ = _blank_parts(b)
        if is_box(label) and label not in empty:
            empty.append(label)
    if has_cover_file_field(dom):
        empty = [l for l in empty if NOTES_LABEL.search(l or "")]
    return [
        f'"{l[:80]}" is empty: fill it from the dossier draft (a cover-letter box takes the cover note; '
        "an additional-notes / anything-else / message box takes KB-12 section 5.6's short casual note)."
        for l in empty
    ]


def check_additional_notes(
    fields: list[tuple[str, str, str]],
    names: list[str] = (),
    url: str = "",
    dossier_name: str = "",
) -> list[str]:
    out = []
    for label, value, kind in fields:
        if not (isinstance(value, str) and value.strip() and NOTES_LABEL.search(label or "")):
            continue
        if kind not in ("text", "textarea", "contenteditable"):
            continue
        if re.search(r"cover\s*letter", label, re.I) and not re.search(r"additional|anything\s+else", label, re.I):
            continue
        why = []
        active_names = without_own(list(names), url, dossier_name, label)
        for n in active_names:
            if re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", value):
                why.append(f'names an employer or project ("{n}")')
                break
        m = NOTES_CLAIM.search(value)
        if m:
            why.append(f'claims work ("{m.group(0)}")')
        if re.search(r"\d", value):
            why.append("carries a number")
        wc = len(value.split())
        if wc > NOTES_MAX_WORDS:
            why.append(f"runs {wc} words (at most {NOTES_MAX_WORDS})")
        if why:
            out.append(
                f'"{label[:60]}" {", ".join(why)}. Additional-notes boxes take a short casual note '
                f"(at most {NOTES_MAX_WORDS} words, no employer/project name, work claim, or digit; KB-12 section 5.6)."
            )
    return out


# ============================ typed text on record and misplaced fields ============================

ANSWER_SECTION = re.compile(
    r"\b(?:draft\s+answers?|form\s+answers?|prepared\s+answers?|live\s+answers?|answers?)\b",
    re.I,
)
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def _flat(s: str) -> str:
    s = (s or "").replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')
    s = re.sub(r"[*_`~]", "", s)
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s


def _typed_key(text: str) -> str:
    """Normalizes month/year dates (11/2017, 2017-11, Nov 2017) to 'date:2017-11', else lowercased text."""
    t = re.sub(r"\s+", " ", (text or "").replace("\u2019", "'")).strip().lower()
    m = re.fullmatch(r"(\d{1,2})\s*[/.-]\s*(\d{4})", t) or re.fullmatch(r"(\d{4})\s*[/.-]\s*(\d{1,2})", t)
    if m:
        mm, yy = (m.group(1), m.group(2)) if len(m.group(2)) == 4 else (m.group(2), m.group(1))
        if 1 <= int(mm) <= 12:
            return f"date:{yy}-{int(mm):02d}"
    m = re.fullmatch(r"([a-z]{3})[a-z]*\.? (\d{4})", t)
    if m and m.group(1) in MONTHS:
        return f"date:{m.group(2)}-{MONTHS.index(m.group(1)) + 1:02d}"
    return t


def field_key(label: str) -> str:
    s = re.sub(r"\[optional\]|\s\[help:.*", "", label or "", flags=re.I | re.S)
    s = re.sub(r"^\s*\d+[.)]\s*", "", s)
    s = re.split(r"[(:,\u2014\u2013\u00b7\u2192]", s, 1)[0]
    s = _flat(s).replace("\u2731", "")
    return re.sub(r"\s+", " ", s).strip(" \"'?").lower()


def keys_match(a: str, b: str) -> bool:
    short, long_ = sorted((a, b), key=len)
    return len(short) >= 4 and long_.startswith(short) and (len(long_) == len(short) or not long_[len(short)].isalnum())


def answer_blocks(md: str) -> list[tuple[str, str]]:
    """[(field_key, flat text)] for each numbered draft answer in application.md."""
    md = re.sub(r"<!--.*?-->", "", md or "", flags=re.S)
    secs = re.split(r"(?m)^##[ \t]+([^\n]+)\n", md)
    out = []
    for head, content in zip(secs[1::2], secs[2::2]):
        if re.search(r"\b(?:superseded|rejected|removed|outdated)\b", head, re.I) or not ANSWER_SECTION.search(head):
            continue
        content = re.split(r"(?m)^#{3,6} ", content)[0]
        for part in re.split(r"(?m)^[ \t]*(?=\d+\.[ \t])", content)[1:]:
            part = re.sub(r"\s*\([^()\n]*\b(?:chars?|characters|words?)\b[^()\n]*\)\s*$", "", part)  # a length note
            out.append((field_key(part.split("\n", 1)[0]), _flat(part)))
    return out


def _is_submitted_dossier(dossier: Path | None) -> bool:
    if dossier is None:
        return False
    app = dossier / "application.md"
    if not app.is_file():
        return False
    text = re.sub(r"<!--.*?-->", "", app.read_text(encoding="utf-8", errors="replace"), flags=re.S)
    return bool(re.search(r"(?m)^##\s+SUBMITTED\b", text))


def _writer_text(dossier: Path) -> str:
    parts = []
    app = dossier / "application.md"
    if app.is_file():
        parts.append(app.read_text(encoding="utf-8", errors="replace"))
    cover = dossier / "cover-letter"
    if cover.is_dir():
        for name in NOTE_NAMES:
            p = cover / name
            if p.is_file():
                parts.append(sendable_body(p.read_text(encoding="utf-8", errors="replace")))
        hf = cover / "cover-letter.html"
        if hf.is_file():
            raw = re.sub(r"(?i)<br\s*/?>", " ", hf.read_text(encoding="utf-8", errors="replace"))
            parts.append(_letter_text(raw))
    rf = dossier / "resume" / "resume.html"
    if rf.is_file():
        raw = re.sub(r"<style.*?</style>|<!--.*?-->", "", rf.read_text(encoding="utf-8", errors="replace"), flags=re.S)
        parts.append(html.unescape(re.sub(r"<[^>]+>", " ", raw)))
    return _flat("\n".join(parts))


def standing_typed(kb12_path: Path = KB12, facts_path: Path = FACTS) -> set[str]:
    """Standing typed values owned by KB-12 and 00-facts.md (no writer file required)."""
    out: set[str] = set()
    if kb12_path.is_file():
        text = re.sub(r"<!--.*?-->", "", kb12_path.read_text(encoding="utf-8", errors="replace"), flags=re.S)
        # KB-12 section 1 table values
        sec1 = text.split("## 1.", 1)[-1].split("\n## 2.", 1)[0] if "## 1." in text else ""
        for line in sec1.splitlines():
            if not line.strip().startswith("|"):
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) >= 2:
                v = cells[1].strip("*` ")
                if v and not v.startswith("["):
                    out.add(_typed_key(v))
        # KB-12 section 1b dates
        if "## 1b." in text:
            sec1b = text.split("## 1b.", 1)[-1].split("\n## 2.", 1)[0]
            for mon, yr in re.findall(r"\b([A-Z][a-z]{2})[a-z]* (\d{4})\b", sec1b):
                if mon.lower() in MONTHS:
                    out.add(_typed_key(f"{mon} {yr}"))
        # KB-12 section 3 free-text answer
        if "## 3." in text:
            sec3 = text.split("## 3.", 1)[-1].split("\n## 4.", 1)[0]
            m = re.search(r"(?is)free text instead of yes/no.*?\n(.*?)(?=\n#|\Z)", sec3)
            if m:
                body = re.sub(r"\s+", " ", m.group(1)).strip().strip('"\u201c\u201d ')
                if body and not body.startswith("["):
                    out.add(_typed_key(body))
    if facts_path.is_file():
        ft = re.sub(r"<!--.*?-->", "", facts_path.read_text(encoding="utf-8", errors="replace"), flags=re.S)
        m = re.search(r"(?m)^[ \t]*```resume-employment[ \t]*\n(.*?)^[ \t]*```", ft, re.S)
        if m:
            for mon, yr in re.findall(r"\b([A-Z][a-z]{2})[a-z]* (\d{4})\b", m.group(1)):
                if mon.lower() in MONTHS:
                    out.add(_typed_key(f"{mon} {yr}"))
    return out


def _is_prose_unit(label: str, value: str, kind: str) -> bool:
    if kind not in ("text", "textarea", "contenteditable"):
        return False
    v = (value or "").strip()
    if not v or re.fullmatch(r"https?://\S+", v) or re.fullmatch(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", v):
        return False
    if re.fullmatch(r"[+\d() .-]{7,25}", v) or _typed_key(v).startswith("date:"):
        return False
    if kind == "textarea" or kind == "contenteditable":
        return len(v.split()) >= 5 or len(v) >= 35
    return len(v.split()) >= 8 or len(v) >= 50


def typed_on_record_findings(
    dom: dict,
    dossier: Path | None,
    kb12_path: Path = KB12,
    facts_path: Path = FACTS,
) -> list[str]:
    """Verifies typed free text matches the dossier's writer files word-for-word and the right field."""
    if dossier is None or _is_submitted_dossier(dossier) or _forward_exempt(dossier):
        return []
    writer = _writer_text(dossier)
    standing = standing_typed(kb12_path=kb12_path, facts_path=facts_path)
    kb12_flat = _flat(kb12_path.read_text(encoding="utf-8", errors="replace")) if kb12_path.is_file() else ""
    app = dossier / "application.md"
    blocks = answer_blocks(app.read_text(encoding="utf-8", errors="replace")) if app.is_file() else []
    note = find_cover_note(dossier / "cover-letter") if (dossier / "cover-letter").is_dir() else None
    cover = _flat(sendable_body(note.read_text(encoding="utf-8", errors="replace"))) if note else ""

    out = []
    for label, value, kind in dom_fields(dom):
        clean_label = label.split(" [help: ")[0]
        k0 = field_key(clean_label)
        drafted = kind in ("text", "textarea", "contenteditable") and (value or "").strip() \
            and not re.match(r"https?://|\S+@\S+$", value.strip()) and any(keys_match(bk, k0) for bk, _ in blocks)
        if not drafted and not _is_prose_unit(label, value, kind):  # a drafted answer is compared however short it is
            continue
        # Skip work-history description boxes (checked separately by judge()).
        if is_desc_label(clean_label, kind):
            continue
        if re.search(r"cover\s*letter", clean_label, re.I) and not NOTES_LABEL.search(clean_label) and cover:
            want, where = [cover], "the cover body (cover-note.md)"
        else:
            k = field_key(clean_label)
            want = [t for bk, t in blocks if keys_match(bk, k)]
            where = f'application.md\'s draft answer for "{clean_label[:60]}"'
        before = len(out)
        matched = False
        for para in re.split(r"\n[ \t]*\n", value):
            para = para.strip()
            if not para:
                continue
            f = _flat(para)
            on_file = _typed_key(para) in standing or bool(kb12_flat and f in kb12_flat)
            if not f or (on_file and not want):
                continue
            if f not in writer and not on_file:
                out.append(
                    f'typed text not in any writer file for "{clean_label[:60]}": '
                    f'"{para[:70]}"; type only text on record in the dossier.'
                )
            elif want and not any(f in w for w in want):
                out.append(
                    f'"{clean_label[:60]}" holds writer text from another field ("{para[:60]}"), '
                    f"not {where}: type that field's own answer."
                )
            else:
                matched = matched or bool(want)
        if matched and len(out) == before:
            whole = _flat(value)
            if not any(whole in w for w in want):
                out.append(f'"{clean_label[:60]}" has its paragraphs in another order, or one is missing, against {where}.')
            elif not any(_whole_answer(whole, w, is_cover=want == [cover]) for w in want):
                out.append(f'"{clean_label[:60]}" stops before the end of {where}: the text was cut short.')
    return out


def _whole_answer(typed: str, drafted: str, is_cover: bool) -> bool:
    """True when the typed text runs to the end of its draft. A cover typed into a box may drop the greeting
    and the sign-off; a numbered answer is typed whole."""
    if is_cover:
        at = drafted.find(typed)
        return at >= 0 and len(drafted[at + len(typed):].split()) <= 6 and len(typed.split()) >= 0.9 * len(drafted.split())
    if re.search(r"\u2192|->", drafted):
        return typed.split() == _drafted_words(drafted)
    return drafted.endswith(typed)


def _drafted_words(flat: str) -> list[str]:
    """The words of the drafted answer itself: what follows the arrow on a numbered item, else all of it."""
    return re.split(r"\u2192|->", flat, maxsplit=1)[-1].split()


# ============================ DOM loading & handover ============================

def load_form_json(text: str) -> dict:
    """Parses raw JSON or a tool reply carrying JSON inside a fenced block."""
    m = re.search(r"```json\s*(.*?)```", text, re.S)
    raw = m.group(1) if m else text[text.index("{"):]
    return json.loads(raw)


def load_doms(paths) -> list[dict]:
    files = []
    for p in map(Path, paths):
        files += sorted(p.glob("*.json")) if p.is_dir() else [p]
    out = []
    for f in files:
        try:
            d = load_form_json(f.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError) as e:
            out.append({"_file": str(f), "_error": str(e)})
            continue
        if isinstance(d, dict):
            d["_file"] = str(f)
            out.append(d)
        else:
            out.append({"_file": str(f), "_error": "JSON value is not an object"})
    return out


def dom_fields(dom: dict) -> list[tuple[str, str, str]]:
    fl = dom.get("fields")
    if isinstance(fl, dict):
        fl = [{"label": k, "value": v} for k, v in fl.items()]
    return [
        (f.get("label") or "", f.get("value"), f.get("kind") or "text")
        for f in fl or []
        if isinstance(f, dict) and isinstance(f.get("value"), str)
    ]


def dossier_for(dom: dict, arg: str | None) -> Path | None:
    name = arg or dom.get("dossier")
    if not name and dom.get("_file") and (REPO / "applications" / Path(dom["_file"]).stem).is_dir():
        name = Path(dom["_file"]).stem
    if not name:
        return None
    d = resolve_dossier(name if "/" in str(name) else f"applications/{name}")
    return d if d.is_dir() else None


_NOT_A_QUESTION = re.compile(r"[\W_\d]*(?:(?:this (?:field|question) is )?(?:required|optional)(?: field)?|yes|no|n/a"
                             r"|(?:please )?(?:select|choose|pick|check)(?: (?:an?|one|all|your|answer|option|options|that|appl(?:y|ies)))*)?[\W_]*", re.I)


PICKS = ("radio", "select", "yesno", "combo", "checkbox")


def unread_question_findings(dom: dict, visa_cfg: dict | None = None, kb12_path: Path = KB12) -> list[str]:
    """A Yes/No answer filed under words that are not its question, and a work-authorization question no field was read as."""
    import visa_gate as vg
    fields = [f for f in dom.get("fields") or [] if isinstance(f, dict) and str(f.get("value") or "").strip()]
    picks = [f for f in fields if f.get("kind") in PICKS]
    shared = collections.Counter(_name_key(str(f.get("label") or "")) for f in picks if BARE_YESNO.fullmatch(str(f["value"])))
    fix = "Read the question on the page, write its exact words into this field's `label` in the saved read-back, and run handover again."
    out = []
    for f in picks:
        label = str(f.get("label") or "")
        if not label or label == f.get("unlabelled"):
            continue  # reported by the caller
        if _NOT_A_QUESTION.fullmatch(label):
            out.append(f'the {f["kind"]} field holding "{str(f["value"])[:50]}" was read under "{label[:40]}", which is not a question. {fix}')
        elif "?" not in label and BARE_YESNO.fullmatch(str(f["value"])) and shared[_name_key(label)] > 1:
            out.append(f'more than one Yes/No answer was read under "{label[:60]}" (this one holds "{str(f["value"])[:20]}"), so that is a '
                       f"heading, not the question. {fix} If it is the question and the form asks it once per entry, add which entry "
                       'this is to each label ("(employer 2)").')
    read = [str(f.get("label") or "") for f in dom.get("fields") or [] if isinstance(f, dict)]
    read += [_blank_parts(b)[1] or "" for b in dom.get("blanks") or []]
    read = [r for r in read if vg.classify(r) is not None]  # a label cut before its question was not read

    def carries(label: str, q: str) -> bool:
        """Is this label the question the page printed? A short label inside a longer question is only when both ask the same."""
        r, key = _name_key(label), _name_key(q)
        if len(r) <= 11:
            return False
        if key in r or (len(key) > 900 and key[:900] in r):
            return True
        # Other words on the same line may be a neighbour's label or a hint; words about the right to work make it another question.
        return r in key and not re.search(r"sponsor|visa|authori[sz]|citizen|without|unless|restrict|permit", key.replace(r, " ", 1))

    for q in dom.get("asked") or []:
        if vg.classify(str(q)) is None or any(carries(r, str(q)) for r in read):
            continue
        out.append(f'the page asks "{str(q)[:160]}", and no field in the read-back carries that question, so its answer is not checked. '
                   "Find the control it belongs to, the one right below it if it is a heading, and write these words into that field's `label` in the "
                   "saved read-back, before the words already there (add the field if it is missing). If it has no control at all, delete it from "
                   "`asked`. Then run handover again.")
    return out


def handover_findings(
    dom: dict,
    dossier: Path | None,
    *,
    kb12_path: Path = KB12,
    facts_path: Path = FACTS,
    visa_cfg: dict | None = None,
    resume_path: Path = RESUME,
    kb07_path: Path = KB07,
) -> tuple[list[str], list[str]]:
    """Returns (blocking_findings, notes)."""
    if dom.get("_error"):
        return [f"cannot read {dom['_file']}: {dom['_error']}"], []
    out: list[str] = []
    missing = [k for k in ("fields", "blanks") if dom.get(k) is None]
    if missing or (dom.get("scanned") == 0 and not dom.get("unreadableShadow")):
        out.append(
            "not a full read-back of the form (" + (f"no {' or '.join(missing)} in it" if missing else "it scanned 0 fields")
            + "): run scripts/form_blanks.js on the open form and save everything it returns."
        )
    notes: list[str] = []
    if (dom.get("unreadableShadow") or 0) > 0:
        out.append(f"{dom['unreadableShadow']} question(s) on this page sit in a part scripts/form_blanks.js cannot open (a shadow root). "
                   "Take a snapshot of the page, which shows them, add each one to `fields` or `blanks` in the saved read-back with its exact "
                   "words and answer, set `scanned` to the number of questions and `unreadableShadow` to 0, and run handover again.")
    if (dom.get("unreadableFrames") or 0) > 0:
        where = ", ".join(str(u)[:160] for u in dom.get("frameUrls") or []) or "the iframe's src"
        note = (f"{dom['unreadableFrames']} iframe(s) on this page were not swept. A form inside one is read by opening the "
                f"frame's own address in its own tab and running scripts/form_blanks.js there: {where}")
        if dom.get("scanned") == 0:
            out[:] = [f"no form field on this page itself: {note}"]
        else:
            notes.append("warning: " + note)
    for f in dom.get("fields") if isinstance(dom.get("fields"), list) else []:
        if not isinstance(f, dict) or not str(f.get("value") or "").strip():
            continue
        label = str(f.get("label") or "")
        if label and label != f.get("unlabelled"):
            continue
        shown = f'the {f.get("kind") or "text"} field "{label or "?"}" holding "{str(f["value"])[:50]}"'
        if f.get("kind") in PICKS:
            out.append(f"the question of {shown} was not read, so its answer is not checked. Read it on the page, write its "
                       "exact words into this field's `label` in the saved read-back, and run handover again.")
        else:
            notes.append(f"READ BY EYE: {shown} has no label on the page.")
    out += unread_question_findings(dom, visa_cfg, kb12_path)
    if dossier is not None and _forward_exempt(dossier):
        notes.append("NOT CHECKED: typed text against the writer's files (this dossier is older than that rule). Read each typed answer.")
    if dom.get("submitted"):
        out.append(
            "this page shows a submission confirmation: the form is already submitted; "
            "close the tab and never refill it."
        )
    if dossier is None:
        out.append(
            "no dossier named (--dossier, a `dossier` key, or save the read-back as <dossier>.json): "
            "uploads unverifiable."
        )
    else:
        out += submitted_fails(dossier)
        out += check_uploads(dom, dossier, notes)
    out += check_blanks(dom.get("blanks"), kb12_path)
    out += check_cover_equivalent(dom)
    for m in dom.get("mismatched") or []:
        out.append(
            f'"{m.get("field", "?")}" shows "{m.get("shown", "")}" but React holds '
            f'"{m.get("stored", "")}": it will revert on the next edit. Retype it by keystroke.'
        )
    # A field known only by its code name was stopped above; its name is not a question to judge an answer by.
    fields = dom_fields({"fields": [f for f in dom["fields"] if not (isinstance(f, dict) and f.get("unlabelled") and f.get("label") == f["unlabelled"]
                                                                   and f.get("kind") in PICKS)]}
                        if isinstance(dom.get("fields"), list) else dom)
    roles, _ = load_roles(dossier=dossier, resume=resume_path, kb=kb07_path)
    if roles:
        for label, value, kind in fields:
            if is_desc_label(label, kind):
                verdict, msg = judge(value, roles, strong=bool(STRONG_LABEL.search(label)))
                if verdict == "fail":
                    out.append(msg)
                elif verdict == "unsure":
                    notes.append(f'READ BY EYE [{label[:40]}]: {msg}')
    elif any(is_desc_label(label, kind) and (value or "").strip() for label, value, kind in fields):
        notes.append("work history: NOT CHECKED (no roles in resume.html).")

    visa_fails, visa_notes = check_visa(fields, cfg=visa_cfg, kb12_path=kb12_path)
    out += identity_findings(fields, kb12_path)
    out += visa_fails
    notes += visa_notes
    out += check_values(fields, kb12_path=kb12_path)
    names = own_names(dossier=dossier, resume=resume_path, kb07=kb07_path, facts=facts_path)
    out += check_additional_notes(
        fields,
        names=names,
        url=dom.get("url") or "",
        dossier_name=dossier.name if dossier else "",
    )
    out += typed_on_record_findings(dom, dossier, kb12_path=kb12_path, facts_path=facts_path)
    return out, notes


NOT_CHECKED = (
    "NOT checked here: how any typed text sounds (typed free text is only matched word for word "
    "against the dossier's writer files), whether a Yes or No with no KB-12 row is true, addresses, anything inside an unreadable iframe, and controls the "
    "read-back snippet does not see."
)


def form_findings(dom: dict, dossier: Path | None) -> tuple[list[str], list[str]]:
    """Everything that keeps one form from counting as filled: handover and report both ask this."""
    f, notes = handover_findings(dom, dossier)
    f = tmp_copy_fails(dossier) + f
    if dossier is None and any(_is_prose_unit(l, v, k) for l, v, k in dom_fields(dom)):
        f.append("free text needs a dossier to match against writer files; pass --dossier <dossier>.")
    return f, notes


def handover(paths: list[str], dossier_arg: str | None) -> int:
    doms = load_doms(paths)
    if not doms:
        print("fill_ready handover: NOT CHECKED: no DOM read-back found (run scripts/form_blanks.js and save its JSON).")
        return 3
    if all(d.get("_error") for d in doms):
        for d in doms:
            print(f"  [UNREADABLE] {d['_file']}: {d['_error']}")
        print("fill_ready handover: NOT CHECKED: no readable DOM read-back.")
        return 3
    bad = 0
    for dom in doms:
        dossier = dossier_for(dom, dossier_arg)
        f, notes = form_findings(dom, dossier)
        url = (dom.get("url") or dom.get("_file", ""))[:80]
        if f:
            bad += 1
            print(f"BLOCK {url}")
            for x in f:
                print(f"  [BLOCK] {x}")
        else:
            print(f"OK    {url}")
        for n in notes:
            print(f"  [NOTE] {n}")
        for label in user_blanks(dom.get("blanks")):
            print(f'  [USER] (your own signature or self-ID answer; not a block): "{label[:90]}"')
        for label in left_blank(dom.get("blanks")):
            print(f'  [USER] (optional, left blank: KB-12 has no answer for it): "{label[:90]}"')
        for label in pay_blanks(dom.get("blanks")):
            print(f'  [USER] (required, and the number is yours: KB-12 section 4): "{label[:90]}"')
        for _, label, _ in map(_blank_parts, dom.get("blanks") or []):
            if COND_BLANK.search(label or ""):
                print(f'  [CONDITIONAL] blank (right when the question above it is No / Not yet): "{label[:90]}"')
    print(f"fill_ready handover: {len(doms)} form(s) read, {bad} blocked. {NOT_CHECKED}")
    return 2 if bad else 0


# ============================ report: the only count ============================

FORM_ID_PARAM = re.compile(r"for|token|gh_jid|jid|id|pid|(?:job|req|requisition|posting|position|vacancy|career_job_req)[_-]?(?:id|no|number)?", re.I)


def form_key(dom: dict) -> str:
    raw = (dom.get("url") or dom.get("_file", "")).split("#")[0]
    u = re.sub(r"/application$|/apply$", "", raw.split("?")[0].rstrip("/"))
    q = parse_qs(urlsplit(raw).query)
    # A shared form address tells its postings apart by an id in the query; tracking tags are not one.
    keep = [f"{k}={q[k][0]}" for k in sorted(q) if FORM_ID_PARAM.fullmatch(k) and q[k][0]]
    return u + ("?" + "&".join(keep) if keep else "")


def report_counts(doms: list[dict], requested: int, findings=None, dossier_arg: str | None = None) -> tuple[int, list[str]]:
    seen, verified, lines = set(), 0, []
    for dom in doms:
        k = form_key(dom)
        if k in seen:
            lines.append(f"  duplicate read-back of {k[:70]}: counted once")
            continue
        seen.add(k)
        if findings is None:
            f, _ = form_findings(dom, dossier_for(dom, dossier_arg))
        else:
            res = findings(dom, dossier_for(dom, dossier_arg))
            f = res[0] if isinstance(res, tuple) else res
        if f:
            lines.append(f"  not complete {k[:70]}: {f[0][:140]}")
        else:
            verified += 1
    missing = requested - len(seen)
    if missing > 0:
        lines.append(f"  {missing} form(s) have no DOM read-back (counted as 0)")
    return verified, lines


def report(requested: int, paths: list[str], dossier_arg: str | None = None) -> int:
    doms = load_doms(paths)
    if requested < 1 or not doms:
        print(f"fill_ready report: NOT CHECKED: {'no read-back to count' if requested > 0 else 'the requested count is 0'}"
              + (f"; filled 0 of {requested}" if requested > 0 else ""))
        return 2 if requested > 0 else 3
    if dossier_arg and len(doms) > 1:
        print("fill_ready report: --dossier names one form's dossier. For several, put a `dossier` key in each "
              "read-back or save it as <dossier>.json.", file=sys.stderr)
        return 3
    verified, lines = report_counts(doms, requested, dossier_arg=dossier_arg)
    print(f"filled {verified} of {requested}, verified by DOM")
    for ln in lines:
        print(ln)
    extra = len({form_key(d) for d in doms}) - requested
    if extra > 0:
        print(f"  {extra} more read-back(s) than forms requested: remove the ones from earlier runs, then count again")
        return 2
    return 0 if verified >= requested else 2


# ============================ tabs ============================

def _company(row: dict) -> str:
    return row["co"].split(" (")[0].strip().lower()


def tabs_report(tabs_list: list[str], rows: list[dict], out=print, heading=has_submitted_heading) -> int:
    submitted_cos: dict[str, list[str]] = {}
    for r in rows:
        if r["status"] in SUBMITTED_STATES:
            submitted_cos.setdefault(_company(r), []).append(r["role"])
    n_sub = n_closed = 0
    for n, url in enumerate(tabs_list, 1):
        kind, hits = classify_tab(url, rows, heading)
        label = "; ".join(f'{h["co"]} / {h["role"]} / {h["status"]}' for h in hits)
        if kind == "SUBMITTED":
            n_sub += 1
        elif kind == "CLOSED":
            n_closed += 1
        extra = ""
        if kind == "OPEN":
            others = [role for role in submitted_cos.get(_company(hits[0]), []) if role != hits[0]["role"]]
            if others:
                extra = f" (a different role at this company went in: {'; '.join(others)})"
        out(f"{n:3} {kind:9} {label or '-'}{extra} | {url[:100]}")
    out(f"fill_ready tabs: {len(tabs_list)} tabs, {n_sub} submitted, {n_closed} closed posting.")
    if n_sub or n_closed:
        out("Close the SUBMITTED and CLOSED tabs with the browser tool (close_page). Never fill one of them again.")
    return n_sub


def _read_tabs_input(argv: list[str]) -> tuple[str | None, str | None]:
    if "--file" in argv:
        i = argv.index("--file")
        if i + 1 >= len(argv):
            return None, "--file needs a path."
        try:
            return Path(argv[i + 1]).read_text(encoding="utf-8", errors="replace"), None
        except OSError as e:
            return None, f"cannot read {argv[i + 1]}: {e.strerror or e}"
    if "-" not in argv or sys.stdin is None or sys.stdin.isatty():
        return None, (
            "no tab list given. List the tabs with the browser tool, then run "
            "`fill_ready.py tabs --file <path>`, or pipe them in with `-`."
        )
    return sys.stdin.read(), None


def tabs(argv: list[str]) -> int:
    if "--close" in argv:
        print("fill_ready tabs never closes tabs. Close the flagged ones with the browser tool (close_page).")
    if not TRACKER.is_file():
        print("fill_ready tabs: NOT CHECKED, there is no pipeline/tracker.html.")
        return 3
    text, err = _read_tabs_input(argv)
    if err:
        print("fill_ready tabs: NOT CHECKED, " + err)
        return 3
    urls = tab_urls(text)
    if not urls:
        print("fill_ready tabs: NOT CHECKED, the input had no web addresses in it.")
        return 3
    rows = tracker_rows(TRACKER.read_text(encoding="utf-8", errors="replace"))
    return 1 if tabs_report(urls, rows) else 0


# ============================ gates: every dossier gate in one call ============================

def _gate_commands(d: str, writing: bool = False) -> list[tuple[str, list[str]]]:
    py = sys.executable
    root = REPO / d
    cover = f"{d}/cover-letter/cover-note.md"
    res_pdf = dossier_pdf(root, "resume")
    res_target = f"{d}/resume/{res_pdf.name}" if res_pdf is not None else f"{d}/resume/resume.html"
    cmds = [
        ("verify_claims", [py, "scripts/verify_claims.py", d]),
        ("resume_gate", [py, "scripts/resume_gate.py", res_target]),
        ("voice_check", [py, "scripts/voice_check.py", "--sendable", cover]),
        ("resume-current", [py, "scripts/fill_ready.py", "resume-current", d]),
    ]
    if cover_slot(root) == "none" and not (root / "cover-letter" / "cover-note.md").is_file():
        cmds = [c for c in cmds if c[0] != "voice_check"]
    if (root / "referrals.md").is_file():
        cmds.append(("outreach_format", [py, "scripts/outreach_format.py", d]))
    if not writing:
        cmds.append(("pre", [py, "scripts/fill_ready.py", "pre", d]))
    cmds.append(("seniority", [py, "scripts/seniority_gate.py", d]))
    return cmds


def _run_cmd(argv: list[str]) -> tuple[int, str]:
    p = subprocess.run(argv, cwd=REPO, capture_output=True, text=True)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def run_gates(d: str, runner=_run_cmd, writing: bool = False, preflight=pre) -> tuple[int, list[str]]:
    cmds = _gate_commands(d, writing)
    with ThreadPoolExecutor(max_workers=6) as ex:
        outs = list(ex.map(lambda c: runner(c[1]), cmds))
    if writing:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = preflight(d, writing=True)
        cmds.append(("pre", []))
        outs.append((code, buf.getvalue()))
    summary, detail, not_checked, bad, skipped = [], [], "", 0, []
    for (name, _), (code, out) in zip(cmds, outs):
        ok, label = code == 0, str(code)
        if name == "seniority":
            m = re.search(r"\b(PASS|REVIEW|DROP)\b", out)
            if code == 3:
                label, ok = "NOT CHECKED", True
                skipped.append("seniority")
            elif m:
                label, ok = m.group(1), code == 0
                if label == "DROP" and ok:
                    label = "DROP (kept on your word)"
            else:
                label, ok = f"exit {code}", False
        elif name == "resume-current" and code == 3:
            label, ok = "NOT CHECKED", True
            skipped.append("resume-current")
        if name == "verify_claims":
            m = re.search(r"^\s*NOT checked:.*$", out, re.M)
            not_checked = m.group(0).strip() if m else "(no NOT-checked line printed)"
        summary.append(f"{name} {label}")
        if not ok:
            bad += 1
            lines = [l for l in out.splitlines() if l.strip()][:8]
            extra = " (note: /wave asks the user before setting passed on a seniority DROP)" if name == "seniority" and label == "DROP" else ""
            detail.append(f"--- {name} (exit {code}){extra}\n" + "\n".join("    " + l[:220] for l in lines))
    report_lines = [f"gates {d}: " + " | ".join(summary), f"verify_claims {not_checked}"] + detail
    if writing:
        report_lines.append("cover PDF check NOT run (--writing): a fill needs `fill_ready.py gates` without --writing")
    if skipped and not bad:
        report_lines.append(f"NO GATE FAILED, but NOT CHECKED: {', '.join(skipped)}. Run each by hand to see why, "
                            "fix the cause or read that part yourself, and say so at handover.")
        return 3, report_lines
    report_lines.append("ALL GATES PASS" if not bad else f"{bad} GATE(S) FAIL: fix your copy, never the gate")
    return (0 if not bad else 1), report_lines


def gates(d: str, writing: bool = False) -> int:
    d = d.rstrip("/")
    if not (REPO / d).is_dir():
        print(f"fill_ready gates: no dossier folder {d} (pass applications/<slug>, from the repo root)")
        return 3
    code, rep = run_gates(d, writing=writing)
    print("\n".join(rep))
    return code


# ============================ selftest (sandboxed, multi-field fixtures) ============================

def selftest() -> int:
    global REPO, TRACKER, RESUME, FACTS, KB07, KB12, TMP_ROOT, TRIAL_ROOT
    ok = True

    def expect(name: str, cond: bool, extra: str = ""):
        nonlocal ok
        if not cond:
            ok = False
            print(f"  [FAIL] {name}" + (f"  <-- {extra}" if extra else ""))
        else:
            print(f"  [ok ] {name}")

    saved = (REPO, TRACKER, RESUME, FACTS, KB07, KB12, TMP_ROOT, TRIAL_ROOT)
    try:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            REPO = root
            TRACKER = root / "pipeline" / "tracker.html"
            RESUME = root / "resume" / "resume.html"
            FACTS = root / "knowledge-base" / "00-facts.md"
            KB07 = root / "knowledge-base" / "07-master-resume.md"
            KB12 = root / "knowledge-base" / "12-application-answers.md"
            TMP_ROOT = root / "scratch"
            TRIAL_ROOT = TMP_ROOT / "trial"
            (root / "pipeline").mkdir()
            (root / "resume").mkdir()
            (root / "knowledge-base").mkdir()
            (root / "applications").mkdir()

            sample_resume = """<style>li{}</style>
<h2>Experience</h2>
<div class="job"><div class="job-title"><span class="co">Northwind Clinic</span> &middot; Springfield</div>
<div class="role"><div class="role-title">Charge Nurse &middot; Full-time</div><div class="job-dates">2023 to 2025</div></div>
<div class="role"><div class="role-title">Staff Nurse &middot; Full-time</div><div class="job-dates">2020 to 2023</div></div>
<ul><li>Ran the night shift for a 24-bed unit.</li><li>Trained eleven new nurses on the charting system.</li><li>Cut medication errors on the unit by a third.</li></ul></div>
<div class="job"><div class="job-title"><span class="co">Globex Freight</span> &middot; Dock Lead</div>
<ul><li>Scheduled 40 inbound trucks a day.</li><li>Rebuilt the cycle count so it matched the system.</li></ul></div>
<h2>Selected Projects</h2><ul><li class="proj"><b>Shift Handoff Board, lead.</b> Built a board.</li></ul>
"""
            RESUME.write_text(sample_resume, encoding="utf-8")

            FACTS.write_text(
                "# 00-facts\n## 4. Work history\n"
                "- **F-EMP-1** Northwind Clinic | Charge Nurse | Jun 2020 - Present | Springfield | night unit\n"
                "## 5. Projects and portfolio\n"
                "- **F-PROJ-1** Shift Handoff Board\n"
                "## 9. Machine block\n```resume-employment\n"
                "Northwind Clinic | Charge Nurse | Jun 2020 - Present\n"
                "Globex Freight | Dock Lead | Jan 2018 - May 2020\n```\n",
                encoding="utf-8",
            )

            kb12_text = (
                "# 12-application-answers\n"
                "## 1. Identity\n"
                "| Field | Value |\n|---|---|\n"
                "| First name | Jordan |\n"
                "| Willing to relocate | Yes |\n"
                "## 1b. Work history\n"
                "Northwind Clinic: Jun 2020 - Present.\n"
                "## 2. Links\n"
                "## 3. Work authorization\n"
                "```work-authorization\n"
                "authorized-now: YES | Authorized to work\n"
                "sponsorship-to-begin: NO | No sponsorship needed to start\n"
                "sponsorship-now-or-future: NO | No sponsorship needed\n"
                "restricted-authorization: NO | Unrestricted\n"
                "```\n"
                "### If the field is free text instead of yes/no\n"
                "No sponsorship needed.\n"
                "### 5c. Standing screening\n"
                "| Question | Answer |\n|---|---|\n"
                "| Are you at least 18 years of age? | Yes |\n"
                "| Have you worked for a government agency? | No |\n"
            )
            KB12.write_text(kb12_text, encoding="utf-8")

            tracker_text = (
                'const APPLICATIONS = [\n'
                '  {co:"Northwind Health", role:"Registered Nurse, ICU", status:"applied", '
                'apply:"https://job-boards.greenhouse.io/northwind/jobs/7700112233", folder:"applications/northwind-rn"},\n'
                '  {co:"Northwind Health", role:"Charge Nurse", status:"lead", '
                'apply:"https://job-boards.greenhouse.io/northwind/jobs/7700445566", folder:"applications/northwind-charge"},\n'
                '  {co:"Initech", role:"Staff Accountant", status:"passed", '
                'apply:"https://jobs.ashbyhq.com/initech/1a2b3c4d-1111-4222-8333-444455556666"},\n'
                '  {co:"Globex Logistics", role:"Dispatcher", status:"ghosted", '
                'apply:"https://careers.example.com/globex/dispatcher-days/", next:"called 555123 twice", folder:""},\n'
                '  {co:"Hooli Retail", role:"Store Manager", status:"lead", '
                'apply:"https://www.example.org/", folder:""},\n'
                '];\n'
                'const NETWORK = [\n'
                '  {co:"Umbrella", name:"Sam Lee", status:"sent", note:"https://careers.example.com/umbrella/electrician"},\n'
                '];\n'
            )
            TRACKER.write_text(tracker_text, encoding="utf-8")

            # --- bundle checks ---
            clean_letter = (
                "Hi Sam,\n\n"
                "Your clinic keeps night staffing steady across a large rural county. "
                "I want to bring my charting discipline to your team.\n\n"
                "Thanks,\nJordan Rivera"
            )
            stale_em = "At my last unit I ran triage \u2014 nights and weekends \u2014 for two years."
            stale_over = "Your huddle at shift change is exactly how I work. I'm authorized to work in the US."
            fenced = (
                "# Cover note: Acme\n\n---\n" + clean_letter + "\n---\n\n"
                "## Sources\n| Line | Source |\n|---|---|\n| a | b |\n"
            )

            def mk_dossier(name, *, pdf=True, note=None, pdf_older=False, app_md="", res_pdf=False):
                d = root / "applications" / name
                cov = d / "cover-letter"
                cov.mkdir(parents=True, exist_ok=True)
                (d / "resume").mkdir(parents=True, exist_ok=True)
                if res_pdf:
                    (d / "resume" / "Jordan Rivera - Resume.pdf").write_bytes(b"%PDF-1.4 placeholder")
                if app_md:
                    (d / "application.md").write_text(app_md, encoding="utf-8")
                if pdf:
                    (cov / "Jordan Rivera - Cover Letter.pdf").write_bytes(b"%PDF-1.4 placeholder")
                if note is not None:
                    n = cov / "cover-note.md"
                    n.write_text(note, encoding="utf-8")
                    if pdf_older and pdf:
                        st = n.stat()
                        os.utime(cov / "Jordan Rivera - Cover Letter.pdf", (st.st_mtime - 7200, st.st_mtime - 7200))
                return d

            expect("bundle: clean dossier passes", not check_dossier(mk_dossier("clean", note=clean_letter)))
            expect("bundle: absent cover without slot blocks", bool(check_dossier(mk_dossier("absent", pdf=False))))
            expect("bundle: Cover slot: none passes without cover",
                   not check_dossier(mk_dossier("slot-none", pdf=False, app_md="Cover slot: none\n")))
            expect("bundle: Cover slot: unknown blocks without cover",
                   bool(check_dossier(mk_dossier("slot-unk", pdf=False, app_md="Cover slot: unknown\n"))))
            expect("bundle: Cover slot: upload blocks without cover",
                   bool(check_dossier(mk_dossier("slot-up", pdf=False, app_md="Cover slot: upload\n"))))
            expect("bundle: attachment pointing at portfolio field reads as none",
                   cover_slot(mk_dossier("slot-port", pdf=False,
                                         app_md="Cover slot: attachment field 4\n## Form fields\n4. Upload portfolio or work samples\n## Other\n")) == "none")
            expect("bundle: attachment pointing at why-us field reads as none",
                   cover_slot(mk_dossier("slot-why", pdf=False,
                                         app_md="Cover slot: attachment field 3\n## Form fields\n3. Why do you want to join us?\n## Other\n")) == "none")
            expect("bundle: em-dash cover blocks and names hit",
                   any("dash" in x.lower() or "voice_check" in x for x in check_dossier(mk_dossier("stale", note=stale_em))))
            expect("bundle: over-confident + unasked work-auth cover blocks",
                   bool(check_dossier(mk_dossier("stale2", note=stale_over))))
            expect("bundle: PDF older than note blocks",
                   bool(check_dossier(mk_dossier("older", note=clean_letter, pdf_older=True))))
            expect("bundle: fenced note with markdown table passes",
                   not check_dossier(mk_dossier("fenced", note=fenced)))
            expect("bundle: unreadable resume PDF blocks via resume_gate",
                   bool(check_dossier(mk_dossier("bad-res", note=clean_letter, res_pdf=True))))

            # --- pre checks ---
            expect("pre: unchecked BLOCKING under OPERATOR ACTIONS blocks",
                   len(scan_blocking("## OPERATOR ACTIONS\n- [ ] BLOCKING: fix line\n## Next\n- [ ] BLOCKING: ignore\n", "rp")) == 1)
            expect("pre: checked BLOCKING passes",
                   not scan_blocking("## A8. OPERATOR ACTIONS before submit\n- [x] BLOCKING: done\n", "rp"))

            rows = tracker_rows(tracker_text)
            expect("pre: tracker_rows reads APPLICATIONS only", len(rows) == 5)
            d_sub = mk_dossier("northwind-rn", note=clean_letter, app_md="## SUBMITTED\n")
            expect("pre: ## SUBMITTED blocks", len(submitted_fails(d_sub, rows)) == 2)
            expect("pre: line-1 ## SUBMITTED detected", has_submitted_heading("northwind-rn"))
            d_act = mk_dossier("northwind-charge", note=clean_letter)
            expect("pre: active lead passes submitted_fails", not submitted_fails(d_act, rows))

            # scratch-copy guard
            sc = TRIAL_ROOT / "northwind-rn"
            sc.mkdir(parents=True)
            expect("pre: scratch copy blocked by tmp_copy_fails", bool(tmp_copy_fails(sc)))
            expect("pre: trial copy skips tracker submit match",
                   not submitted_fails(sc, rows))

            # routing
            expect("pre: paste-kit-only blocks",
                   bool(routing_fails("https://jobs.example.com/x", {"Ex": {"hosts": ["jobs.example.com"], "route": "paste-kit-only", "why": "blocked"}})))
            expect("pre: automation route passes",
                   not routing_fails("https://jobs.ashbyhq.com/acme/123", load_routing()))

            # form_state_fails
            expect("pre: open submitted tab blocks",
                   bool(form_state_fails(d_act, rows, urls=["https://job-boards.greenhouse.io/northwind/jobs/7700112233"])))
            expect("pre: --dom submitted blocks",
                   bool(form_state_fails(d_act, rows, dom={"url": "https://job-boards.greenhouse.io/northwind/jobs/7700445566", "submitted": True}, urls=[])))
            expect("pre: --dom wrong job id blocks",
                   bool(form_state_fails(d_act, rows, dom={"url": "https://job-boards.greenhouse.io/northwind/jobs/9999999999", "submitted": False}, urls=[])))

            # cover_pdf_fails
            d_cov = mk_dossier("cov-check", note=clean_letter)
            expect("pre: cover_pdf_fails passes exact match", not cover_pdf_fails(d_cov, totext=lambda _p: clean_letter))
            expect("pre: cover_pdf_fails handles hyphen wrap",
                   not cover_pdf_fails(mk_dossier("cov-hyph", note="Hi Sam,\n\nVisit my well-known site today.\n\nThanks,\nJordan Rivera"),
                                       totext=lambda _p: "Hi Sam,\n\nVisit my well-\nknown site today.\n\nThanks,\nJordan Rivera"))
            expect("pre: cover_pdf_fails catches missing sentence",
                   bool(cover_pdf_fails(d_cov, totext=lambda _p: "Hi Sam,\n\nYour clinic keeps night staffing steady across a large rural county.\n\nThanks,\nJordan Rivera")))
            expect("pre: cover_pdf_fails catches missing pdftotext",
                   any("poppler" in x for x in cover_pdf_fails(d_cov, totext=lambda _p: (_ for _ in ()).throw(FileNotFoundError()))))

            # resume_pdf_check
            d_res = mk_dossier("res-check", note=clean_letter, res_pdf=True)
            (d_res / "resume" / "resume.html").write_text("<p>hello</p>", encoding="utf-8")
            fresh_copy = root / "fresh.pdf"
            def _stub_render(_hp):
                fresh_copy.write_bytes(b"%PDF-1.4")
                return fresh_copy
            expect("pre: resume_pdf_check matches equal text",
                   resume_pdf_check(d_res, render=_stub_render, totext=lambda _p: "Jordan Rivera")[0] == "ok")
            expect("pre: resume_pdf_check flags stale PDF",
                   resume_pdf_check(d_res, render=_stub_render, totext=lambda p: "Old text" if p != fresh_copy else "New text")[0] == "fail")
            expect("pre: resume_pdf_check returns not_checked when renderer missing",
                   resume_pdf_check(d_res, render=lambda _p: None)[0] == "not_checked")

            # review_sha_fails + restamp
            d_sha = mk_dossier("sha-check", note=clean_letter)
            (d_sha / "resume" / "tailoring.md").write_text("## Changed lines\n| # | a |\n", encoding="utf-8")
            (d_sha / "resume" / "resume.html").write_text("<p>v1</p>", encoding="utf-8")
            expect("pre: tailored resume without sha fails", bool(review_sha_fails(d_sha)))
            with contextlib.redirect_stdout(io.StringIO()):
                rc_refuse = restamp(str(d_sha), runner=lambda _argv: (1, "fail"))
                rc_stamp = restamp(str(d_sha), runner=lambda _argv: (0, "ok"))
            expect("pre: restamp refuses on gate fail, stamps on pass",
                   rc_refuse == 2 and rc_stamp == 0 and not review_sha_fails(d_sha))

            # master_review_notes (optional note, never refuses)
            expect("pre: master_review_notes emits optional note",
                   len(master_review_notes(note=lambda: "master changed")) == 1)

            # --- handover checks ---
            roles = roles_from_html(sample_resume)
            nurse = roles[0]
            expect("handover: two-title work history passes on bullets",
                   judge(" ".join(nurse["bullets"]), roles)[0] == "ok")
            expect("handover: reordered bullets pass",
                   judge(" ".join(reversed(nurse["bullets"])), roles)[0] == "ok")
            expect("handover: earlier_line passes for multi-title employer",
                   judge(earlier_line(nurse), roles)[0] == "ok")
            expect("handover: added sentence fails",
                   judge(" ".join(nurse["bullets"]) + " Also hosted trivia night.", roles)[0] == "fail")
            d_tail = mk_dossier("tailored-wh", note=clean_letter)
            (d_tail / "resume" / "resume.html").write_text(
                sample_resume.replace("Scheduled 40 inbound trucks a day.", "Scheduled 48 inbound trucks a day."),
                encoding="utf-8",
            )
            t_roles, _ = load_roles(dossier=d_tail)
            expect("handover: dossier tailored bullet beats master",
                   any("48 inbound" in b for r in t_roles for b in r["bullets"]))

            # visa checks via visa_gate
            import visa_gate as vg
            orig_kb = vg.KB_ANSWERS
            try:
                vg.KB_ANSWERS = KB12
                vcfg = vg.load_expected()
            finally:
                vg.KB_ANSWERS = orig_kb
            expect("handover: visa correct answers pass",
                   not check_visa([
                       ("Are you legally authorized to work in the United States?", "Yes", "radio"),
                       ("Do you require sponsorship to begin employment?", "No", "radio"),
                       ("Will you now or in the future require sponsorship?", "No", "radio"),
                   ], cfg=vcfg, kb12_path=KB12)[0])
            expect("handover: visa inverted answer blocked",
                   bool(check_visa([
                       ("Will you now or in the future require sponsorship?", "Yes", "radio"),
                   ], cfg=vcfg, kb12_path=KB12)[0]))
            expect("handover: visa unclassified line blocked (STOP and ask)",
                   bool(check_visa([
                       ("Are you authorized to work without a temporary permit?", "Yes", "radio"),
                   ], cfg=vcfg, kb12_path=KB12)[0]))
            expect("handover: visa missing KB-12 reports NOT CHECKED note",
                   any("NOT CHECKED" in n for n in check_visa([
                       ("Are you legally authorized to work in the United States?", "Yes", "radio"),
                   ], cfg=None, kb12_path=root / "nonexistent.md")[1]))

            expect("handover: a work-authorization option with more words than Yes or No goes to the user",
                   bool(check_visa([
                       ("Will you now or in the future require sponsorship?", "No, I require sponsorship", "select"),
                   ], cfg=vcfg, kb12_path=KB12)[0]))

            # blanks
            status_no = dict(vcfg, wording=[(["U.S. citizen"], "NO", "not a citizen")])
            expect("handover: an option claiming a status the user recorded as No never reads as that No",
                   visa_token("I am a U.S. citizen", vg, status_no) is None and visa_token("U.S. citizen", vg, status_no) is None)
            expect("handover: a required follow-up left blank blocks, an optional one does not",
                   bool(check_blanks([["text", "If yes, give details", True]]))
                   and not check_blanks([["text", "If yes, give details", False]]))
            kb_b = root / "kb12-blanks.md"
            kb_b.write_text("| Field | Value |\n|---|---|\n| First name | Robin |\n| Email | robin@example.com |\n"
                            "| Phone | (614) 555-0177 |\n| Portfolio / personal site | none |\n| LinkedIn | none |\n"
                            "| GitHub | [ ] |\n| Gender | [ ] or \"decline to answer\" |\n| Veteran status | not a veteran |\n",
                            encoding="utf-8")
            opt = [["text", l, False] for l in ("LinkedIn Profile", "Website", "GitHub URL", "Suffix", "Address Line 2")]
            expect("handover: an optional blank KB-12 has no answer for is left and named",
                   not check_blanks(opt + [["combo", "Gender", False]], kb_b) and len(left_blank(opt, kb_b)) == 5)
            expect("handover: an optional blank KB-12 can answer, a required one, a visa one and an open question block",
                   len(check_blanks([["combo", "Veteran Status", False], ["text", "LinkedIn Profile *", False],
                                     ["combo", "Will you now or in the future require sponsorship?", False],
                                     ["text", "Why do you want this job?", False]], kb_b)) == 4)
            expect("handover: a wrong email or phone blocks, the right ones in another format pass",
                   len(identity_findings([("Email *", "robn@example.com", "text"), ("Phone", "614-555-0178", "text")], kb_b)) == 2
                   and len(identity_findings([("Email", "robin@example.com", "text"), ("Email address", "r@example.com", "text")], kb_b)) == 1
                   and not identity_findings([("Email", "Robin@example.com", "text"), ("Mobile phone number", "+1 614 555 0177", "text"),
                                              ("First Name (required)", "Robin", "text")], kb_b))
            expect("handover: a required 'Who referred you?' left blank blocks, a required pay box is named instead",
                   len(check_blanks([["text", "Who referred you?", True], ["text", "Desired salary", True]], kb_b)) == 1)
            kb_n = root / "kb12-short-name.md"
            kb_n.write_text("| Field | Value |\n|---|---|\n| First name | Jin |\n| Last name | Na |\n", encoding="utf-8")
            expect("handover: Na is a real last name, so a wrong one still blocks",
                   len(identity_findings([("Last Name", "Nab", "text")], kb_n)) == 1
                   and not identity_findings([("Last Name", "Na", "text")], kb_n))
            expect("handover: contact fields are compared under their other common labels",
                   all(len(identity_findings([(l, v, "text")], kb_b)) == 1 for l, v in (
                       ("Contact Email", "r@example.com"), ("Confirm email", "r@example.com"), ("Mobile", "614-555-0178"),
                       ("Email address (we will contact you here)", "r@example.com"), ("Phone (mobile)", "614-555-0178")))
                   and len(identity_findings([("Full Name", "Jin Nab", "text")], kb_n)) == 1
                   and not identity_findings([("Full legal name", "Jin A. Na", "text")], kb_n)
                   and not identity_findings([("First name", "Jin", "text"), ("Name", "A Reference", "text")], kb_n))
            expect("handover: a question nobody has answered is asked of the user, never guessed",
                   "ask the user once" in check_blanks([["radio", "Do you have a Class A CDL?", True]], kb_b)[0])
            unread = {"scanned": 2, "blanks": [], "fields": [{"label": "f6", "unlabelled": "f6", "value": "Yes", "kind": "radio"}]}
            expect("handover: a chosen answer whose question was not read blocks until its words are written in",
                   any("was not read" in x for x in handover_findings(unread, None)[0])
                   and not any("was not read" in x for x in handover_findings(
                       dict(unread, fields=[dict(unread["fields"][0], label="Do you own steel-toe boots?")]), None)[0]))
            def blocked(labels, asked=()):
                return unread_question_findings({"blanks": [], "asked": list(asked), "fields": [
                    {"label": l, "value": v, "kind": "radio"} for l, v in labels]})
            sponsor = "Will you now or in the future require sponsorship for a work visa?"
            expect("handover: an answer read under a note, not a question, blocks",
                   all(len(blocked([(l, "Yes")])) == 1 for l in ("Select one", "*", "Required", "Yes", "Please choose an option"))
                   and not blocked([("Do you own steel-toe boots?", "Yes")]))
            expect("handover: two Yes/No answers under one heading block; a repeated real question does not",
                   len(blocked([("Eligibility", "Yes"), ("Eligibility", "No")])) == 2
                   and not blocked([("Did you graduate?", "Yes"), ("Did you graduate?", "Yes")])
                   and not blocked([("Start month", "May"), ("Start month", "June")]))
            expect("handover: a work-authorization question no field was read as blocks",
                   len(blocked([("Eligibility", "No")], [sponsor + " *"])) == 1
                   and not blocked([(sponsor, "No")], [sponsor + " *"])
                   and not blocked([], ["Are you comfortable with a legally required drug test?"]))
            import visa_gate as _vg
            _cfg = {"expected": {_vg.Q_AUTH: "YES", _vg.Q_BEGIN: "NO", _vg.Q_FUTURE: "YES"}, "restricted": False, "also": [], "wording": []}
            def settled(label, value, kind):  # the line a stop prints is the line that clears it
                stop = check_visa([(label, value, kind)], cfg=_cfg, kb12_path=root / "none.md")[0]
                m = re.search(r"wording: (.*?) => (YES|NO) \|", stop[0]) if stop else None
                fixed = dict(_cfg, wording=[([p.strip().lower() for p in m.group(1).split(";")], m.group(2), "sample")]) if m else _cfg
                return bool(stop) and not check_visa([(label, value, kind)], cfg=fixed, kb12_path=root / "none.md")[0]
            expect("handover: the wording line a stop prints clears that stop, for a ticked statement and for an option",
                   settled("I certify that I am legally authorized to work in the United States *", "checked", "checkbox")
                   and settled("What is your work authorization status?", "I am authorized but will need sponsorship later", "select")
                   and settled("Please indicate whether you will now or in the future require visa sponsorship.", "Yes", "radio"))
            _yes = dict(_cfg, wording=[(["i certify that i am legally authorized to work in the united states",
                                         "are you legally authorized to work in the united states?"], "YES", "sample")])
            expect("handover: a recorded wording never answers a longer question that goes on about sponsorship",
                   not check_visa([("I certify that I am legally authorized to work in the United States *", "checked", "checkbox")], cfg=_yes, kb12_path=root / "none.md")[0]
                   and all(check_visa([(q, v, k)], cfg=_yes, kb12_path=root / "none.md")[0] for q, v, k in (
                       ("I certify that I am legally authorized to work in the United States without sponsorship now or in the future", "checked", "checkbox"),
                       ("Are you legally authorized to work in the United States without sponsorship now or in the future?", "Yes", "radio"))))
            future = "Will you now or in the future require sponsorship for employment visa status?"
            lead = "We plan rotas a long way ahead, so please answer for the whole time you expect to be with us. " * 2
            expect("handover: a label cut before its question does not count as that question",
                   len(blocked([(lead[:150], "No")], [lead + future])) == 1 and not blocked([(lead + future, "No")], [lead + future]))
            expect("handover: a short label or a similar question does not stand for the longer one the page prints",
                   len(blocked([("Work authorization", "Yes")], [future])) == 1
                   and len(blocked([("Are you legally authorized to work in the United States?", "Yes")],
                                   ["Are you legally authorized to work in the United States without sponsorship?"])) == 1)
            box = "I will now or in the future require sponsorship to work in the United States"
            expect("handover: a sponsorship statement left unticked is a No to it",
                   len(check_visa([(box, "unchecked", "checkbox")], cfg=_cfg, kb12_path=root / "none.md")[0]) == 1
                   and not check_visa([(box, "checked", "checkbox")], cfg=_cfg, kb12_path=root / "none.md")[0])
            expect("handover: a neutral question answered with a work-authorization statement stops, and its printed line clears it",
                   all(settled(q, v, k) for q, v, k in (
                       ("Which of the following best describes you? *", "I am authorized to work in the U.S. and will not require sponsorship", "select"),
                       ("Please select the statement that applies to you", "U.S. Citizen", "radio"),
                       ("Select all that apply", "Green card holder; Veteran", "checkbox")))
                   and not check_visa([("Which shift suits you best?", "Nights", "select")], cfg=_cfg, kb12_path=root / "none.md")[0])
            expect("handover: no wording line is built from a raw value, and a code name is only asked about once",
                   "wording:" not in check_visa([("What is your work authorization status?", "1", "radio")], cfg=_cfg, kb12_path=root / "none.md")[0][0]
                   and sum("sponsorship" in x for x in handover_findings({"scanned": 1, "blanks": [], "fields": [
                       {"label": "sponsorship", "unlabelled": "sponsorship", "value": "Yes", "kind": "radio"}]}, None, visa_cfg=_cfg)[0]) == 1)
            expect("handover: questions inside a shadow root stop the handover",
                   "shadow root" in handover_findings({"scanned": 0, "blanks": [], "fields": [], "unreadableShadow": 2}, None)[0][0])
            expect("handover: a contact mismatch says what to do when the field is someone else's",
                   "Reference phone" in identity_findings([("Phone", "918-555-0100", "text")], kb_b)[0]
                   and not identity_findings([("Reference phone", "918-555-0100", "text")], kb_b))
            framed = handover_findings({"scanned": 0, "blanks": [], "fields": [], "unreadableFrames": 1,
                                        "frameUrls": ["https://apply.example.com/f/1"]}, None)[0]
            expect("handover: a form inside a frame names the frame's own address", "https://apply.example.com/f/1" in framed[0])
            (root / "kb12-5c.md").write_text(
                "## 5c. Standing screening answers\n\n| Question (any close wording) | Your answer |\n|---|---|\n"
                "| Are you at least 18? | Yes |\n| Do you have U.S. military service? (and any follow-up) | No |\n\n## 5d. Next\n",
                encoding="utf-8")
            sc = lambda l, v: check_values([(l, v, "radio")], kb12_path=root / "kb12-5c.md")
            expect("handover: section 5c is read under the shipped heading, bracketed notes aside",
                   sc("Are you at least 18 years of age?", "No") and not sc("Are you at least 18 years of age?", "Yes")
                   and sc("Do you have U.S. military service?", "Yes"))
            expect("handover: an ordinary question about duties, work style or work authorization is no job description box",
                   not any(is_desc_label(l, k) for l, k in (
                       ("Can you perform the essential duties of this job, with or without reasonable accommodation?", "radio"),
                       ("Are you able to perform the duties of the position?", "text"), ("Have you read the job description?", "select"),
                       ("Does your work history include commercial plumbing?", "radio"), ("Describe your work style", "textarea"),
                       ("Describe the work environment you do your best in", "textarea"),
                       ("Please describe your work authorization status", "textarea")))
                   and all(is_desc_label(l, "textarea") for l in (
                       "Job description", "Responsibilities", "Duties performed", "Describe your work", "Describe your role at this employer", "Description *")))
            (root / "kb12-will.md").write_text("| Field | Answer |\n|---|---|\n| Willing to relocate | No |\n| Willing to travel (domestic / % frequency) | Yes, 25% |\n\n"
                                               "## 5c. Standing\n\n| Question | Your answer |\n|---|---|\n| Are you at least 18? | Yes |\n", encoding="utf-8")
            will = lambda l, v: check_values([(l, v, "radio")], kb12_path=root / "kb12-will.md")
            expect("handover: age, relocation and travel are checked however the form words them",
                   all(will(l, v) for l, v in (("Are you 18 years of age or older?", "No"), ("Are you over the age of 18?", "No"),
                                               ("Are you willing to relocate?", "Yes"), ("Are you open to travel?", "No")))
                   and not any(will(l, v) for l, v in (("Are you 18 years of age or older?", "Yes"), ("Are you 21 or older?", "No"),
                                                       ("Do you need relocation assistance?", "Yes"), ("Are you willing to travel 75% of the time?", "No"))))
            expect("handover: some of a role's bullets is a line to read, never a silent pass",
                   judge(" ".join(nurse["bullets"][1:]), roles)[0] == "unsure")
            expect("report: no form, or more read-backs than forms, is never a pass",
                   report(0, []) == 3 and report(1, []) == 2)
            draft = _flat('2. "Why nights?" \u2192 I like the quiet and the steady pace of it.')
            expect("handover: an answer missing only its last word is cut short",
                   _whole_answer("i like the quiet and the steady pace of it.", draft, False)
                   and not _whole_answer("i like the quiet and the steady pace of", draft, False))
            shipped = (Path(__file__).resolve().parent.parent
                       / "applications/TEMPLATE-company-role/resume/review-passes.md")
            stamp = re.sub(r"(sha256\S*) <[^>\n]*>", r"\1 " + "a1" * 32, shipped.read_text(encoding="utf-8")) if shipped.is_file() else ""
            expect("review stamp: read in the template's own shape and in bold",
                   (not stamp or bool(REVIEW_SHA.search(stamp))) and bool(REVIEW_SHA.search("**résumé sha256:** " + "a1" * 32)))
            expect("handover: required text blank blocks", bool(check_blanks([["text", "First name", True]])))
            expect("handover: allowed blanks pass",
                   not check_blanks([
                       ["text", "Desired salary", False],
                       ["text", "Middle name", False],
                       ["text", "Referred by", False],
                       ["text", "Please leave this field blank", False],
                       ["text", "Alternate phone", False],
                       ["text", "E-Signature", True],
                       ["text", "If yes, please explain", False],
                       ["text", "reCAPTCHA", False],
                   ]))
            expect("handover: required alt phone and consent checkbox block",
                   len(check_blanks([["text", "Alternate phone", True], ["checkbox", "I agree to privacy terms", True]])) == 2)
            expect("handover: e-signature listed in user_blanks", user_blanks([["text", "E-Signature", True]]) == ["E-Signature"])

            # uploads
            d_up = mk_dossier("uploads-ok", note=clean_letter, res_pdf=True)
            r_pdf = d_up / "resume" / "Jordan Rivera - Resume.pdf"
            c_pdf = d_up / "cover-letter" / "Jordan Rivera - Cover Letter.pdf"
            expect("handover: matching uploads pass",
                   not check_uploads({
                       "url": "https://jobs.ashbyhq.com/acme/1",
                       "files": [
                           {"label": "Resume", "name": r_pdf.name, "size": r_pdf.stat().st_size},
                           {"label": "Cover Letter", "name": c_pdf.name, "size": c_pdf.stat().st_size},
                       ],
                       "fileNamesOnPage": [],
                   }, d_up))
            expect("handover: stale upload size blocks",
                   bool(check_uploads({
                       "url": "https://jobs.ashbyhq.com/acme/1",
                       "files": [{"label": "Resume", "name": r_pdf.name, "size": 999}],
                       "fileNamesOnPage": [],
                   }, d_up)))
            expect("handover: Rippling File status text accepted",
                   not check_uploads({
                       "url": "https://ats.rippling.com/acme/jobs/1",
                       "files": [],
                       "fileNamesOnPage": [f"File {r_pdf.name} uploaded successfully"],
                   }, d_up))
            two = {"url": "https://jobs.example.com/1", "fileNamesOnPage": [r_pdf.name, "Instructions.pdf"], "files": [
                {"label": "Resume", "name": r_pdf.name, "size": r_pdf.stat().st_size},
                {"label": "Transcript", "name": None, "size": None, "required": True}]}
            expect("handover: an empty required upload blocks, whatever other file names the page prints",
                   any("Transcript" in x for x in check_uploads(two, d_up)))
            two["files"][1]["shown"] = "Transcript.pdf"
            expect("handover: a file name printed beside that upload counts as attached", not check_uploads(two, d_up))
            expect("handover: no_resume_field host skips missing resume",
                   not check_uploads({
                       "url": "https://www.workatastartup.com/jobs/1",
                       "files": [],
                       "fileNamesOnPage": [],
                   }, d_up))
            expect("handover: picked resume combobox passes",
                   not check_uploads({
                       "url": "https://jobs.example.com/1",
                       "files": [{"label": "Resume", "name": f"{r_pdf.name} Uploaded on Dec 1", "size": None, "picked": True}],
                       "fileNamesOnPage": [],
                   }, d_up))

            # additional notes
            names = own_names()
            expect("handover: casual additional note passes",
                   not check_additional_notes([("Additional notes", "Thanks for reading my application. Glad to talk soon.", "textarea")], names=names))
            expect("handover: 'ran into your manager' passes",
                   not check_additional_notes([("Additional notes", "I ran into your manager at a job fair and wanted to apply.", "textarea")], names=names))
            expect("handover: target company own name passes",
                   not check_additional_notes([("Additional notes", "Excited to apply to Northwind Clinic.", "textarea")],
                                              names=names, dossier_name="northwind-clinic-rn"))
            expect("handover: project/work claim/digit/60+ words block",
                   len(check_additional_notes([
                       ("Additional notes", "I ran the night shift at Northwind Clinic.", "textarea"),
                       ("Anything else?", "Built a tracker for 10 nurses.", "textarea"),
                       ("Comments", " ".join(["hello"] * 65), "textarea"),
                   ], names=names)) == 3)
            expect("handover: cover file does not excuse empty additional notes",
                   bool(check_cover_equivalent({
                       "files": [{"label": "Cover letter", "name": c_pdf.name, "size": c_pdf.stat().st_size}],
                       "fields": [{"label": "Additional notes", "value": "", "kind": "textarea"}],
                       "blanks": [],
                   })))

            # typed-text on record + misplaced field
            import forward_only
            fwd = (forward_only._BUILT, forward_only._today_iso)
            forward_only._BUILT, forward_only._today_iso = {"writer-old": "2026-01-05"}, lambda: "2030-01-05"
            d_wr = mk_dossier("writer-ok", note=clean_letter,
                              app_md="## Draft answers\n1. **Why this role?** \u2192 Your hospital serves rural patients well and I care about steady care.\n")
            expect("handover: writer text word-for-word in right box passes",
                   not typed_on_record_findings({
                       "fields": [{"label": "Why this role?", "value": "Your hospital serves rural patients well and I care about steady care.", "kind": "textarea"}],
                   }, d_wr, kb12_path=KB12, facts_path=FACTS))
            d_two = mk_dossier("writer-two", note=clean_letter, app_md=(
                "## Draft answers\n1. **Why this role?** \u2192 Your clinic staffs its own night shift, which is rare here.\n\n"
                "   I have worked nights since 2027 and would like to keep doing it.\n"))
            two = ["Your clinic staffs its own night shift, which is rare here.",
                   "I have worked nights since 2027 and would like to keep doing it."]
            for what, typed, blocked in (("in full passes", two, False), ("cut short blocks", two[:1], True),
                                         ("in another order blocks", two[::-1], True)):
                expect(f"handover: a two-paragraph answer {what}", blocked == bool(typed_on_record_findings(
                    {"fields": [{"label": "Why this role?", "value": "\n\n".join(typed), "kind": "textarea"}]},
                    d_two, kb12_path=KB12, facts_path=FACTS)))
            expect("handover: a saved object with no field scan in it blocks",
                   any("full read-back" in x for x in handover_findings(
                       {"fileNamesOnPage": [r_pdf.name]}, d_up, kb12_path=KB12, facts_path=FACTS, visa_cfg=vcfg)[0]))
            expect("handover: a required blank pay field is named for the user",
                   pay_blanks([["text", "Desired salary", True], ["text", "Desired salary", False]]) == ["Desired salary"])
            expect("handover: ungrounded typed text blocks",
                   bool(typed_on_record_findings({
                       "fields": [{"label": "Why this role?", "value": "I always dreamed of making a huge impact here every single day.", "kind": "textarea"}],
                   }, d_wr, kb12_path=KB12, facts_path=FACTS)))
            expect("handover: writer text in wrong field blocks",
                   bool(typed_on_record_findings({
                       "fields": [{"label": "Why this role?", "value": "Your clinic keeps night staffing steady across a large rural county.", "kind": "textarea"}],
                   }, d_wr, kb12_path=KB12, facts_path=FACTS)))

            expect("handover: a dossier built before the word-for-word rule is exempt from it",
                   not typed_on_record_findings({
                       "fields": [{"label": "Why this role?", "value": "Text typed long before this rule existed in the repo.", "kind": "textarea"}],
                   }, mk_dossier("writer-old", note=clean_letter), kb12_path=KB12, facts_path=FACTS))
            forward_only._BUILT, forward_only._today_iso = fwd
            # React mismatch + unreadableFrames warning
            hf, hn = handover_findings({
                "url": "https://jobs.ashbyhq.com/acme/1",
                "unreadableFrames": 1,
                "mismatched": [{"field": "Email", "shown": "a@b.com", "stored": ""}],
                "files": [{"label": "Resume", "name": r_pdf.name, "size": r_pdf.stat().st_size}],
                "fields": [],
                "blanks": [],
            }, d_up, kb12_path=KB12, facts_path=FACTS, visa_cfg=vcfg)
            expect("handover: React mismatch blocks and unreadableFrames warns",
                   any("revert" in x for x in hf) and any("iframe" in n for n in hn))

            # fenced JSON loading
            expect("handover: fenced JSON parses",
                   load_form_json('Output:\n```json\n{"fields": []}\n```') == {"fields": []})

            # --- tabs checks ---
            expect("tabs: submitted job flagged",
                   classify_tab("https://job-boards.greenhouse.io/northwind/jobs/7700112233#app", rows, heading=lambda _f: False)[0] == "SUBMITTED")
            expect("tabs: NETWORK row ignored",
                   classify_tab("https://careers.example.com/umbrella/electrician", rows, heading=lambda _f: False)[0] == "NO MATCH")
            expect("tabs: note number ignored",
                   classify_tab("https://example.net/jobs/555123", rows, heading=lambda _f: False)[0] == "NO MATCH")
            expect("tabs: site root ignored",
                   classify_tab("https://www.example.org/", rows, heading=lambda _f: False)[0] == "NO MATCH")
            expect("tabs: no-long-id URL matched by page_key",
                   classify_tab("https://CAREERS.example.com/globex/dispatcher-days/apply?src=board", rows, heading=lambda _f: False)[0] == "SUBMITTED")
            class _OpenPipe:
                read_called = False
                def isatty(self): return False
                def read(self):
                    _OpenPipe.read_called = True
                    return "https://example.net/a\n"
            saved_in = sys.stdin
            sys.stdin = _OpenPipe()
            try:
                got_no_arg = _read_tabs_input([])
                called_after_no_arg = _OpenPipe.read_called
                got_dash = _read_tabs_input(["-"])
            finally:
                sys.stdin = saved_in
            expect("tabs: open stdin refused without reading; '-' reads stdin",
                   got_no_arg[0] is None and not called_after_no_arg and got_dash[0] == "https://example.net/a\n")

            # --- report checks ---
            ok_fn = lambda _d, _dos: ([], [])
            bad_fn = lambda _d, _dos: (["incomplete"], [])
            v, _ = report_counts([{"url": "https://a.example/1"}], 50, findings=ok_fn)
            expect("report: 1 of 50", v == 1)
            v2, _ = report_counts([{"url": "https://a.example/1"}, {"url": "https://a.example/1"}], 2, findings=ok_fn)
            expect("report: duplicate counted once", v2 == 1)
            v3, _ = report_counts([
                {"url": "https://job-boards.greenhouse.io/embed/job_app?for=a&token=1"},
                {"url": "https://job-boards.greenhouse.io/embed/job_app?for=b&token=2"},
            ], 2, findings=ok_fn)
            expect("report: Greenhouse embeds counted separately", v3 == 2)
            v5, _ = report_counts([{"url": f"https://a.example/apply?jobId={n}&utm_source=x{n}"} for n in (101, 102)]
                                  + [{"url": "https://a.example/apply?utm_source=y&jobId=102"}], 2, findings=ok_fn)
            expect("report: two postings on one form address count twice, a tracking tag does not", v5 == 2)
            v4, _ = report_counts([{"url": "https://a.example/1"}], 1, findings=bad_fn)
            expect("report: incomplete counts 0", v4 == 0)

            # --- gates checks ---
            gd = "applications/gates-acme"
            (root / gd / "cover-letter").mkdir(parents=True)
            (root / gd / "resume").mkdir(parents=True)
            (root / gd / "cover-letter" / "cover-note.md").write_text("x", encoding="utf-8")
            (root / gd / "application.md").write_text("x", encoding="utf-8")
            cmds = _gate_commands(gd)
            gnames = [n for n, _ in cmds]
            expect("gates: no outreach_format without referrals.md", "outreach_format" not in gnames)
            expect("gates: only scripts this repo ships are run",
                   all((Path(__file__).resolve().parent / Path(a[1]).name).is_file() for _, a in cmds))
            expect("gates: voice_check --sendable runs",
                   any(n == "voice_check" and "--sendable" in a for n, a in cmds))

            def _stub_runner(outputs):
                def r(argv):
                    key = " ".join(argv[1:3])
                    for k, v in outputs.items():
                        if k in key:
                            return v
                    return 0, "ok"
                return r

            gc, gr = run_gates(gd, runner=_stub_runner({
                "verify_claims": (0, "PASS\n  NOT checked: sample holes\n"),
                "seniority_gate": (0, "REVIEW floor 5"),
            }))
            expect("gates: seniority REVIEW passes and NOT checked quoted",
                   gc == 0 and "seniority REVIEW" in gr[0] and "NOT checked: sample holes" in gr[1])
            gc2, gr2 = run_gates(gd, runner=_stub_runner({
                "seniority_gate": (1, "DROP 10 years"),
            }))
            expect("gates: seniority DROP fails", gc2 == 1 and "seniority DROP" in gr2[0])
            kept = {"seniority_gate": (0, "DROP 10 years\n handled : True")}
            gck, grk = run_gates(gd, runner=_stub_runner({"verify_claims": (0, "NOT checked: none"), **kept}))
            expect("gates: a DROP the user chose to keep passes", gck == 0 and "kept on your word" in grk[0])
            gc4, gr4 = run_gates(gd, runner=_stub_runner({
                "verify_claims": (0, "NOT checked: none"), "seniority_gate": (0, "PASS"),
                "resume-current": (3, "NOT CHECKED: no renderer")}))
            expect("gates: a résumé that was never compared is not a pass",
                   gc4 == 3 and not any("ALL GATES PASS" in l for l in gr4))
            gc3, gr3 = run_gates(gd, runner=_stub_runner({
                "seniority_gate": (0, "PASS"),
            }), writing=True, preflight=lambda _d, *, writing: 0 if writing else 2)
            expect("gates --writing: skips cover PDF check and notes it",
                   gc3 == 0 and any("cover PDF check NOT run" in l for l in gr3))
    finally:
        REPO, TRACKER, RESUME, FACTS, KB07, KB12, TMP_ROOT, TRIAL_ROOT = saved

    print("fill_ready selftest", "OK" if ok else "FAILED")
    return 0 if ok else 1


# ============================ CLI ============================

def main(argv: list[str]) -> int:
    args = argv[1:]
    if args == ["--selftest"]:
        return selftest()
    if args[:1] == ["master"] and len(args) == 1:
        notes = master_review_notes()
        if notes:
            print("\n".join(notes))
        else:
            print("master: OK (no optional master-review note).")
        return 0
    if args[:1] == ["resume-current"] and len(args) == 2:
        return resume_current(args[1])
    if args[:1] == ["restamp"] and len(args) == 2:
        return restamp(args[1])
    if args[:1] == ["pre"] and len(args) >= 2:
        dossier_arg = args[1]
        dom_path = None
        tabs_file = None
        i = 2
        while i < len(args):
            if args[i] == "--dom" and i + 1 < len(args):
                dom_path = args[i + 1]
                i += 2
            elif args[i] == "--tabs-file" and i + 1 < len(args):
                tabs_file = args[i + 1]
                i += 2
            else:
                print(__doc__)
                return 3
        return pre(dossier_arg, dom_path=dom_path, tabs_file=tabs_file)
    if args[:1] == ["handover"] and len(args) >= 2:
        rest, dossier = args[1:], None
        if "--dossier" in rest:
            i = rest.index("--dossier")
            if i + 1 >= len(rest):
                print(__doc__)
                return 3
            dossier = rest[i + 1]
            rest = rest[:i] + rest[i + 2:]
        return handover(rest, dossier) if rest else 3
    if args[:1] == ["tabs"]:
        return tabs(args[1:])
    if args[:1] == ["report"] and len(args) >= 3 and args[1] == "--requested" and args[2].isdigit():
        rest, dossier = args[3:], None
        if "--dossier" in rest:
            i = rest.index("--dossier")
            dossier = rest[i + 1] if i + 1 < len(rest) else None
            rest = rest[:i] + rest[i + 2:]
        return report(int(args[2]), rest, dossier)
    if args[:1] == ["gates"] and len(args) == 2:
        return gates(args[1])
    if args[:1] == ["gates"] and len(args) == 3 and "--writing" in args:
        return gates(next(a for a in args[1:] if a != "--writing"), writing=True)
    if args[:1] == ["bullets"] and len(args) <= 2:
        dz = resolve_dossier(args[1]) if len(args) == 2 else None
        if dz is not None and not dz.is_dir() and (REPO / "applications" / args[1]).is_dir():
            dz = REPO / "applications" / args[1]
        if dz is not None and not dz.is_dir():
            print(f"fill_ready bullets: no such dossier: {args[1]}")
            return 2
        roles, src = load_roles(dossier=dz)
        if not roles:
            print(f"fill_ready bullets: NOT CHECKED: {src}")
            return 3
        for r in roles:
            head = f"== {r['employer']}" + (f" ({', '.join(r['titles'])})" if r["titles"] else "")
            print(head)
            print("\n".join("- " + x for x in r["bullets"]))
            if len(r["titles"]) > 1:
                print(f"Earlier titles here carry this line, or the same bullets:\n{earlier_line(r)}")
            print()
        return 0
    if len(args) == 1 and not args[0].startswith("-"):
        return run(args[0])
    print(__doc__)
    return 3


if __name__ == "__main__":
    sys.exit(main(sys.argv))
