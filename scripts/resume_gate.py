#!/usr/bin/env python3
"""resume_gate.py: a rendered résumé is ONE page, and it FILLS that page.

WHY THIS EXISTS
Empty space on a one-page résumé is not restraint. It's unused evidence, and the failure mode
that motivated this gate was a résumé that dropped the current employer entirely, listing it only
as a line inside a projects section, so its Experience section read as though the person hadn't
worked in years. Nothing mechanical caught that until this gate existed.

WHAT THIS CHECKS
  1. PAGES == 1.  A second page is a hard fail.
  2. FILL >= 88%. The last line of text must reach at least 88% of the page height. A near-miss
     (within a few points of the floor) is an ADVISORY. Further below the floor is an OPEN ITEM,
     not a failure: a short résumé is often simply true, and the fix is never padding. The user
     decides (add real material, adjust the layout, or record the short page as accepted in the
     canonical-facts block with an `accept: short-page` line). See resume/README.md, the owner.
  3. EVERY EMPLOYMENT ENTRY AND TITLE IS PRESENT. Every entry in the ```resume-employment```
     block of knowledge-base/00-facts.md §9 must appear on the page beside its own start date
     with its exact canonical title, and the CURRENT one must sit beside a still-open date range
     rather than only as a project credit.

     Detection is by date proximity, never by section order: résumé variants order their
     sections differently and an order-based check produces false positives when Education
     happens to sit above Experience in a particular layout.

  4. OPTIONAL FORMAT CHECKS (scripts/config.py): first-person bullets (RESUME_ALLOW_FIRST_PERSON,
     default True) and tagline under title (RESUME_ALLOW_TAGLINE, default True).

  5. TAILORING TRACE, on a dossier's resume/resume.html only. Fixed sections, order,
     header, employer headings, titles, dates, Education, Certifications equal the master; no role
     drops all bullets or loses a bullet without a recorded card-rule row; every changed line
     traces to a real F- ID in 00-facts.md or a path under knowledge-base/ or projects/ with
     matching numbers; skills come from the real set (master + F-SKILLS/F-TOOLS + JD asks) and
     none is on *never:*; optional locked-line: entries stay word for word.

WHAT THIS DOES NOT CHECK
Whether the content is TRUE (canon.py and verify_claims.py own that), whether it is well written,
or whether it is tailored to the target. It measures shape and structural/trace omissions.

    python3 scripts/resume_gate.py                      # every résumé PDF in the repo
    python3 scripts/resume_gate.py <path-or-dossier>    # one file or one dossier
    python3 scripts/resume_gate.py --no-cache           # re-check every PDF (bypass cache)
    python3 scripts/resume_gate.py --selftest           # self-contained, no real résumé required

EXIT CODES
  0  every résumé passes (advisories may be printed; they are not failures)
  1  a hard failure: two pages, a missing employer, a retired claim, a wrong canonical fact
  2  no résumé found to check
  3  no hard failure, but at least one OPEN ITEM (a page well short of full) waits on the user
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

if __name__ == "__main__" and "--selftest" in sys.argv:  # a throwaway copy that holds none of your files
    import voice_check
    voice_check.selftest_in_sandbox(__file__)

REPO = Path(__file__).resolve().parent.parent

MIN_FILL = 88.0          # percent of page height the last line of text must reach
# A near-miss of the fill floor, roughly a single line short of it, is treated as an ADVISORY
# rather than a hard failure: the résumé is honestly complete and one page, and closing the last
# bit of blank space is a content decision (a genuine extra bullet, or a layout tweak), not
# something a mechanical gate should force by itself. A gate that hard-fails a one-line near-miss
# trains people to stop reading it. Further below the floor is an OPEN ITEM (exit 3): the page may
# be short because the real history is short, and the only honest fixes are real material, a
# layout change, or the user's recorded acceptance. A dropped job is caught by the employment
# rule directly, so under-fill no longer has to stand in for it as a hard failure.
FILL_ADVISORY_MARGIN = 6.0   # within this many points of the floor is advisory; more is an open item
MAX_PAGES = 1

# "Listed as employment" is detected by PROXIMITY TO A CURRENT DATE RANGE, not by section order:
# a cut-at-the-next-heading approach false-positives whenever Education happens to sit above
# Experience in a given layout. A date range's position doesn't move with the layout.
PRESENT = re.compile(r"\bPresent\b", re.I)
# A hyphen, an en dash or an em dash, written as escapes so no dash character sits in this file.
_DASHES = "[-\u2013\u2014]"


@dataclass
class Finding:
    path: str
    problems: list[str]                                   # hard: the gate fails (exit 1)
    advisories: list[str] = field(default_factory=list)   # soft: reported, but the gate passes
    open_items: list[str] = field(default_factory=list)   # the user decides (exit 3 if no hard fail)

    def is_fail(self) -> bool:
        return bool(self.problems)


def _parse_required_employment(text: str) -> list[tuple[str, str, bool]]:
    """Parse [(employer, start_date, is_current), ...] out of a WORK EXPERIENCE section's text.

    Two line shapes are accepted, because the shipped template writes one and older files the other:
      `**Employer, Title** (Mon YYYY - Present)`     the shape knowledge-base/07 ships with
      `**Employer - Title** - Mon YYYY - Present`    the older shape, still read
      `**Employer** (Mon YYYY - Present)`            several titles at one employer; plain title
                                                     lines follow it and are not read here
    In the comma shape the employer is the text before the first comma; in the dash shape it is
    the text before the first spaced dash. Only top-level bold lines count; a blockquote or bullet
    line doesn't, which is what keeps a footnote about a *retired* employer claim from being read
    back in as a live requirement.
    """
    m = re.search(r"^###\s+WORK EXPERIENCE\s*$(.*?)(?=^###\s|\Z)", text, re.M | re.S)
    if not m:
        return []
    out: list[tuple[str, str, bool]] = []
    for line in m.group(1).splitlines():
        e = re.match(r"^\*\*([^*]+?)\*\*\s*(?:" + _DASHES + r"\s*(.+)|\((.+)\)\s*)$", line.strip())
        if not e:
            continue
        head, dates = e.group(1), (e.group(2) or e.group(3) or "")
        parts = re.split(r"\s+" + _DASHES + r"\s+", head)
        employer = parts[0] if len(parts) > 1 else head.split(",")[0]
        employer = re.sub(r"\s*\([^)]*\)\s*$", "", employer).strip().rstrip(".")
        start = re.match(r"\s*([A-Z][a-z]{2})[a-z]*\.?\s+(\d{4})", dates)
        if employer and start:
            out.append((employer, f"{start.group(1)} {start.group(2)}", bool(PRESENT.search(dates))))
    return out


FACTS = REPO / "knowledge-base" / "00-facts.md"
FACTS_REL = "knowledge-base/00-facts.md"

_EMP_FENCE = re.compile(r"(?m)^[ \t]*```resume-employment[ \t]*\n(.*?)^[ \t]*```", re.S)
_CF_FENCE = re.compile(r"(?m)^[ \t]*```canonical-facts[ \t]*\n(.*?)^[ \t]*```", re.S)

FIRST_PERSON = re.compile(
    r"(?:^|(?<=[\s\u203a\u2022;:.(]))(?:I(?:'ve|'d|'m|\u2019ve|\u2019d|\u2019m)?\s+[a-z]+|We\s+[a-z]+"
    r"|[Mm]y\s+(?:team|master|capstone|role|work|first|own))\b")
_INFLATED = re.compile(r"(?:\b(?:Senior|Sr|Lead|Principal|Staff|Head|Chief|Founding)\.?\s*)$", re.I)


def _facts_text() -> str:
    try:
        return FACTS.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _config_flag(name: str, default: bool) -> bool:
    try:
        import config as _cfg
        return bool(getattr(_cfg, name, default))
    except Exception:
        return default


def _dossier_of(path) -> Path | None:
    try:
        import forward_only as _fo
        return _fo.dossier_of(path)
    except Exception:
        pass
    if not path:
        return None
    try:
        rel = Path(path).resolve().relative_to(REPO.resolve())
        if len(rel.parts) >= 2 and rel.parts[0] == "applications":
            return REPO / "applications" / rel.parts[1]
    except (ValueError, OSError):
        pass
    return None


def _forward_exempt(dossier: Path | None, rule: str) -> str:
    if dossier is None:
        return ""
    try:
        import forward_only as _fo
        return _fo.exempt(dossier, rule) or ""
    except Exception:
        return ""


def sent_exempt(path) -> str:
    """Why a résumé is a record of what was already sent ('' = outbound)."""
    d = _dossier_of(path)
    if d is None:
        return ""
    app = d / "application.md"
    if app.is_file() and re.search(r"(?m)^## SUBMITTED", app.read_text(encoding="utf-8", errors="replace")):
        return "submitted (## SUBMITTED in application.md)"
    try:
        import fill_ready as _fr
        rows = _fr.tracker_rows(_fr.TRACKER.read_text(encoding="utf-8")) if _fr.TRACKER.is_file() else []
        dead = set(_fr.SUBMITTED_STATES) | {"passed", "withdrawn"}
        for r in rows:
            if r["folder"] == d.name and r["status"] in dead:
                return f"tracker status {r['status']}"
    except Exception:
        pass
    return ""


# `none` alone on a line of the block: the user confirmed there is no work history to list yet.
NO_EMPLOYMENT = re.compile(r"(?mi)^[ \t]*none[ \t]*$")


def parse_employment(text: str) -> list[tuple[str, str, bool]]:
    """Parse an anchored ```resume-employment``` block:
    `employer | title | Mon YYYY - Mon YYYY` (one row per résumé entry; '#' lines are comments).
    Returns [(employer, start_date, is_current), ...]."""
    m = _EMP_FENCE.search(text or "")
    if not m:
        return []
    out: list[tuple[str, str, bool]] = []
    for line in m.group(1).splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [x.strip() for x in line.split("|")]
        if len(parts) != 3 or not parts[0] or not parts[1]:
            continue
        start = re.match(r"([A-Z][a-z]{2})\s+(\d{4})\s*" + _DASHES, parts[2])
        if start:
            out.append((parts[0], f"{start.group(1)} {start.group(2)}", bool(PRESENT.search(parts[2]))))
    return out


def parse_titles(text: str) -> dict[tuple[str, str], str]:
    """{(employer, start_date): title} from the anchored ```resume-employment``` block."""
    m = _EMP_FENCE.search(text or "")
    out: dict[tuple[str, str], str] = {}
    for line in (m.group(1).splitlines() if m else []):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [x.strip() for x in line.split("|")]
        if len(parts) != 3 or not parts[0] or not parts[1]:
            continue
        start = re.match(r"([A-Z][a-z]{2})\s+(\d{4})\s*" + _DASHES, parts[2])
        if start:
            out[(parts[0], f"{start.group(1)} {start.group(2)}")] = parts[1]
    return out


def title_ok(block: str, title: str) -> bool:
    """The canonical title sits in this employment block word for word, with no added seniority
    prefix right before it (whitespace-tolerant so PDF line wraps still match)."""
    flat = re.sub(r"\s+", " ", block)
    pat = re.compile(r"(?<![\w.])" + re.escape(re.sub(r"\s+", " ", title)).replace(r"\ ", r"\s+")
                     + r"(?![\w])", re.I)
    return any(not _INFLATED.search(flat[max(0, m.start() - 12):m.start()]) for m in pat.finditer(flat))


def _parse_canonical_facts(text: str) -> dict:
    """Parse {"never": [...], "number": [...], "exact": [...], "accept": [...], "locked-line": [...]}
    out of an anchored ```canonical-facts``` block, plus "found": whether the block exists."""
    out: dict = {"never": [], "number": [], "exact": [], "accept": [], "locked-line": [], "found": False}
    m = _CF_FENCE.search(text or "")
    if not m:
        return out
    out["found"] = True
    for line in m.group(1).splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        kind, _, rest = line.partition(":")
        kind = kind.strip()
        if kind not in ("never", "number", "exact", "accept", "locked-line"):
            continue
        parts = [x.strip() for x in rest.split("|")]
        key = parts[0] if parts else ""
        val = parts[1] if len(parts) > 1 else ""
        if key:
            out[kind].append((key, val))
    return out


def required_employment() -> list[tuple[str, str, bool]]:
    """Read required employment entries from knowledge-base/00-facts.md §9."""
    return parse_employment(_facts_text())


def required_titles() -> dict[tuple[str, str], str]:
    """Read required job titles from knowledge-base/00-facts.md §9."""
    return parse_titles(_facts_text())


def canonical_facts() -> dict:
    """Read canonical facts from knowledge-base/00-facts.md §9."""
    return _parse_canonical_facts(_facts_text())


def format_problems(text: str, path=None, facts: dict | None = None,
                    allow_first_person: bool | None = None,
                    allow_tagline: bool | None = None,
                    role_spans: list[tuple[str, str, str, str]] | None = None) -> list[str]:
    """Optional résumé format checks controlled by scripts/config.py:
    - RESUME_ALLOW_FIRST_PERSON (default True): when False, flag "I"/"we"/"my" bullets.
    - RESUME_ALLOW_TAGLINE (default True): when False, flag a line between title and contact.
    - role_spans: optional [(employer, title, company_start, role_start)] to catch a role whose
      later title is dated from the company's earlier start date."""
    flat = re.sub(r"\s+", " ", text or "")
    out: list[str] = []
    d = _dossier_of(path)
    old = bool(d and _forward_exempt(d, "page-format"))
    if allow_first_person is None:
        allow_first_person = _config_flag("RESUME_ALLOW_FIRST_PERSON", True)
    if allow_tagline is None:
        allow_tagline = _config_flag("RESUME_ALLOW_TAGLINE", True)

    if not old and not allow_first_person:
        hits = [m.group(0) for m in FIRST_PERSON.finditer(flat)]
        if hits:
            out.append(
                f"first-person bullets ({len(hits)}: \"{hits[0]}\" ...). "
                f"RESUME_ALLOW_FIRST_PERSON is False in scripts/config.py: start bullets with a plain verb.")

    if not old and not allow_tagline:
        lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()][:6]
        if facts is None:
            facts = canonical_facts()
        title_val = dict(facts.get("exact", [])).get("title", "")
        if title_val and not _PLACEHOLDER.match(title_val):
            t_at = next((i for i, ln in enumerate(lines)
                         if ln.lower() == title_val.lower()), None)
        else:
            t_at = 1 if len(lines) >= 3 else None
        c_at = next((i for i, ln in enumerate(lines) if "@" in ln), None)
        if t_at is not None and c_at is not None and c_at - t_at > 1:
            out.append(
                f"a tagline under the title (\"{lines[t_at + 1][:70]}\"). "
                f"RESUME_ALLOW_TAGLINE is False in scripts/config.py: remove the tagline line.")

    for emp, rtitle, co_start, role_start in (role_spans or []):
        if co_start.lower() == role_start.lower():
            continue
        pat = re.compile(re.escape(rtitle) + r"\W{0,8}" + _loose(co_start), re.I)
        if emp.lower() in flat.lower() and pat.search(flat):
            out.append(
                f"{rtitle} at {emp} is dated from {co_start}; that title started {role_start}.")
    return out


_PLACEHOLDER = re.compile(r"^\[.*\]$")


def accepted_short_floor(facts: dict) -> float | None:
    """The lowest page fill the user has recorded as acceptable, from a canonical-facts line
    `accept: short-page | <percent> | <why>`. None when no such decision is recorded."""
    for key, val in facts.get("accept", []):
        if key.lower() == "short-page":
            m = re.match(r"\s*(\d+(?:\.\d+)?)\s*%?\s*$", val or "")
            if m:
                return float(m.group(1))
    return None


def _loose(token: str) -> str:
    """A regex for `token` that tolerates true spellings of the same fact.

    "2315" (no thousands comma), "November 2018" (month spelled out), and "Nov 2018 - Current" are
    all the same fact as "2,315" / "Nov 2018" / "Nov 2018 - Present". A gate that fails honest
    copy trains people to ignore it, which costs more than the defect it was meant to catch.
    """
    MONTHS = {"Jan": "Jan(?:uary)?", "Feb": "Feb(?:ruary)?", "Mar": "Mar(?:ch)?",
              "Apr": "Apr(?:il)?", "May": "May", "Jun": "Jun(?:e)?", "Jul": "Jul(?:y)?",
              "Aug": "Aug(?:ust)?", "Sep": "Sep(?:t(?:ember)?)?", "Oct": "Oct(?:ober)?",
              "Nov": "Nov(?:ember)?", "Dec": "Dec(?:ember)?"}
    m = re.match(r"^([A-Z][a-z]{2})\s+(\d{4})$", token)
    if m and m.group(1) in MONTHS:
        return rf"\b{MONTHS[m.group(1)]}\.?\s+{m.group(2)}\b"
    if token.lower() == "present":
        return r"\b(?:Present|Current|Now|Ongoing)\b"
    if re.fullmatch(r"[\d,]+", token):                      # 2,315 == 2315
        return r"\b" + re.escape(token).replace(",", "[,\\s]?") + r"\b"
    return re.escape(token).replace(r"\ ", r"\s+")


# A bare domain in any top-level domain (.org, .net, .edu, .nyc, ...), never a fixed short list.
# (?<![\w.@-]) keeps the DOMAIN half of an email ("example.com" in "you@example.com") from counting
# as a portfolio, and the trailing lookahead keeps the LOCAL half ("sam.lee" in
# "sam.lee@acme.example") out too. The suffix must be written in lowercase (a domain on a page almost always is),
# so "ASP.NET" or a sentence glued to the next one ("system.Led") is not read as a domain, and a
# short list of file and code suffixes ("Node.js", "notes.pdf") is never one either.
_NOT_A_TLD = ("js", "ts", "jsx", "tsx", "py", "rb", "md", "pdf", "htm", "html", "css", "json",
              "yaml", "yml", "txt", "doc", "docx", "xls", "xlsx", "csv", "png", "jpg", "jpeg",
              "gif", "svg", "exe", "sh")
_PORTFOLIO_SHAPE = re.compile(
    r"(?<![\w.@-])[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.(?!(?:" + "|".join(_NOT_A_TLD) + r")\b)"
    r"[a-z]{2,24}\b(?!/)(?![\w.+-]*@)")


def _portfolio_candidates(flat: str) -> list[str]:
    """Every bare domain on the page that could be a portfolio (emails and LinkedIn excluded)."""
    return [m.group(0) for m in _PORTFOLIO_SHAPE.finditer(flat)
            if "@" not in m.group(0) and "linkedin" not in m.group(0).lower()]


def _near(flat: str, employer: str, token: str, span: int = 200) -> bool:
    """Does `token` sit within `span` characters of an occurrence of `employer`?"""
    pat = re.compile(_loose(token), re.I)
    for h in re.finditer(re.escape(employer), flat, re.I):
        if pat.search(flat[max(0, h.start() - span): h.end() + span]):
            return True
    return False


# A date on a line, in the shapes a résumé prints: a heading with one of these is not a title group.
_DATE_ON_LINE = re.compile(r"\b[A-Z][a-z]{2,8}\.?\s+\d{4}\b|\b(?:Present|Current)\b")
_BULLET_START = re.compile("^[\u203a\u2022\u00b7\u25aa*>-]")
_ROLE_ROW_WINDOW = 16      # lines after the heading: eight titles, each its title and its dates
_ROLE_ROW_MAX_CHARS = 110  # a longer line is body text, not a title row


def _in_role_rows(lines: list[str], emp: str, token: str, others: list[str]) -> bool:
    """Several titles at one employer print as a heading that carries no date, then a row per title.

    True when a line opens with `emp`, has no date of its own, and `token` sits in the title rows
    directly under it. The rows end at the first bullet, section heading, long line or other
    employer, so nothing further down the page can stand in for a deleted title.
    """
    wanted = re.compile(_loose(token), re.I)
    for i, line in enumerate(lines):
        head = line.strip()
        if not head.lower().startswith(emp.lower()) or _DATE_ON_LINE.search(head):
            continue
        for row in (x.strip() for x in lines[i + 1: i + 1 + _ROLE_ROW_WINDOW]):
            if (_BULLET_START.match(row) or len(row) > _ROLE_ROW_MAX_CHARS
                    or (row.isupper() and not re.search(r"\d", row))
                    or any(o.lower() in row.lower() for o in others)):
                break
            if row and wanted.search(row):
                return True
    return False


def measure(pdf: Path) -> tuple[int, float, str] | None:
    """(page_count, fill_percent, page1_text). None if the PDF cannot be read."""
    try:
        import fitz  # PyMuPDF
    except ImportError:
        return None
    try:
        with fitz.open(pdf) as doc:
            if doc.page_count == 0:
                return None
            page = doc[0]
            blocks = [b for b in page.get_text("blocks") if b[4].strip()]
            if not blocks:
                return doc.page_count, 0.0, ""
            tops = sorted(blocks, key=lambda b: b[1])
            body_bottom = tops[0][3]
            gap = 0.10 * page.rect.height
            for _, nxt in zip(tops, tops[1:]):
                if nxt[1] - body_bottom > gap:
                    break
                body_bottom = max(body_bottom, nxt[3])
            fill = 100.0 * body_bottom / page.rect.height
            return doc.page_count, fill, page.get_text()
    except Exception:
        return None


def check_pdf(pdf: Path, required: list | None = None, facts: dict | None = None,
              origin: Path | None = None, titles: dict | None = None) -> Finding | None:
    """Check one rendered PDF. `required`/`facts`/`titles` default to the real KB; pass explicit
    fixture values (as the selftest does) to check against something other than the real repo.
    `origin` threads the HTML source path so dossier exemptions know which dossier is checked."""
    m = measure(pdf)
    if m is None:
        return Finding(str(pdf), ["could not be read as a PDF (is PyMuPDF installed?)"])
    pages, fill, text = m
    problems: list[str] = []
    advisories: list[str] = []

    if pages > MAX_PAGES:
        problems.append(f"{pages} pages. A résumé is ONE page.")

    open_items: list[str] = []
    if facts is None:
        facts = canonical_facts()
    if fill < MIN_FILL:
        blank = round((100 - fill) / 100 * 841.9)
        msg = (f"fills only {fill:.1f}% of the page, about {blank}pt left blank at the bottom "
               f"(floor is {MIN_FILL:.0f}%).")
        accepted = accepted_short_floor(facts)
        if fill >= MIN_FILL - FILL_ADVISORY_MARGIN:
            # Basically a full page, about one line short: an advisory, not a gate failure.
            advisories.append(
                msg + " ADVISORY (the résumé is complete and one page): closing this last bit "
                "of space is a content decision, not something this gate should force."
            )
        elif accepted is not None and fill >= accepted:
            advisories.append(
                msg + f" ACCEPTED: knowledge-base/00-facts.md §9 records `accept: short-page "
                f"| {accepted:g}`, so a page at or above {accepted:g}% is your decision, not a defect."
            )
        else:
            why = (f" That is below the {accepted:g}% you recorded as acceptable, so content may "
                   f"have been cut from this copy." if accepted is not None else "")
            open_items.append(
                msg + why + " OPEN ITEM, your decision: never pad it with anything untrue. Options: "
                "(1) add real material you left out (knowledge-base/04-experience-detail.md, "
                "projects, coursework, certifications); (2) adjust the layout (type size, spacing) "
                "within readable limits; (3) if the page is short because your history is short, "
                "record that by adding `accept: short-page | <lowest fill % you accept> | <why>` to "
                "the canonical-facts block. Rule owner: resume/README.md."
            )

    # An empty required-employment list must fail LOUD, never read as "nothing wrong": a KB
    # heading rename or an unreadable file must never silently disable this whole check.
    no_history = False
    if required is None:
        required = required_employment()
        no_history = not required and bool(NO_EMPLOYMENT.search("\n".join(_EMP_FENCE.findall(_facts_text()))))
    if titles is None:
        titles = required_titles() if required is not None else {}
    if not required and not no_history:
        problems.append(
            "the required-employment list is EMPTY, so the employment check did not run. "
            "knowledge-base/00-facts.md §9 must contain a ```resume-employment``` block of "
            "`employer | exact title | Mon YYYY - Mon YYYY` entries. Fix 00-facts.md; do not "
            "trust this résumé until this line disappears."
        )

    # A4 is 595x842pt, US Letter 612x792pt. An A3 page is still "1 page" and prints as two sheets.
    blocks: list[str] = []
    try:
        import fitz as _fitz
        with _fitz.open(pdf) as _doc:
            _p0 = _doc[0]
            _pg = _p0.rect
            if not (560 <= _pg.width <= 640 and 770 <= _pg.height <= 860):
                problems.append(
                    f"page is {_pg.width:.0f}x{_pg.height:.0f}pt, which is neither A4 (595x842) nor "
                    f"US Letter (612x792). An oversized page is one page only in the file."
                )
            blocks = [b[4] for b in _p0.get_text("blocks") if b[4].strip()]
    except Exception:
        blocks = []

    # A match inside the PROJECTS section does not count as employment: only the PROJECTS
    # heading is used as the cut, never EDUCATION (cutting at EDUCATION false-positives whenever
    # a layout puts Education above Experience).
    _PROJ = re.compile(r"^\s*(SELECTED\s+PROJECTS|PROJECTS)\s*$", re.I | re.M)
    _proj_at = next((i for i, b in enumerate(blocks) if _PROJ.search(b)), None)
    _emp_blocks = blocks if _proj_at is None else blocks[:_proj_at]
    _emp_lines = [ln for b in _emp_blocks for ln in b.splitlines() if ln.strip()]
    _all_emps = [r[0] for r in required]

    def _listed(emp: str, tok: str) -> bool:
        if blocks:
            return (any(emp.lower() in b.lower() and re.search(_loose(tok), b, re.I)
                        for b in _emp_blocks)
                    or _in_role_rows(_emp_lines, emp, tok, [o for o in _all_emps if o != emp]))
        return _near(re.sub(r"\s+", " ", text), emp, tok)   # no block info: fall back, never skip

    if text:
        _flat = re.sub(r"\s+", " ", text)
        # A MISSING block fails; an existing block with no never:/number: lines is the honest
        # fresh state (nothing retired or locked yet), so it is not a defect.
        if not facts.get("found", True):
            problems.append(
                "the canonical-facts block in knowledge-base/00-facts.md §9 is missing or "
                "unparseable, so none of your locked résumé decisions were checked. Restore the "
                "```canonical-facts``` block before trusting this résumé."
            )
        # Retired claims come from canon.py, the owner; never a second list here.
        try:
            import canon as _canon
            _rel = str(pdf.relative_to(REPO)) if pdf.is_relative_to(REPO) else f"resume/{pdf.name}"
            for cf in _canon.scan_text(_rel, text):
                problems.append(
                    f"asserts a retired claim [{cf.rule_id}]: \"{cf.text.strip()[:90]}\". "
                    f"{cf.why} Instead: {cf.instead}"
                )
        except Exception as e:
            problems.append(
                f"could not load canon.py's retired-claim registry ({e}), so this résumé was NOT "
                f"checked against any retired claim. Fix the import before trusting this result."
            )
        for bad, why in facts["never"]:
            if re.search(re.escape(bad).replace(r"\ ", r"\s+"), _flat, re.I):
                problems.append(f"contains a retired string: \"{bad}\". {why}")
        problems.extend(format_problems(text, origin or pdf, facts=facts))

        _EXACT_SHAPE = {
            "email":     r"[\w.+-]+@[\w.-]+\.\w+",
            # "portfolio" is matched by _PORTFOLIO_SHAPE (any top-level domain), see below.
            "linkedin":  r"linkedin\.com/in/[\w-]+",
        }
        for label, want in facts["exact"]:
            if not want:
                continue
            if _PLACEHOLDER.match(want):
                problems.append(
                    f"canonical-facts `exact: {label}` is still the template placeholder {want!r} "
                    f"in knowledge-base/00-facts.md §9. Fill in the real value, or delete the "
                    f"line if it does not apply to you."
                )
                continue
            if label == "title":
                if not re.search(re.escape(want).replace(r"\ ", r"\s+"), _flat, re.I):
                    problems.append(
                        f"the canonical title {want!r} was not found anywhere on the page "
                        f"(knowledge-base/00-facts.md §9 -> canonical-facts)."
                    )
                continue
            if label == "portfolio":
                found = _portfolio_candidates(_flat)
            else:
                pat = _EXACT_SHAPE.get(label)
                if not pat:
                    continue
                found = [m.group(0) for m in re.finditer(pat, _flat, re.I)]
            if found and not any(want.lower() in x.lower() or x.lower() in want.lower() for x in found):
                problems.append(
                    f"the {label} on this résumé is {found[0]!r}, but the canonical value is "
                    f"{want!r} (knowledge-base/00-facts.md §9 -> canonical-facts)."
                )
        # A number rule fires on a WRONG COUNT, never on the bare noun. The noun has to follow its count
        # on the page, and a date's year is not a count.
        _MONTH_BEFORE = re.compile(r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+$", re.I)
        _num_word_alt = "|".join(sorted(_NUM_WORDS, key=len, reverse=True))
        for trigger, required_value in facts["number"]:
            noun = re.escape(trigger).replace(r"\ ", r"\s+")
            for q in re.finditer(rf"(?<![A-Za-z])([\d][\d,\.]*\s*\+?|\b(?:{_num_word_alt})\b)\s*(?:\w+\s+){{0,2}}?" + noun,
                                 _flat, re.I):
                said = q.group(1).strip().rstrip("+").rstrip(".")
                want = required_value.strip()
                if re.fullmatch(r"(?:19|20)\d\d", said) and _MONTH_BEFORE.search(_flat[:q.start(1)]):
                    continue  # "Sep 2022" ends a date line; the noun belongs to the next line
                _s = _NUM_WORDS.get(said.lower(), said.replace(",", "").lower().rstrip("m+"))
                _w = _NUM_WORDS.get(want.lower(), want.replace(",", "").lower().rstrip("m+"))
                if _s == _w:
                    continue
                problems.append(
                    f"says \"{said} {trigger}\" but the canonical value is \"{want}\" "
                    f"(knowledge-base/00-facts.md §9 -> canonical-facts). Fix the résumé, "
                    f"or change the fact in 00-facts.md if the real number moved."
                )

    if text:
        _flat_emp = re.sub(r"\s+", " ", text)
        for emp, start, is_current in required:
            if not _listed(emp, start):
                if is_current:
                    problems.append(
                        f"the CURRENT job ({emp}, {start} - Present) is not listed as employment. "
                        f"It reads as though you last worked years ago."
                    )
                else:
                    problems.append(
                        f"employment entry MISSING: {emp} ({start}). Every employer in the "
                        f"resume-employment block of knowledge-base/00-facts.md §9 must be on the "
                        f"page beside its own dates. A tailored résumé re-emphasizes; it never "
                        f"deletes a job."
                    )
            elif is_current and not _listed(emp, "Present"):
                problems.append(
                    f"the CURRENT employer ({emp}) is on the page but not beside an open date "
                    f"range. It must read as employment, not as a finished engagement."
                )
            want_title = (titles or {}).get((emp, start))
            if want_title and _listed(emp, start):
                rows = ([b for b in _emp_blocks if emp.lower() in b.lower() and re.search(_loose(start), b, re.I)]
                        if blocks else [_flat_emp])
                if rows and not any(title_ok(b, want_title) for b in rows):
                    problems.append(
                        f"the job title for {emp} ({start}) is not \"{want_title}\" as "
                        f"knowledge-base/00-facts.md §9 states it. Titles are never changed, "
                        f"inflated, or shortened. Rebuild from resume/resume.html."
                    )

    rel = str(pdf.relative_to(REPO)) if pdf.is_relative_to(REPO) else str(pdf)
    return Finding(rel, problems, advisories, open_items) if (problems or advisories or open_items) else None


def _html_employment_problems(src: Path, required: list | None = None,
                              titles: dict | None = None) -> list[str]:
    """The employment-completeness and title check on the HTML SOURCE, before anything renders."""
    try:
        raw = src.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    body = re.sub(r"<style.*?</style>", "", raw, flags=re.S)
    body = re.sub(r"<(script|head)[\s\S]*?</\1>", "", body)
    flat = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))
    problems: list[str] = []

    def _in_rows(emp: str, token: str) -> bool:
        for h in re.finditer(re.escape(emp), body, re.I):
            end = re.search(r"<(?:ul|li)\b", body[h.end():])
            rows = body[h.end(): h.end() + end.start()] if end else ""
            if re.search(_loose(token), re.sub(r"<[^>]+>", " ", rows), re.I):
                return True
        return False

    req_list = required_employment() if required is None else required
    tmap = required_titles() if titles is None else titles
    for emp, start, is_current in req_list:
        if not _near(flat, emp, start) and not _in_rows(emp, start):
            problems.append(
                f"{'the CURRENT job' if is_current else 'employment entry'} MISSING: {emp} "
                f"({start}). Copy resume/resume.html and apply only the changed lines recorded "
                f"in this dossier's tailoring.md. Don't author a résumé from scratch per application."
            )
        elif (want := tmap.get((emp, start))) and not any(
                title_ok(flat[max(0, h.start() - 200): h.end() + 200], want)
                for h in re.finditer(re.escape(emp), flat, re.I)):
            problems.append(
                f"the job title for {emp} ({start}) is not \"{want}\" as "
                f"knowledge-base/00-facts.md §9 states it."
            )
    return problems


# Tailoring trace: verify a dossier's resume/resume.html against the master résumé.
TRACE_HEADING = re.compile(r"(?m)^##\s+Changed lines\b[^\n]*$")
_BLOCK_TAG = re.compile(r"</?(?:div|li|ul|ol|h\d|p|br|section|hr|span\s+class=\"meta\")\b[^>]*>", re.I)


def _tnorm(s: str) -> str:
    """Text of an HTML fragment, tags out, entities decoded, quotes straightened, whitespace collapsed."""
    import html as _html
    s = _BLOCK_TAG.sub(" ", s or "")
    s = _html.unescape(re.sub(r"<[^>]+>", "", s))
    s = (s.replace("\u2019", "'").replace("\u2018", "'")
          .replace("\u201c", '"').replace("\u201d", '"').replace("\u00a0", " "))
    return re.sub(r"\s+", " ", s).strip()


def _cell_norm(s: str) -> str:
    """A tailoring.md table cell as résumé text: markdown bold/code and wrapping quotes dropped."""
    s = (s or "").replace("\\|", "|").replace("**", "").replace("`", "")
    s = _tnorm(s)
    if len(s) >= 2 and s[0] in "\"'" and s[-1] == s[0]:
        s = s[1:-1].strip()
    return s


def _skill_norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\u2019", "'")).strip().strip(".").strip().casefold()


def resume_parts(raw: str) -> dict:
    """Parts of a résumé HTML compared by the tailoring trace."""
    body = raw.split("<body", 1)[-1]
    body = body.split(">", 1)[-1] if "<body" in raw else body
    body = re.sub(r"<style.*?</style>|<script.*?</script>|<!--.*?-->", "", body, flags=re.S)
    first = body.find("<section")
    out: dict = {"header": _tnorm(body[:first] if first >= 0 else ""), "order": [], "jobs": [],
                 "projects": [], "skills": [], "other": {}}
    for sec in re.findall(r"<section\b[^>]*>(.*?)</section>", body, re.S):
        title = " + ".join(_tnorm(h) for h in re.findall(r"<h2[^>]*>(.*?)</h2>", sec, re.S)) or "(untitled)"
        out["order"].append(title)
        key = title.casefold()
        if key == "experience":
            for block in re.split(r'<div class=["\']job["\']>', sec)[1:]:
                co = re.search(r'<span class=["\']co["\']>(.*?)</span>', block, re.S)
                ul = re.search(r"<ul[^>]*>(.*?)</ul>", block, re.S)
                out["jobs"].append({
                    "employer": _tnorm(co.group(1)) if co else "?",
                    "head": _tnorm(re.sub(r"<ul[^>]*>.*?</ul>", " ", block, flags=re.S)),
                    "bullets": [_tnorm(li) for li in re.findall(r"<li[^>]*>(.*?)</li>", ul.group(1) if ul else "", re.S)],
                })
        elif key == "selected projects":
            out["projects"] = [_tnorm(li) for li in re.findall(r"<li[^>]*>(.*?)</li>", sec, re.S)]
        elif key == "skills":
            for div in re.findall(r'<div class=["\']skill["\']>(.*?)</div>', sec, re.S):
                lab = re.match(r"\s*<b>(.*?)</b>(.*)$", div, re.S)
                label = _tnorm(lab.group(1)).rstrip(":").strip() if lab else ""
                rest = _tnorm(lab.group(2) if lab else div)
                out["skills"].append({"label": label, "line": _tnorm(div),
                                      "items": [x.strip() for x in rest.rstrip(".").split(",") if x.strip()]})
        else:
            out["other"][title] = _tnorm(sec)
    return out


def fact_ids(text: str | None = None) -> set[str]:
    """Every F- ID defined in knowledge-base/00-facts.md (`- **F-XXX**` or `| F-N-XXX |`)."""
    t = _facts_text() if text is None else text
    return set(re.findall(r"\*\*(F-[A-Z0-9]+(?:-[A-Z0-9]+)*)\*\*", t)) | \
        set(re.findall(r"(?m)^\|\s*(F-[A-Z0-9]+(?:-[A-Z0-9]+)*)\s*\|", t))


def _fact_body(fid: str, text: str) -> str:
    m = re.search(r"(?m)^- \*\*" + re.escape(fid) + r"\*\*(.*)$", text)
    return m.group(1) if m else ""


def _items(s: str) -> list[str]:
    return [x.strip() for x in re.split(r",|;", s or "") if x.strip()]


def allowed_skills(master_parts: dict | None = None, text: str | None = None) -> tuple[set[str], set[str]]:
    """(allowed, never), casefolded. Reads master Skills items plus generic F-SKILLS
    (Printed:/Extra:/*never:*) and F-TOOLS (Daily:/Stack:/Tools line:) from 00-facts.md."""
    t = _facts_text() if text is None else text
    allowed: set[str] = set()

    def add(item: str) -> None:
        item = re.sub(r"^(?:the|and)\s+", "", item.strip(), flags=re.I)
        if not item or _PLACEHOLDER.match(item):
            return
        allowed.add(_skill_norm(item))
        bare = re.sub(r"\s*\([^)]*\)", "", item).strip()
        if bare:
            allowed.add(_skill_norm(bare))
        parts = bare.split("/")
        if len(parts) > 1 and " " not in bare and all(p[:1].isupper() for p in parts):
            allowed.update(_skill_norm(p) for p in parts)

    for s in (master_parts or {}).get("skills", []):
        for it in s["items"]:
            add(it)
    sk = _fact_body("F-SKILLS", t)
    sk_pos = sk.split("*never:*", 1)[0]
    for pat in (r"(?:Printed|As printed):\s*([^.]*)", r"(?:Extra|Fuller):\s*([^.]*)"):
        m = re.search(pat, sk_pos, re.I)
        if m:
            for it in _items(m.group(1)):
                add(it)
    tl = re.sub(r"\([^)]*\)", "", _fact_body("F-TOOLS", t).split("*src:*")[0])
    for pat in (r"Daily:\s*([^.]*)", r"Stack:\s*([^.]*)", r"Tools line:\s*([^.]*)"):
        m = re.search(pat, tl, re.I)
        if m:
            for it in _items(m.group(1)):
                add(it)
    never: set[str] = set()
    nv = sk.split("*never:*", 1)[1] if "*never:*" in sk else ""
    for chunk in nv.split(";"):
        chunk = re.sub(r"\([^)]*\)", "", chunk)
        chunk = re.sub(r"\s+as\s+(?:proven\s+)?skills\b.*$", "", chunk.strip()).strip().strip('"').strip()
        chunk = re.sub(r"^knows\s+", "", chunk)
        for it in chunk.split(","):
            it = it.replace('"', "").strip()
            if it and not _PLACEHOLDER.match(it):
                never.add(_skill_norm(it))
                if "/" in it and " " not in it:
                    never.update(_skill_norm(p) for p in it.split("/") if p)
    return allowed - never, never


def changed_lines_table(md: str) -> list[dict]:
    """Rows of the `## Changed lines` table: {n, section, master, line, jd, source}."""
    m = TRACE_HEADING.search(md or "")
    if not m:
        return []
    rest = md[m.end():]
    nxt = re.search(r"(?m)^#{1,2}\s", rest)
    rest = rest[:nxt.start()] if nxt else rest
    rows = []
    for ln in rest.splitlines():
        ln = ln.strip()
        if not ln.startswith("|"):
            continue
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", ln.strip("|"))]
        if len(cells) < 6 or re.fullmatch(r":?-{2,}:?", cells[0] or "-") or cells[0] == "#":
            continue
        rows.append({"n": cells[0], "section": cells[1], "master": cells[2], "line": _cell_norm(cells[3]),
                     "jd": cells[4], "source": cells[5]})
    return rows


SOURCE_ROOTS = ("knowledge-base", "projects")


def _source_path_ok(p: str, base: Path | None) -> bool:
    """True when `p` exists under knowledge-base/ or projects/ within the repo."""
    for root in (REPO, base):
        if root is None:
            continue
        try:
            q = (root / p).resolve()
            rel = q.relative_to(REPO.resolve())
        except (ValueError, OSError):
            continue
        if q.exists() and rel.parts and rel.parts[0] in SOURCE_ROOTS:
            return True
    return False


def source_problems(source: str, ids: set[str], base: Path | None = None) -> list[str]:
    """[] when Source names at least one real F- ID or knowledge-base/ or projects/ path,
    and every F- ID it names is defined in 00-facts.md."""
    cited = re.findall(r"\bF-[A-Z0-9]+(?:-[A-Z0-9]+)*\b", source or "")
    bad = [c for c in cited if c not in ids]
    paths = []
    for tok in re.split(r"[\s,;()`'\"]+", (source or "").replace("**", "")):
        if not tok or tok.startswith("http") or tok.startswith("F-"):
            continue
        if "/" in tok or re.search(r"\.(?:md|html|py|json|txt|pdf)\b", tok):
            p = re.sub(r"[:#\u00a7].*$", "", tok).rstrip(".")
            if p and _source_path_ok(p, base):
                paths.append(p)
    out = []
    if bad:
        out.append(f"cites {', '.join(bad)}, which knowledge-base/00-facts.md does not define")
    if not (set(cited) - set(bad)) and not paths:
        out.append("names no F- ID from knowledge-base/00-facts.md and no path that exists under "
                   "knowledge-base/ or projects/ (README.md, scripts/, ops/ and the dossier's own "
                   "files are not sources)")
    return out


REMOVED_CELL = re.compile(r"^\(?removed\)?\.?$", re.I)
REMOVAL_WORD = re.compile(r"\b(?:removed|deleted|left\s+off|left\s+out|out|cut|dropped)\b", re.I)
CARD_RULE = re.compile(r"\u00a7\s*13\.2|\bcard\s+rule\b|\bcard\s+OUT\b", re.I)


def recorded_removal(bullet: str, rows: list[dict], md: str) -> bool:
    """True when tailoring.md records removing `bullet` under the card rule."""
    key = bullet.casefold().rstrip(".").strip()
    for r in rows:
        if (REMOVED_CELL.match(r["line"] or "") and _cell_norm(r["master"]).casefold().rstrip(".").strip() == key
                and re.search(r"card\s+rule", r["source"] or "", re.I)):
            return True
    for ln in (md or "").splitlines():
        flat = _cell_norm(ln).casefold()
        rest = flat.replace(key, " ")
        if key and key in flat and REMOVAL_WORD.search(rest) and CARD_RULE.search(rest):
            return True
    return False


_NUM_WORDS = {w: str(i) for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve "
    "thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()) if i >= 2}
_NUM_WORDS.update({"twenty": "20", "thirty": "30", "forty": "40", "fifty": "50", "sixty": "60",
                   "seventy": "70", "eighty": "80", "ninety": "90", "hundred": "100",
                   "thousand": "1000"})


def number_tokens(text: str) -> set[str]:
    """Normalized numbers in text: digits (commas removed) and count words two through thousand."""
    t = (text or "").replace("\u2019", "'")
    out = {re.sub(r"(?<=\d),(?=\d{3}\b)", "", m.group(0)).rstrip(".")
           for m in re.finditer(r"\d+(?:[.,]\d+)*", t)}
    out |= {_NUM_WORDS[w.casefold()] for w in re.findall(r"[A-Za-z]+", t) if w.casefold() in _NUM_WORDS}
    return out


def fact_row_text(fid: str, text: str | None = None) -> str:
    """The 00-facts.md line(s) defining `fid`."""
    t = _facts_text() if text is None else text
    rows = re.findall(r"(?m)^\s*- \*\*" + re.escape(fid) + r"\*\*.*$", t)
    rows += re.findall(r"(?m)^\|\s*" + re.escape(fid) + r"\s*\|.*$", t)
    return "\n".join(rows)


def master_skill_set(mp: dict) -> set[str]:
    out: set[str] = set()
    for s in mp.get("skills", []):
        for it in s["items"]:
            out.add(_skill_norm(it))
            bare = re.sub(r"\s*\([^)]*\)", "", it).strip()
            if bare:
                out.add(_skill_norm(bare))
    return out


def jd_text(dossier: Path) -> str:
    """Concatenated jd-*.md text from the dossier root and sources/."""
    parts = []
    for f in sorted(list(dossier.glob("jd-*.md")) + list((dossier / "sources").glob("jd-*.md"))):
        if f.name == "jd-map.md":  # the agent's own map, never the posting
            continue
        try:
            parts.append(f.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            pass
    return "\n".join(parts).replace("\u2019", "'")


def jd_asks(item: str, jd: str) -> bool:
    """True when the JD names `item` (whole word, case-insensitive, with or without parenthetical)."""
    if not jd:
        return False
    for form in {item.strip(), re.sub(r"\s*\([^)]*\)", "", item).strip()}:
        if form and re.search(r"(?<![\w])" + re.escape(form) + r"(?![\w])", jd, re.I):
            return True
    return False


def _match_dossier_job(mj: dict, djobs: list[dict], used: set[int]) -> dict | None:
    """Match a master job entry against unused dossier jobs, safe for repeat employers."""
    for idx, j in enumerate(djobs):
        if idx not in used and j["employer"] == mj["employer"] and j["head"] == mj["head"]:
            used.add(idx)
            return j
    for idx, j in enumerate(djobs):
        if idx not in used and j["employer"] == mj["employer"]:
            used.add(idx)
            return j
    return None


def trace_core(d: dict, mp: dict, rows: list[dict], ids: set[str], skills: tuple[set[str], set[str]],
               base: Path | None = None, has_table: bool = True, md: str = "",
               facts: dict | None = None, ftext: str | None = None) -> tuple[list[str], list[str]]:
    """Run the tailoring trace on parsed HTML parts. Returns (hard_problems, advisories)."""
    hard: list[str] = []
    adv: list[str] = []
    prefix = "tailoring trace: "
    if d["header"] != mp["header"]:
        hard.append(prefix + f"the header differs from the master (name, title line and contact are fixed). "
                             f"Dossier: \"{d['header'][:110]}\"")
    if d["order"] != mp["order"]:
        hard.append(prefix + f"the section order is {d['order']}, the master's is {mp['order']} (fixed).")
    for title, txt in mp["other"].items():
        if d["other"].get(title) != txt:
            hard.append(prefix + f"the {title} section differs from the master (fixed).")
    for title in d["other"]:
        if title not in mp["other"]:
            hard.append(prefix + f"a section the master does not have: {title}.")
    used: set[int] = set()
    for mj in mp["jobs"]:
        j = _match_dossier_job(mj, d["jobs"], used)
        if j is None:
            hard.append(prefix + f"the {mj['employer']} block ({mj['head'][:50]}) is missing.")
            continue
        if j["head"] != mj["head"]:
            hard.append(prefix + f"the {mj['employer']} heading (employer, title, or dates) differs from the master (fixed).")
        if mj["bullets"] and not j["bullets"]:
            hard.append(prefix + f"{mj['employer']} has no bullets; every role keeps at least one, recorded removal or not.")
        removed = [b for b in mj["bullets"] if b not in j["bullets"] and recorded_removal(b, rows, md)]
        if len(j["bullets"]) + len(removed) < len(mj["bullets"]):
            gone = [b for b in mj["bullets"] if b not in j["bullets"] and b not in removed]
            hard.append(prefix + f"{mj['employer']} has {len(j['bullets'])} bullet(s), the master has {len(mj['bullets'])}"
                        f"{f' ({len(removed)} removal(s) recorded)' if removed else ''}. Reword or replace a bullet; "
                        f"never drop one unless tailoring.md records the removal (card rule). Missing: "
                        f"{'; '.join(repr(x[:60]) for x in gone[:3]) or '(reworded lines)'}.")
    if [j["employer"] for j in d["jobs"]] != [j["employer"] for j in mp["jobs"]]:
        hard.append(prefix + "the employers or their order differ from the master (fixed).")
    master_lines = {b for j in mp["jobs"] for b in j["bullets"]} | set(mp["projects"])
    by_line: dict[str, list[dict]] = {}
    for r in rows:
        by_line.setdefault(r["line"], []).append(r)
    on_page = [b for j in d["jobs"] for b in j["bullets"]] + list(d["projects"])
    for ln in on_page:
        if ln in master_lines:
            continue
        hits = by_line.get(ln, [])
        if not hits:
            hard.append(prefix + f"a changed line with no row in tailoring.md '## Changed lines'"
                        f"{'' if has_table else ' (the table is missing)'}: \"{ln[:120]}\". "
                        f"Record it with its JD row and Source, or use the master's line.")
            continue
        errs = [f"row {r['n']}: {e}" for r in hits for e in source_problems(r["source"], ids, base)]
        if len(errs) >= len(hits) or any("does not define" in e for e in errs):
            hard.append(prefix + f"the row for \"{ln[:80]}\" has a bad Source ({'; '.join(errs)}).")
        cited = {c for r in hits for c in re.findall(r"\bF-[A-Z0-9]+(?:-[A-Z0-9]+)*\b", r["source"] or "")}
        held = set()
        for c in cited & ids:
            held |= number_tokens(fact_row_text(c, ftext))
        missing = sorted(number_tokens(ln) - held)
        if missing:
            hard.append(prefix + f"the changed line \"{ln[:80]}\" has number(s) {', '.join(missing)} "
                        f"that no 00-facts.md row it cites holds ({', '.join(sorted(cited)) or 'none cited'}). "
                        f"Cite the F- row that holds each number, or use the master's line.")
    # Optional locked-line: entries in canonical-facts must appear word for word (may move sections).
    cf = canonical_facts() if facts is None else facts
    page_all = set(on_page) | {s["line"] for s in d["skills"]}
    for label, locked in cf.get("locked-line", []):
        if not locked or _PLACEHOLDER.match(locked):
            continue
        norm_locked = _tnorm(locked)
        if norm_locked and not any(norm_locked in ln for ln in page_all):
            hard.append(prefix + f"locked-line '{label}' is missing or reworded on this résumé. "
                        f"Expected word for word: \"{norm_locked[:120]}\"")
    allowed, never = skills
    master_sk = master_skill_set(mp)
    jd = jd_text(base) if base is not None else ""
    labels = {s["label"].casefold() for s in mp["skills"]}
    for s in d["skills"]:
        if s["label"].casefold() not in labels:
            hard.append(prefix + f"a Skills line labelled \"{s['label']}\"; the master's labels are "
                        f"{sorted(x['label'] for x in mp['skills'])}.")
        for it in s["items"]:
            k = _skill_norm(it)
            if k in never:
                hard.append(prefix + f"skill \"{it}\" is on the F-SKILLS *never:* list (knowledge-base/00-facts.md).")
            elif k not in allowed:
                hard.append(prefix + f"skill \"{it}\" is not in the real set (master Skills lines, F-SKILLS, "
                            f"F-TOOLS). Use a name from that set.")
            elif k not in master_sk and not jd_asks(it, jd):
                hard.append(prefix + f"skill \"{it}\" is not on the master's Skills lines and the dossier's "
                            f"jd-*.md does not ask for it.")
    page = set(on_page) | {s["line"] for s in d["skills"]} | {", ".join(s["items"]) for s in d["skills"]}
    page_cf = {x.casefold().rstrip(".") for x in page}
    for r in rows:
        if r["line"] and not REMOVED_CELL.match(r["line"]) and r["line"].casefold().rstrip(".") not in page_cf:
            adv.append(prefix + f"stale row {r['n']} in tailoring.md: its Dossier line is not on the résumé "
                       f"(\"{r['line'][:80]}\").")
    return hard, adv


_OLD_MASTERS: list | None = None


def _old_masters() -> list[tuple[str, str, dict]]:
    """[(short sha, date, parts)] for prior committed versions of resume/resume.html, newest first."""
    global _OLD_MASTERS
    if _OLD_MASTERS is None:
        import subprocess
        _OLD_MASTERS = []
        try:
            log = subprocess.run(["git", "log", "--format=%h %ad", "--date=short", "--", "resume/resume.html"],
                                 cwd=REPO, capture_output=True, text=True, timeout=30).stdout.split("\n")
            for ln in log:
                if not ln.strip():
                    continue
                sha, date = ln.split()[:2]
                raw = subprocess.run(["git", "show", f"{sha}:resume/resume.html"], cwd=REPO,
                                     capture_output=True, text=True, timeout=30).stdout
                if raw:
                    _OLD_MASTERS.append((sha, date, resume_parts(raw)))
        except Exception:
            pass
    return _OLD_MASTERS


def _overlap(d: dict, mp: dict) -> int:
    a = {b for j in d["jobs"] for b in j["bullets"]} | set(d["projects"]) | set(d["other"].values()) | {d["header"]}
    b = {x for j in mp["jobs"] for x in j["bullets"]} | set(mp["projects"]) | set(mp["other"].values()) | {mp["header"]}
    return len(a & b) + sum(1 for j in d["jobs"] for k in mp["jobs"] if j["head"] == k["head"])


def trace_exempt(dossier: Path) -> str:
    """Why a dossier is outside the trace's scope ('' = in scope): scaffold dossiers
    (EXAMPLE-*, TEMPLATE-*), submitted dossiers, forward-only exemptions, or dead tracker rows."""
    if dossier.name.startswith(("EXAMPLE-", "TEMPLATE-")):
        return f"scaffold dossier ({dossier.name})"
    app = dossier / "application.md"
    if app.is_file() and re.search(r"(?m)^## SUBMITTED", app.read_text(encoding="utf-8", errors="replace")):
        return "submitted (## SUBMITTED in application.md)"
    if why := _forward_exempt(dossier, "tailoring-trace"):
        return why
    return sent_exempt(app)


def is_dossier_resume(src: Path) -> bool:
    """True for <dossier>/resume/resume.html, False for the master resume/resume.html."""
    try:
        return (src.name == "resume.html" and src.parent.name == "resume"
                and src.resolve() != (REPO / "resume" / "resume.html").resolve())
    except OSError:
        return False


def tailoring_trace(src: Path, master: Path | None = None, old_masters: list | None = None,
                    check_exempt: bool = True, facts_text: str | None = None) -> tuple[list[str], list[str]]:
    """Run the tailoring trace on a dossier's resume/resume.html."""
    master = master or (REPO / "resume" / "resume.html")
    dossier = src.parent.parent
    if check_exempt and trace_exempt(dossier):
        return [], []
    try:
        d = resume_parts(src.read_text(encoding="utf-8", errors="replace"))
        mp = resume_parts(master.read_text(encoding="utf-8", errors="replace"))
    except OSError as e:
        return [f"tailoring trace: could not read {e.filename}"], []
    tpath = src.parent / "tailoring.md"
    md = tpath.read_text(encoding="utf-8", errors="replace") if tpath.is_file() else ""
    rows = changed_lines_table(md)
    ft = _facts_text() if facts_text is None else facts_text
    ids = fact_ids(ft)
    cf = _parse_canonical_facts(ft)
    has_table = bool(TRACE_HEADING.search(md))
    hard, adv = trace_core(d, mp, rows, ids, allowed_skills(mp, ft), dossier, has_table, md,
                           facts=cf, ftext=ft)
    if not hard:
        return hard, adv
    olds = _old_masters() if old_masters is None else old_masters
    cur = _overlap(d, mp)
    best = max(olds, key=lambda o: _overlap(d, o[2]), default=None)
    if best is None or _overlap(d, best[2]) <= cur:
        return hard, adv
    sha, date, op = best
    h2, a2 = trace_core(d, op, rows, ids, allowed_skills(op, ft), dossier, has_table, md,
                        facts=cf, ftext=ft)
    note = (f"tailoring trace: built from an older master (resume/resume.html at {sha}, {date}); "
            f"{len(hard)} difference(s) against today's master come from the master moving on. Rebuild from "
            f"the current master when this dossier is next touched (resume/README.md).")
    if not h2:
        return [], adv + [note]
    return [x.replace("the master", f"its master ({sha})") for x in h2], a2 + [note]


def _render_html(src: Path) -> Path | None:
    """Render an HTML résumé to a temp PDF with weasyprint, the same renderer this repo builds
    résumés with, so the gate measures the artifact an employer would actually receive. Returns
    the temp PDF path (caller unlinks it), or None if no renderer is available or it fails."""
    import subprocess, tempfile, shutil
    if shutil.which("weasyprint") is None:
        return None
    out = Path(tempfile.mkstemp(suffix=".pdf")[1])
    try:
        r = subprocess.run(["weasyprint", str(src), str(out)], capture_output=True, timeout=120)
        if r.returncode != 0 or not out.exists() or out.stat().st_size == 0:
            out.unlink(missing_ok=True)
            return None
        return out
    except Exception:
        out.unlink(missing_ok=True)
        return None


def check_html(src: Path, required: list | None = None, facts: dict | None = None,
               titles: dict | None = None) -> Finding | None:
    """The HTML résumé source, reconciled with the PDF-render truth."""
    rel = str(src.relative_to(REPO)) if src.is_relative_to(REPO) else str(src)
    t_hard, t_adv = (tailoring_trace(src) if is_dossier_resume(src) else ([], []))
    rendered = _render_html(src)
    if rendered is not None:
        try:
            pf = check_pdf(rendered, required=required, facts=facts, origin=src, titles=titles)
        finally:
            rendered.unlink(missing_ok=True)
        problems = (list(pf.problems) if pf else []) + t_hard
        advisories = (list(pf.advisories) if pf else []) + t_adv
        open_items = list(pf.open_items) if pf else []
        return Finding(rel, problems, advisories, open_items) if (problems or advisories or open_items) else None
    problems = _html_employment_problems(src, required=required, titles=titles) + t_hard
    problems.append(
        "page-fill and page-count NOT verified: no HTML renderer (weasyprint) is available, so "
        "this run cannot prove the rendered résumé is one full page. Run the gate on the built "
        "PDF (resume/*.pdf), which measures the truth."
    )
    return Finding(rel, problems, t_adv)


_NOT_RESUME_DIRS = {"cover-letter", "cover", "correspondence", "sources", "calls", "fonts"}


def is_resume_artifact(p: Path) -> bool:
    """True for a résumé file, False for a cover letter or any other document in a dossier.

    A dossier holds several PDFs; grading a cover letter as a résumé reports a missing employer on
    a document that was never meant to list one. A file counts when it sits in a `resume/` folder
    or carries "resume"/"cv" in its name, and never when it lives under a cover-letter (or other
    non-résumé) folder or carries "cover" in its name.
    """
    parts = [x.lower() for x in p.parts[:-1]]
    name = p.name.lower()
    if any(x in _NOT_RESUME_DIRS for x in parts) or "cover" in name:
        return False
    return "resume" in parts or "resume" in name or bool(re.search(r"(?:^|[^a-z])cv(?:[^a-z]|$)", name))


def _dir_targets(d: Path) -> list[Path]:
    """Résumé artifacts under a folder: every résumé PDF, plus a résumé HTML only where no PDF
    sits beside it (the PDF is what gets sent; rendering its source again would double-report)."""
    pdfs = [p for p in sorted(d.glob("**/*.pdf")) if is_resume_artifact(p)]
    pdf_dirs = {p.parent for p in pdfs}
    htmls = [h for h in sorted(d.glob("**/resume*.html"))
             if is_resume_artifact(h) and h.parent not in pdf_dirs]
    return pdfs + htmls


def targets(args: list[str]) -> list[Path]:
    if not args:
        # EXAMPLE-*/TEMPLATE-* dossiers are scaffolding (verify_claims.py's own fixture, and the
        # blank starter copy-from), never a real outbound résumé: sweeping them here would fail
        # this gate forever on every fresh clone, for a PDF nobody is about to send to an employer.
        real_dossier_pdfs = [
            p for p in REPO.glob("applications/*/resume/*.pdf")
            if not p.relative_to(REPO).parts[1].startswith(("EXAMPLE-", "TEMPLATE-"))
        ]
        return [p for p in sorted(REPO.glob("resume/*.pdf")) + sorted(real_dossier_pdfs)
                if is_resume_artifact(p)]
    out: list[Path] = []
    for a in args:
        p = Path(a) if Path(a).is_absolute() else REPO / a
        if p.is_dir():
            out += _dir_targets(p)
        elif p.suffix.lower() in (".pdf", ".html"):
            if is_resume_artifact(p):
                out.append(p)
            else:
                print(f"skipped {a}: not a résumé (a cover letter or other document). "
                      f"This gate grades résumés only.")
    return out


# selftest: a fully self-contained fictional fixture, independent of any real résumé
#
# Everything below is generated from FIXTURE_KB (never from the real knowledge-base/07 file),
# so `--selftest` passes on a fresh clone before anyone has written a real résumé.
FIXTURE_KB = """
### WORK EXPERIENCE

**Acme Health - Nurse Manager** - Oct 2022 - Present
- Ran the move of a 32-bed surgical unit to a new wing.

**Globex Clinics - Charge Nurse** - Nov 2018 - Sep 2022
- Led the night shift on a busy outpatient floor.

## 🔴 CANONICAL FACTS

```canonical-facts
exact: email | jordan.rivera@example.com
exact: portfolio | jordanrivera.example
exact: linkedin | linkedin.com/in/jordanrivera
exact: title | Nurse Manager
number: patient charts | 2,315 | the audited chart count
```
"""
FIXTURE_EDUCATION_DECOY = "State University"  # same name as an employer that must never exist here


def selftest() -> int:
    import tempfile
    ok = True

    # Parsing, before anything that needs PyMuPDF: a header comment that MENTIONS the fence must
    # not be taken for the block itself.
    _mention_first = ("<!--\n  1. The fenced block that opens with the literal line ```canonical-facts\n"
                      "     holds the facts below.\n-->\n\n# Master resume\n\n"
                      "```canonical-facts\nexact: Jordan Rivera | name\nnumber: 2,315 | patient charts audited\n```\n")
    _pf = _parse_canonical_facts(_mention_first)
    _good = _pf["exact"] == [("Jordan Rivera", "name")] and _pf["number"] == [("2,315", "patient charts audited")]
    ok &= _good
    print(f"  {'✓' if _good else '✗✗'} a comment that mentions ```canonical-facts before the real block "
          f"does not hide the real block")
    _none = _parse_canonical_facts("Prose about the ```canonical-facts block, with no block at all.\n")
    _good2 = (not _none["found"] and not _none["never"] and not _none["number"]
              and not _none["exact"])
    ok &= _good2
    print(f"  {'✓' if _good2 else '✗✗'} a mention with no real block parses to nothing (never a crash)")

    def _t0(label: str, cond: bool) -> bool:
        print(f"  {'✓' if cond else '✗✗'} {label}")
        return cond

    # S1: a block that exists but has no never:/number: lines is the valid fresh state.
    _exact_only = _parse_canonical_facts("```canonical-facts\nexact: email | a@example.com\n```\n")
    ok &= _t0("[S1] a block with only exact: lines is FOUND (empty never/number is a valid state)",
              _exact_only["found"] and not _exact_only["never"] and not _exact_only["number"])
    # S2: the shipped template's employer shape and the older shape both parse, and agree.
    _new = _parse_required_employment(
        "### WORK EXPERIENCE\n\n**Initech, Store Manager** (Oct 2022 - Present)\n- x\n\n"
        "**Globex Corp, Analyst** (November 2018 - Sep 2022)\n### KEY PROJECTS\n")
    _old = _parse_required_employment(
        "### WORK EXPERIENCE\n\n**Initech - Store Manager** - Oct 2022 - Present\n\n"
        "**Globex Corp - Analyst** \u2014 Nov 2018 \u2013 Sep 2022\n")
    _want = [("Initech", "Oct 2022", True), ("Globex Corp", "Nov 2018", False)]
    ok &= _t0("[S2] the template shape `**Employer, Title** (Mon YYYY - Present)` parses", _new == _want)
    ok &= _t0("[S2] the older shape `**Employer - Title** - Mon YYYY` still parses the same", _old == _want)
    ok &= _t0("[S2] the unfilled template line parses to nothing (so the gate says EMPTY, loudly)",
              _parse_required_employment("### WORK EXPERIENCE\n**[Employer Name], [Your Title]** "
                                         "([Mon YYYY] - Present)\n") == [])
    # S6: several titles at one employer, one KB entry; the plain title lines are not employers.
    _multi = _parse_required_employment(
        "### WORK EXPERIENCE\n\n**Umbrella Logistics** (Mar 2017 - Present)\n"
        "Regional Dispatch Lead (Jun 2021 - Present)\nDispatcher (Mar 2017 - May 2021)\n- x\n\n"
        "**Globex, Driver** (Jan 2014 - Feb 2017)\n")
    ok &= _t0("[S6] a multi-title entry parses as one employer at its first start date",
              _multi == [("Umbrella Logistics", "Mar 2017", True), ("Globex", "Jan 2014", False)])
    _rows = ["Umbrella Logistics \u00b7 Tulsa", "Regional Dispatch Lead", "Jun 2021 to Present",
             "Dispatcher", "Mar 2017 to May 2021", "\u203a Ran the night board.", "Sep 2009 to Feb 2010"]
    ok &= _t0("[S6] a title row's date counts for the heading above it",
              _in_role_rows(_rows, "Umbrella Logistics", "Mar 2017", []))
    ok &= _t0("[S6] an open date range in a title row counts", _in_role_rows(_rows, "Umbrella Logistics", "Present", []))
    ok &= _t0("[S6] a date past the first bullet does not count",
              not _in_role_rows(_rows, "Umbrella Logistics", "Sep 2009", []))
    ok &= _t0("[S6] a date on the NEXT employer's row does not count",
              not _in_role_rows(["Umbrella Logistics", "Hooli \u00b7 Driver", "Jan 2014 to Feb 2017"],
                                "Umbrella Logistics", "Jan 2014", ["Hooli"]))
    ok &= _t0("[S6] a heading that already has its own date is not a title group",
              not _in_role_rows(["State University Jan 2011 to Dec 2014", "Nov 2018 to Sep 2022"],
                                "State University", "Nov 2018", []))
    # S5: a portfolio domain in ANY top-level domain is read; code and file names are not.
    _pc = lambda t: _portfolio_candidates(t)
    ok &= _t0("[S5] a .org portfolio is read", _pc("Sam Lee · sam@acme.example · samlee.org") == ["samlee.org"])
    ok &= _t0("[S5] a .net and a .edu portfolio are read",
              _pc("samlee.net and portfolio.cs.stateu.edu") == ["samlee.net", "portfolio.cs.stateu.edu"])
    ok &= _t0("[S5] a long new TLD (.nyc) is read", _pc("Visit samlee.nyc for more") == ["samlee.nyc"])
    ok &= _t0("[S5] an email's domain, Node.js, ASP.NET and notes.pdf are not portfolios",
              _pc("sam@samlee.org · Node.js · ASP.NET · notes.pdf · system.Led") == [])
    ok &= _t0("[S5] the name half of an email (sam.lee@...) is not a portfolio",
              _pc("sam.lee@acme.example · sam.lee+jobs@acme.example") == [])
    ok &= _t0("[S5] a domain with a path after it is not read as a bare portfolio",
              _pc("samlee.org/rn") == [])

    # S3: only résumé artifacts are graded; a cover letter never is.
    _ra = [
        (Path("applications/acme-x/resume/Jordan Rivera.pdf"), True),
        (Path("applications/acme-x/cover-letter/Jordan Rivera.pdf"), False),
        (Path("applications/acme-x/Jordan Rivera - Cover Letter.pdf"), False),
        (Path("applications/acme-x/jordan-rivera-cv.pdf"), True),
        (Path("resume/jordan_rivera_resume.pdf"), True),
        (Path("applications/acme-x/sources/resume-tips.pdf"), False),
    ]
    ok &= _t0("[S3] résumé artifacts are told apart from cover letters and sources",
              all(is_resume_artifact(pp) == want for pp, want in _ra))
    import tempfile as _tf
    with _tf.TemporaryDirectory() as _td:
        _d = Path(_td) / "acme-x"
        for _rel in ("resume/r.pdf", "resume/resume.html", "cover-letter/c.pdf", "cover-letter/resume-cover.html"):
            (_d / _rel).parent.mkdir(parents=True, exist_ok=True)
            (_d / _rel).write_text("x")
        _got = [str(x.relative_to(_d)) for x in _dir_targets(_d)]
        ok &= _t0("[S3] a dossier folder yields only its résumé PDF (no cover PDF, no duplicate HTML)",
                  _got == ["resume/r.pdf"])
    # S4: a recorded short-page decision is read; a malformed one is ignored, never guessed.
    ok &= _t0("[S4] `accept: short-page | 60` is read as a 60% floor",
              accepted_short_floor(_parse_canonical_facts(
                  "```canonical-facts\naccept: short-page | 60 | two jobs, both listed\n```\n")) == 60.0)
    ok &= _t0("[S4] `accept: short-page` with no number records nothing",
              accepted_short_floor(_parse_canonical_facts(
                  "```canonical-facts\naccept: short-page | yes\n```\n")) is None)
    # S4b: the shipped résumé template uses the standard CSS property, so weasyprint renders it
    # without a deprecation warning. A missing template is a failure, never a skipped case.
    _h = REPO / "applications" / "TEMPLATE-company-role" / "resume" / "resume.html"
    ok &= _t0(f"[S4b] {_h.relative_to(REPO)} is on disk and carries no -weasy- vendor property",
              _h.is_file() and "-weasy-" not in _h.read_text(encoding="utf-8", errors="replace"))
    ok &= _selftest_new_checks(_t0)
    try:
        import fitz
    except ImportError:
        print("SELFTEST SKIPPED (PDF cases): PyMuPDF not available")
        return 0 if ok else 1

    required = _parse_required_employment(FIXTURE_KB)
    facts = _parse_canonical_facts(FIXTURE_KB)
    if not required:
        print("SELFTEST FAILED: the fixture's own WORK EXPERIENCE section didn't parse. This is a "
              "bug in this file, not in any real résumé.")
        return 1
    all_emps = [e for e, _, _ in required]

    def synth(lines: int, pages: int = 1, employers: list[str] | None = None,
              education_name: str | None = None) -> Path:
        """employers=None means 'every required one'. Pass a subset to simulate a deletion.

        education_name re-prints a name under EDUCATION with a DIFFERENT date: the decoy that
        defeats a name-only presence check (the job must be gone from Experience even though the
        same string survives under Education).
        """
        emps = all_emps if employers is None else employers
        d = fitz.open()
        for pg in range(pages):
            page = d.new_page(width=595, height=842)
            y = 60
            if pg == 0:
                page.insert_text((50, y), "JORDAN RIVERA", fontsize=16); y += 30
                page.insert_text((50, y), "EXPERIENCE", fontsize=11); y += 20
                for e, start, cur in required:
                    if e not in emps:
                        continue
                    end = "Present" if cur else "Sep 2022"
                    page.insert_text((50, y), f"{e} - Nurse Manager  {start} - {end}", fontsize=8); y += 13
                for i in range(lines):
                    page.insert_text((50, y), f"a line of resume content number {i}", fontsize=9); y += 14
                page.insert_text((50, y), "SELECTED PROJECTS", fontsize=11); y += 18
                page.insert_text((50, y), "Community flu clinic, volunteer lead", fontsize=9); y += 16
                if education_name:
                    page.insert_text((50, y), "EDUCATION", fontsize=11); y += 16
                    page.insert_text((50, y), f"{education_name} - BSN  Jan 2011 - Dec 2014", fontsize=8)
        f = Path(tempfile.mkstemp(suffix=".pdf")[1]); d.save(f); return f

    current = [e for e, _, c in required if c]
    past = [e for e, _, c in required if not c]

    def _t(label: str, cond: bool, why: str = "") -> bool:
        print(f"  {'✓' if cond else '✗✗'} {label}")
        if not cond and why:
            print(f"       {why}")
        return cond

    def _check(path: Path) -> Finding | None:
        return check_pdf(path, required=required, facts=facts)

    # want: "fail" (hard, exit 1), "open" (an open item, exit 3), "pass"
    cases = [
        ("a page well short of full is an OPEN ITEM, not a hard fail (S4)", synth(8), "open"),
        ("a page filled to the floor with every job listed must PASS", synth(42), "pass"),
        ("TWO pages must FAIL", synth(42, pages=2), "fail"),
        ("current employer only under PROJECTS must FAIL",
         synth(42, employers=past), "fail"),
        ("a PAST employer deleted must FAIL",
         synth(42, employers=current + past[1:]), "fail"),
        ("job deleted while the same NAME survives under EDUCATION must still FAIL",
         synth(42, employers=[e for e in all_emps if e != past[0]],
               education_name=past[0]), "fail"),
        ("a SHORT page that also dropped a job is a hard FAIL, not just an open item",
         synth(8, employers=current), "fail"),
    ]

    def _kind(f: Finding | None) -> str:
        if f is None:
            return "pass"
        return "fail" if f.is_fail() else ("open" if f.open_items else "pass")

    for label, path, want in cases:
        f = _check(path)
        got = _kind(f)                                # a fill advisory is a pass
        mark = "✓" if got == want else "✗✗"
        if got != want:
            ok = False
            print(f"  {mark} {label}  -> {got}: {(f.problems + f.open_items + f.advisories) if f else 'passed'}")
        else:
            print(f"  {mark} {label}")
        path.unlink(missing_ok=True)

    # S4: the user's recorded decision turns a short page into an advisory, but only down to the
    # floor they recorded; a copy shorter than that is an open item again.
    _short = synth(8)
    _fill = measure(_short)[1]
    _acc = lambda n: dict(facts, accept=[("short-page", f"{n:.0f}")])
    ok &= _t("[S4] a short page at or above the recorded `accept: short-page` floor PASSES",
             _kind(check_pdf(_short, required=required, facts=_acc(_fill - 5))) == "pass")
    ok &= _t("[S4] a short page BELOW the recorded floor is an open item again",
             _kind(check_pdf(_short, required=required, facts=_acc(_fill + 5))) == "open")
    _f_open = _check(_short)
    ok &= _t("[S4] the open item explains the choice and forbids padding",
             bool(_f_open and _f_open.open_items and "never pad" in _f_open.open_items[0]
                  and "accept: short-page" in _f_open.open_items[0]))
    # S4: main() exits 3 on an open item alone, 1 on any hard failure.
    _saved = (globals()["canonical_facts"], globals()["required_employment"])
    _sp = _short.with_name("jordan-resume-short.pdf"); _short.rename(_sp)
    _tp = synth(42, pages=2); _tp2 = _tp.with_name("jordan-resume-two.pdf"); _tp.rename(_tp2)
    try:
        globals()["canonical_facts"] = lambda: facts
        globals()["required_employment"] = lambda: required
        import io, contextlib
        with contextlib.redirect_stdout(io.StringIO()):
            _rc_open = main([str(_sp)])
            _rc_hard = main([str(_sp), str(_tp2)])
        ok &= _t("[S4] exit code 3 when the only finding is an open item", _rc_open == 3)
        ok &= _t("[S4] exit code 1 when any résumé hard-fails", _rc_hard == 1)
    finally:
        globals()["canonical_facts"], globals()["required_employment"] = _saved
        _sp.unlink(missing_ok=True); _tp2.unlink(missing_ok=True)
    # S1 end to end: a found block with no never:/number: lines raises no "missing block" problem;
    # an absent block still does.
    _full = synth(42)
    _no_rules = dict(facts, never=[], number=[])
    _absent = dict(_parse_canonical_facts(""))
    ok &= _t("[S1] an existing canonical-facts block with no never:/number: lines is not a failure",
             not any("canonical-facts block" in x for x in (check_pdf(_full, required=required, facts=_no_rules) or Finding("", [])).problems))
    ok &= _t("[S1] a MISSING canonical-facts block still fails loud",
             any("canonical-facts block" in x for x in (check_pdf(_full, required=required, facts=_absent) or Finding("", [])).problems))
    _ph = dict(facts, exact=[("email", "[your real email]")])
    ok &= _t("[S1] an unfilled `exact:` placeholder is named as unfilled, not as a wrong value",
             any("template placeholder" in x for x in (check_pdf(_full, required=required, facts=_ph) or Finding("", [])).problems))
    _full.unlink(missing_ok=True)

    ok &= _t("[facts] the fixture's canonical-facts block parses and is not empty",
             bool(facts["number"]) and bool(facts["exact"]),
             "the fixture text at the top of this file failed to parse: a bug in this script, "
             "not in any real résumé.")

    # END-TO-END: every rule must be provably ALIVE, on a synthetic fixture built entirely
    # in this function, never on whatever resume.html the real user has (or hasn't) written yet.
    import subprocess
    FIXTURE_HTML = f"""<html><body style="font-size:10pt; line-height:1.4; font-family:sans-serif;">
<h1>Jordan Rivera</h1>
<p>jordan.rivera@example.com · linkedin.com/in/jordanrivera · jordanrivera.example</p>
<h2>SKILLS</h2>
<p>Surgical and post-op care, staff scheduling, chart audits, infection control, family
education, budget planning, new-hire training.</p>
<h2>EXPERIENCE</h2>
<div class="job"><b>{current[0]} - Nurse Manager</b> - Oct 2022 - Present
<p>Led the chart audit for the surgical unit, moving 2,315 patient charts into one records system.
Ran the move of the 32-bed unit to a new wing over two weekends with no missed medication rounds.
Built a shift handoff checklist with the night team that cut late handoffs on most weeks. Set up
a monthly case review with the charge nurses that caught charting gaps before the state survey,
and trained nine new graduates through their first ninety days on the floor. Worked with the
pharmacy lead on a cleaner process for returning unused doses.</p></div>
<div class="job"><b>{past[0]} - Charge Nurse</b> - Nov 2018 - Sep 2022
<p>Led the night shift on a busy outpatient floor with a team that grew from 4 to 10 nurses.
Owned the shift schedule and the supply order. Ran quarterly safety drills and mentored two new
nurses through their first year. Worked with the front desk to turn recurring patient complaints
into a short list of fixes that closed the floor's three longest wait-time gaps.</p></div>
<h2>SELECTED PROJECTS</h2>
<p>Community flu clinic, volunteer lead. A yearly free clinic at a public library, planned end to
end over six weekends, from booking the space and recruiting volunteers to giving the shots and
reporting the counts to the county health office.</p>
<h2>EDUCATION</h2>
<p>State University, B.S. Nursing, 2010-2014.</p>
<h2>CERTIFICATIONS</h2>
<p>Registered Nurse, state board license, 2014. Basic Life Support and Advanced Cardiac Life
Support, renewed 2023.</p>
<h2>ADDITIONAL</h2>
<p>Speaker, regional nursing association meeting (2023, 2024). Volunteer health educator, community
center program (2019-present).</p>
</body></html>"""
    # A regex-bounded removal of the WHOLE current-employer <div class="job">...</div> block, so
    # this stays correct even as the bullet text above changes. A fragile exact-string .replace()
    # on that prose silently matched nothing the first time this fixture's copy was edited, which
    # made this case pass for the wrong reason (nothing was removed, so of course nothing fired).
    project_credit_html = re.sub(
        rf'<div class="job"><b>{re.escape(current[0])}.*?</div>\s*', "", FIXTURE_HTML, count=1, flags=re.S
    ).replace(
        "<p>Community flu clinic, volunteer lead.",
        f'<p>Community flu clinic · {current[0]} · Oct 2022 &ndash; Present · volunteer lead.',
    )
    e2e = [
        ("[e2e] a WRONG canonical number is CAUGHT",
         FIXTURE_HTML.replace("2,315 patient charts", "900 patient charts", 1)),
        ("[e2e] a WRONG exact value (email) is CAUGHT",
         FIXTURE_HTML.replace("jordan.rivera@example.com", "someone.else@example.org", 1)),
        ("[e2e] current job only as a dated PROJECT credit is CAUGHT",
         project_credit_html),
    ]
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)

        # S6: several titles at one employer, in the layout resume/resume.html documents. Built
        # here, never read from the user's own résumé.
        _mt_required = [("Umbrella Logistics", "Mar 2017", True), ("Globex", "Jan 2014", False)]
        _mt_row = ('<div class="role" style="display:flex;justify-content:space-between">'
                   '<div>{}</div><div>{}</div></div>')
        _mt_rows = [("Regional Dispatch Operations Lead, Southern Territory", "Jun 2021 to Present"),
                    ("Senior Dispatch Coordinator, Southern Territory", "Jul 2019 to May 2021"),
                    ("Night Shift Dispatch Coordinator, Tulsa Terminal", "Jan 2018 to Jun 2019"),
                    ("Dispatch Clerk, Tulsa Terminal", "Mar 2017 to Dec 2017")]

        def _mt_html(rows) -> str:
            return ('<html><body style="font-size:10pt"><h1>Sam Lee</h1><h2>EXPERIENCE</h2>'
                    '<div class="job"><div>Umbrella Logistics · Tulsa</div>'
                    + "".join(_mt_row.format(*r) for r in rows)
                    + '<ul><li>Ran the overnight board for a fleet of forty trucks.</li></ul></div>'
                    '<div class="job"><div>Globex · Driver   Jan 2014 to Feb 2017</div>'
                    '<ul><li>Drove regional routes.</li></ul></div></body></html>')

        def _mt_employment(html: str) -> list[str]:
            """What check_pdf says about employment for this page (page fill is not the point here)."""
            (tdp / "mt.html").write_text(html)
            subprocess.run(["weasyprint", str(tdp / "mt.html"), str(tdp / "mt.pdf")], capture_output=True)
            found = check_pdf(tdp / "mt.pdf", required=_mt_required, facts=dict(facts, never=[], number=[], exact=[]))
            return [x for x in (found.problems if found else []) if "Umbrella" in x]

        (tdp / "mt-src.html").write_text(_mt_html(_mt_rows))
        ok &= _t("[S6] the HTML check finds the earliest title's date past a long list of rows",
                 _html_employment_problems(tdp / "mt-src.html", required=_mt_required) == [])
        (tdp / "mt-src.html").write_text(_mt_html(_mt_rows[:-1]))
        ok &= _t("[S6] the HTML check catches a deleted earliest title",
                 len(_html_employment_problems(tdp / "mt-src.html", required=_mt_required)) == 1)
        import shutil as _shutil
        # Installed is not working: a weasyprint missing its system libraries is a skip, not a failure.
        _wp_ok = False
        if _shutil.which("weasyprint"):
            (tdp / "probe.html").write_text("<p>probe</p>")
            _probe = subprocess.run(["weasyprint", str(tdp / "probe.html"), str(tdp / "probe.pdf")],
                                    capture_output=True)
            _wp_ok = _probe.returncode == 0 and (tdp / "probe.pdf").is_file()
        if _wp_ok:
            ok &= _t("[S6] several titles at one employer, rendered, count as employment",
                     _mt_employment(_mt_html(_mt_rows)) == [],
                     "A real promotion layout was refused.")
            ok &= _t("[S6] rendered: the earliest title deleted is CAUGHT",
                     bool(_mt_employment(_mt_html(_mt_rows[:-1]))))
            ok &= _t("[S6] rendered: the open date range deleted on a current employer is CAUGHT",
                     bool(_mt_employment(_mt_html(_mt_rows[1:] ))))
        else:
            print("  · [S6] rendered multi-title cases  -> SKIPPED (weasyprint not available)")

        for label, html in e2e:
            (tdp / "r.html").write_text(html)
            r = subprocess.run(["weasyprint", str(tdp / "r.html"), str(tdp / "r.pdf")],
                               capture_output=True)
            if r.returncode != 0:
                print(f"  · {label}  -> SKIPPED (weasyprint not available)")
                continue
            ok &= _t(label, _check(tdp / "r.pdf") is not None,
                     "This rule is DEAD: a résumé that violates it passed check_pdf.")
        (tdp / "ok.html").write_text(FIXTURE_HTML)
        r = subprocess.run(["weasyprint", str(tdp / "ok.html"), str(tdp / "ok.pdf")],
                           capture_output=True)
        if r.returncode == 0:
            _okf = _check(tdp / "ok.pdf")
            ok &= _t("[e2e] the untouched fixture does not HARD-fail through check_pdf "
                     "(a page-fill advisory is not a failure)",
                     _okf is None or not _okf.is_fail(),
                     "The gate now hard-fails honest copy, which trains people to ignore it.")

            # RECONCILIATION: the HTML path and the PDF-render path must reach the SAME verdict
            # on the SAME résumé, since page-fill can only be measured after rendering. This
            # asserts the property, not a fixed fill value, so it stays valid even if the fixture
            # copy above changes.
            _html_f = check_html(tdp / "ok.html", required=required, facts=facts)
            _html_fails = _html_f is not None and _html_f.is_fail()
            _pdf_fails = _okf is not None and _okf.is_fail()
            ok &= _t("[e2e] the HTML path and the PDF-render path agree on the same résumé",
                     _html_fails == _pdf_fails,
                     f"check_html and check_pdf reached DIFFERENT verdicts on the identical "
                     f"résumé (html_fails={_html_fails}, pdf_fails={_pdf_fails}); one of the two "
                     f"measurement paths is lying.")

            try:
                import fitz as _fz

                def _synth(w, h, emps, pad_to=0.93):
                    d2 = _fz.open(); pg2 = d2.new_page(width=w, height=h); yy = 50
                    for _e, _s2, _c in emps:
                        pg2.insert_text((40, yy), f"{_e} - Nurse  {_s2} - "
                                        f"{'Present' if _c else 'Sep 2022'}", fontsize=8); yy += 12
                    while yy < h * pad_to:
                        pg2.insert_text((40, yy), "body content line", fontsize=8); yy += 12
                    f2 = tdp / f"s{w}x{h}{len(emps)}.pdf"; d2.save(str(f2)); return f2

                ok &= _t("[e2e] a FULL A3 page is CAUGHT by page size alone",
                         _check(_synth(842, 1191, required)) is not None,
                         "The A4/Letter page-size rule is dead: an A3 prints as two sheets.")
                ok &= _t("[e2e] a FULL page missing the current job is CAUGHT by the employment rule",
                         _check(_synth(595, 842, [x for x in required if not x[2]])) is not None,
                         "The employment rule is dead on an otherwise-passing page.")

                def _footer_trick():
                    d4 = _fz.open(); pg4 = d4.new_page(width=595, height=842); yy = 50
                    for _e, _s4, _c in required:
                        pg4.insert_text((40, yy), f"{_e} - Nurse  {_s4} - "
                                        f"{'Present' if _c else 'Sep 2022'}", fontsize=8); yy += 12
                    while yy < 842 * 0.65:
                        pg4.insert_text((40, yy), "body content line", fontsize=8); yy += 12
                    pg4.insert_text((40, 828), "References available on request", fontsize=7)
                    f4 = tdp / "footer.pdf"; d4.save(str(f4)); return f4

                ok &= _t("[e2e] a footer near the page bottom does NOT fake a full page",
                         _check(_footer_trick()) is not None,
                         "Fill is being measured from the lowest ink instead of where the body "
                         "ends, so one footer line makes a two-thirds-empty page read as full.")

                def _proj_only():
                    d3 = _fz.open(); pg3 = d3.new_page(width=595, height=842); yy = 50
                    for _e, _s3, _c in required:
                        if _c:
                            continue
                        pg3.insert_text((40, yy), f"{_e} - Nurse  {_s3} - Sep 2022", fontsize=8); yy += 12
                    while yy < 842 * 0.80:
                        pg3.insert_text((40, yy), "body content line", fontsize=8); yy += 12
                    pg3.insert_text((40, yy), "SELECTED PROJECTS", fontsize=10); yy += 14
                    cur = next((x for x in required if x[2]), None)
                    if cur:
                        pg3.insert_text((40, yy), f"Community flu clinic · {cur[0]} · {cur[1]} - Present · volunteer lead",
                                        fontsize=8); yy += 12
                    while yy < 842 * 0.93:
                        pg3.insert_text((40, yy), "more project detail", fontsize=8); yy += 12
                    f3 = tdp / "projonly.pdf"; d3.save(str(f3)); return f3

                ok &= _t("[e2e] a FULL page with the current job ONLY under SELECTED PROJECTS is CAUGHT",
                         _check(_proj_only()) is not None,
                         "The projects-scoping rule is dead: a dated project credit again counts as "
                         "employment.")

                ok &= _t("[e2e] an EMPTY required-employment list fails LOUD, never vacuously",
                         check_pdf(_synth(595, 842, required), required=[], facts=facts) is not None,
                         "A KB heading change silently disables the employment check entirely.")
            except ImportError:
                pass
        else:
            print("  · [e2e] fixture-based PDF checks  -> SKIPPED (weasyprint not available)")

    # Same-start-date concurrent employers: deleting one while the other keeps Sep 2016 fails.
    _conc_req = [("Harbor Freight Desk", "Sep 2016", False), ("Umbrella Diner", "Sep 2016", False)]
    _conc_d = fitz.open()
    _conc_p = _conc_d.new_page(width=595, height=842)
    _cy = 50
    _conc_p.insert_text((40, _cy), "Harbor Freight Desk - Dispatcher  Sep 2016 - Nov 2018", fontsize=8); _cy += 12
    while _cy < 842 * 0.93:
        _conc_p.insert_text((40, _cy), "body line", fontsize=8); _cy += 12
    _conc_f = Path(tempfile.mkstemp(suffix=".pdf")[1])
    _conc_d.save(_conc_f); _conc_d.close()
    ok &= _t("[emp] concurrent employers sharing Sep 2016: deleting one fails",
             bool(check_pdf(_conc_f, required=_conc_req, facts=dict(facts, never=[], number=[], exact=[]))))
    _conc_f.unlink(missing_ok=True)

    # Word-number regression: "ten patient charts" matches canonical "10".
    _wn_facts = dict(facts, never=[], exact=[], number=[("patient charts", "10")])
    _wn_d = fitz.open()
    _wn_p = _wn_d.new_page(width=595, height=842)
    _wy = 50
    for _e, _s, _c in required:
        _wn_p.insert_text((40, _wy), f"{_e} - Nurse  {_s} - {'Present' if _c else 'Sep 2022'}", fontsize=8); _wy += 12
    _wn_p.insert_text((40, _wy), "Audited ten patient charts every Friday.", fontsize=9); _wy += 14
    while _wy < 842 * 0.93:
        _wn_p.insert_text((40, _wy), "body line", fontsize=8); _wy += 12
    _wn_f = Path(tempfile.mkstemp(suffix=".pdf")[1])
    _wn_d.save(_wn_f); _wn_d.close()
    ok &= _t("[num] word 'ten' matches canonical '10' (no false mismatch)",
             check_pdf(_wn_f, required=required, facts=_wn_facts) is None)
    _wn_f.unlink(missing_ok=True)

    print(f"\n{'SELFTEST OK' if ok else 'SELFTEST FAILED'}: {len(cases) + 1}+ cases, fully self-contained")
    return 0 if ok else 1


def _selftest_new_checks(_t0) -> bool:
    """Self-contained selftests across multiple fields for employment, titles, format switches,
    tailoring trace, locked-line, repeat employers, word-number matching, and verdict caching."""
    import hashlib
    import tempfile as _tf
    ok = True

    # 1. parse_employment() and parse_titles() (anchored fence, comment ignored, multi-field).
    _emp_md = (
        "<!-- mention of ```resume-employment\nExample Employer | Example Title | Jan 2020 - Present\n``` -->\n\n"
        "```resume-employment\n"
        "# employer | title | dates\n"
        "Mercy Regional Hospital | Charge Nurse | Oct 2021 - Present\n"
        "LedgerWorks CPA | Staff Accountant | Jun 2019 - Sep 2021\n"
        "Oak Creek Schools | Reading Specialist | Aug 2016 - May 2019\n"
        "Northside Electric | Apprentice | Jan 2015 - Jul 2016\n"
        "bad row without pipes\n"
        "Broken Co | Foreman | someday\n"
        "```\n"
    )
    _pe = parse_employment(_emp_md)
    ok &= _t0("[emp] anchored fence parses valid rows and ignores comments/malformed/undated",
              _pe == [("Mercy Regional Hospital", "Oct 2021", True),
                      ("LedgerWorks CPA", "Jun 2019", False),
                      ("Oak Creek Schools", "Aug 2016", False),
                      ("Northside Electric", "Jan 2015", False)])
    ok &= _t0("[emp] absent fence returns empty list",
              parse_employment("No fence here.\n") == [])
    _pt = parse_titles(_emp_md)
    ok &= _t0("[titles] parse_titles captures exact titles",
              _pt[("LedgerWorks CPA", "Jun 2019")] == "Staff Accountant"
              and _pt[("Mercy Regional Hospital", "Oct 2021")] == "Charge Nurse")

    # 2. title_ok() checks exact title and blocks inflated seniority prefixes.
    ok &= _t0("[titles] inflated 'Senior Staff Accountant' fails when canonical is 'Staff Accountant'",
              not title_ok("LedgerWorks CPA · Senior Staff Accountant\nJun 2019 - Sep 2021", "Staff Accountant"))
    ok &= _t0("[titles] shortened 'Accountant' fails when canonical is 'Staff Accountant'",
              not title_ok("LedgerWorks CPA · Accountant\nJun 2019 - Sep 2021", "Staff Accountant"))
    ok &= _t0("[titles] multi-line wrapped title passes",
              title_ok("Umbrella Freight · Regional\nDispatch Lead\nJun 2021 - Present", "Regional Dispatch Lead"))
    ok &= _t0("[titles] canonical title starting with 'Senior' or 'Lead' still passes",
              title_ok("Acme Retail · Lead Cashier\nMar 2020 - Present", "Lead Cashier")
              and title_ok("Beta CPA · Senior Auditor\nJan 2021 - Present", "Senior Auditor"))

    # 3. format_problems() obeys config switches (first-person and tagline).
    _fp_text = "Sam Lee\nStaff Accountant\nDetail-focused auditor\nsam@example.com\nI closed the books monthly."
    _fp_facts = {"exact": [("title", "Staff Accountant")], "never": [], "number": [], "accept": [], "locked-line": []}
    ok &= _t0("[format] first-person and tagline PASS when switches are True",
              format_problems(_fp_text, facts=_fp_facts, allow_first_person=True, allow_tagline=True) == [])
    _fp_fail = format_problems(_fp_text, facts=_fp_facts, allow_first_person=False, allow_tagline=False)
    ok &= _t0("[format] first-person and tagline FAIL when switches are False",
              len(_fp_fail) == 2 and any("first-person" in x for x in _fp_fail)
              and any("tagline" in x for x in _fp_fail))
    ok &= _t0("[format] generalized role-span check catches collapsed dates",
              bool(format_problems("Harbor Logistics Lead Driver Jan 2020 - Present",
                                   facts=_fp_facts, allow_first_person=True, allow_tagline=True,
                                   role_spans=[("Harbor Logistics", "Lead Driver", "Jan 2020", "Aug 2023")])))

    # 4. Tailoring trace, locked-line, repeat employers, skills, sources.
    _ftext = (
        "# Facts\n"
        "- **F-EMP-1** LedgerWorks CPA audited 45 client accounts across 3 states.\n"
        "- **F-EMP-2** Harbor Logistics managed 12 dock bays; cut delays by five hours weekly.\n"
        "- **F-SKILLS** Printed: Month-end close, GAAP, Excel. Extra: NetSuite, Payroll tax. *never:* QuickBooks\n"
        "- **F-TOOLS** Daily: Excel, SAP. Stack: Power BI.\n"
        "```canonical-facts\n"
        "exact: email | alex.chen@example.com\n"
        "exact: title | Staff Accountant\n"
        "locked-line: license | CPA Candidate, State Board Eligible\n"
        "```\n"
    )
    _master_html = (
        "<html><body>"
        "<div class='name'>Alex Chen</div><div class='title'>Staff Accountant</div>"
        "<div class='contact'>alex.chen@example.com</div>"
        "<section><h2>Skills</h2>"
        "<div class='skill'><b>Core:</b> Month-end close, GAAP, Excel.</div></section>"
        "<section><h2>Experience</h2>"
        '<div class="job"><span class="co">LedgerWorks CPA</span> · Staff Accountant · Jan 2022 - Present'
        "<ul><li>Closed 45 monthly accounts on schedule.</li>"
        "<li>Prepared quarterly tax workpapers.</li></ul></div>"
        '<div class="job"><span class="co">Harbor Logistics</span> · Night Clerk · Jan 2020 - Aug 2021'
        "<ul><li>Tracked 12 dock bays per shift.</li></ul></div>"
        '<div class="job"><span class="co">Harbor Logistics</span> · Day Lead · Jan 2022 - Feb 2022'
        "<ul><li>Trained incoming shift clerks.</li></ul></div>"
        "</section>"
        "<section><h2>Selected Projects</h2>"
        "<ul><li>CPA Candidate, State Board Eligible.</li></ul></section>"
        "<section><h2>Education</h2><div>State U, BS Accounting</div></section>"
        "</body></html>"
    )
    _ids = fact_ids(_ftext)
    _cf = _parse_canonical_facts(_ftext)
    _mp = resume_parts(_master_html)
    _sk = allowed_skills(_mp, _ftext)

    def _tr(d_html: str, md: str = "", jd: str = "") -> tuple[list[str], list[str]]:
        with _tf.TemporaryDirectory() as _td2:
            base = Path(_td2) / "co-role"
            (base / "resume").mkdir(parents=True)
            if jd:
                (base / "jd-role.md").write_text(jd, encoding="utf-8")
            rows = changed_lines_table(md)
            return trace_core(resume_parts(d_html), _mp, rows, _ids, _sk, base,
                              bool(TRACE_HEADING.search(md)), md, facts=_cf, ftext=_ftext)

    ok &= _t0("[trace] clean copy passes", _tr(_master_html)[0] == [])
    _reord = _master_html.replace(
        "<li>Closed 45 monthly accounts on schedule.</li><li>Prepared quarterly tax workpapers.</li>",
        "<li>Prepared quarterly tax workpapers.</li><li>Closed 45 monthly accounts on schedule.</li>")
    ok &= _t0("[trace] reordered bullets pass", _tr(_reord)[0] == [])
    _reword = _master_html.replace("Closed 45 monthly accounts on schedule.",
                                   "Audited 45 client accounts across 3 states.")
    _ok_table = ("\n## Changed lines\n\n"
                 "| # | Section | Master line | Dossier line | JD row | Source |\n|---|---|---|---|---|---|\n"
                 "| 1 | LedgerWorks | Closed 45 monthly accounts on schedule. | "
                 "Audited 45 client accounts across 3 states. | R1 | F-EMP-1 |\n")
    ok &= _t0("[trace] reworded bullet with valid F- ID and matching numbers passes",
              _tr(_reword, _ok_table)[0] == [])
    ok &= _t0("[trace] reworded bullet without table row fails", bool(_tr(_reword)[0]))
    ok &= _t0("[trace] an F- ID that is not in 00-facts.md fails",
              bool(_tr(_reword, _ok_table.replace("F-EMP-1", "F-DOES-NOT-EXIST"))[0]))
    _bad_num = _master_html.replace("Closed 45 monthly accounts on schedule.",
                                    "Audited 99 client accounts across 3 states.")
    ok &= _t0("[trace] digit not in cited F- row fails",
              bool(_tr(_bad_num, _ok_table.replace("45 client", "99 client"))[0]))
    _bad_word_num = _master_html.replace("Tracked 12 dock bays per shift.",
                                         "Cut dock delays by seven hours weekly.")
    _wn_table = ("\n## Changed lines\n\n"
                 "| # | Section | Master line | Dossier line | JD row | Source |\n|---|---|---|---|---|---|\n"
                 "| 1 | Harbor | Tracked 12 dock bays per shift. | "
                 "Cut dock delays by seven hours weekly. | R2 | F-EMP-2 |\n")
    ok &= _t0("[trace] spelled number not in cited F- row fails", bool(_tr(_bad_word_num, _wn_table)[0]))
    _good_word_num = _master_html.replace("Tracked 12 dock bays per shift.",
                                          "Cut dock delays by five hours weekly.")
    ok &= _t0("[trace] spelled number matching cited F- row passes",
              _tr(_good_word_num, _wn_table.replace("seven", "five"))[0] == [])
    ok &= _t0("[trace] Source pointing at README.md or ops/ fails",
              bool(_tr(_reword, _ok_table.replace("F-EMP-1", "README.md"))[0])
              and bool(_tr(_reword, _ok_table.replace("F-EMP-1", "ops/DEBT.md"))[0]))
    _dropped = _master_html.replace("<li>Prepared quarterly tax workpapers.</li>", "")
    ok &= _t0("[trace] dropped bullet without card-rule row fails", bool(_tr(_dropped)[0]))
    _drop_zero = _master_html.replace("<li>Tracked 12 dock bays per shift.</li>", "")
    _card_row = ("\n## Changed lines\n\n"
                 "| # | Section | Master line | Dossier line | JD row | Source |\n|---|---|---|---|---|---|\n"
                 "| 1 | Harbor | Tracked 12 dock bays per shift. | (removed) | R1 | card rule |\n")
    ok &= _t0("[trace] role left with zero bullets fails even with card rule",
              bool(_tr(_drop_zero, _card_row)[0]))
    ok &= _t0("[trace] skill on *never:* list fails",
              bool(_tr(_master_html.replace("Excel.", "Excel, QuickBooks."))[0]))
    ok &= _t0("[trace] skill outside real set fails",
              bool(_tr(_master_html.replace("Excel.", "Excel, Pottery."))[0]))
    ok &= _t0("[trace] extra skill without JD asking fails",
              bool(_tr(_master_html.replace("Excel.", "Excel, NetSuite."))[0]))
    ok &= _t0("[trace] extra skill asked by JD passes",
              _tr(_master_html.replace("Excel.", "Excel, NetSuite."),
                  jd="Experience with NetSuite is required.")[0] == [])
    ok &= _t0("[trace] locked-line reworded fails",
              bool(_tr(_master_html.replace("State Board Eligible", "Licensed"))[0]))
    _moved_lock = (_master_html
                   .replace("<li>CPA Candidate, State Board Eligible.</li>", "<li>Volunteered at tax clinic.</li>")
                   .replace("<li>Prepared quarterly tax workpapers.</li>",
                            "<li>CPA Candidate, State Board Eligible.</li>"))
    ok &= _t0("[trace] locked-line moved intact with valid row passes",
              _tr(_moved_lock,
                  "\n## Changed lines\n\n"
                  "| # | Section | Master line | Dossier line | JD row | Source |\n|---|---|---|---|---|---|\n"
                  "| 1 | Projects | CPA Candidate, State Board Eligible. | Volunteered at tax clinic. | R1 | F-EMP-1 |\n"
                  "| 2 | LedgerWorks | Prepared quarterly tax workpapers. | CPA Candidate, State Board Eligible. | R1 | F-EMP-1 |\n")[0] == [])
    ok &= _t0("[trace] changed header fails",
              bool(_tr(_master_html.replace("Alex Chen", "Alex J. Chen"))[0]))
    ok &= _t0("[trace] changed Education fails",
              bool(_tr(_master_html.replace("BS Accounting", "MS Finance"))[0]))
    ok &= _t0("[trace] changed section order fails",
              bool(_tr(_master_html.replace(
                  "<section><h2>Skills</h2><div class='skill'><b>Core:</b> Month-end close, GAAP, Excel.</div></section>", "")
                  .replace("</body>", "<section><h2>Skills</h2><div class='skill'><b>Core:</b> Month-end close, GAAP, Excel.</div></section></body>"))[0]))
    _stale_h, _stale_a = _tr(_master_html, _ok_table)
    ok &= _t0("[trace] stale row is advisory only, not a fail",
              not _stale_h and any("stale row" in a for a in _stale_a))
    # Also verify a malformed/missing F-SKILLS line never crashes allowed_skills().
    ok &= _t0("[trace] allowed_skills ignores placeholders and handles empty F-SKILLS",
              allowed_skills({}, "- **F-SKILLS** Printed: [placeholder]. *never:* [placeholder]\n") == (set(), set()))
    # Repeat employer with two stints: deleting only the second stint must fail!
    _drop_stint2 = _master_html.replace(
        '<div class="job"><span class="co">Harbor Logistics</span> · Day Lead · Jan 2022 - Feb 2022'
        '<ul><li>Trained incoming shift clerks.</li></ul></div>', "")
    ok &= _t0("[trace] repeat employer with two stints catches missing second stint",
              bool(_tr(_drop_stint2)[0]))
    ok &= _t0("[trace] scaffold dossiers (EXAMPLE-/TEMPLATE-) are exempt",
              bool(trace_exempt(REPO / "applications" / "TEMPLATE-company-role"))
              and bool(trace_exempt(REPO / "applications" / "EXAMPLE-fixture-selftest")))

    # 5. Cache hit, --no-cache bypass, and salt invalidation when facts change.
    global CACHE, FACTS
    _saved_cache, _saved_facts = CACHE, FACTS
    with _tf.TemporaryDirectory() as _td3:
        CACHE = Path(_td3) / "cache.json"
        _f_kb = Path(_td3) / "00-facts.md"
        _f_kb.write_text("v1", encoding="utf-8")
        FACTS = _f_kb
        _f_pdf = Path(_td3) / "sample-resume.pdf"
        _f_pdf.write_bytes(b"pdf-bytes")
        _calls = [0]
        _orig_check = globals()["check_pdf"]

        def _counting(p, *a, **kw):
            _calls[0] += 1
            return None

        globals()["check_pdf"] = _counting
        try:
            check_cached([_f_pdf], use_cache=True)
            check_cached([_f_pdf], use_cache=True)
            ok &= _t0("[cache] unchanged PDF hits cache on second run", _calls[0] == 1)
            check_cached([_f_pdf], use_cache=False)
            ok &= _t0("[cache] use_cache=False bypasses cache", _calls[0] == 2)
            _f_kb.write_text("v2", encoding="utf-8")
            check_cached([_f_pdf], use_cache=True)
            ok &= _t0("[cache] changing 00-facts.md invalidates cache", _calls[0] == 3)
            _d5 = Path(_td3) / "applications" / "northwind-nurse" / "resume"
            _d5.mkdir(parents=True)
            (_d5 / "resume.html").write_text("<p>x</p>", encoding="utf-8")
            (_d5 / "sample-resume.pdf").write_bytes(b"pdf-bytes")
            _orig_trace, _orig_is = globals()["tailoring_trace"], globals()["is_dossier_resume"]
            globals()["tailoring_trace"] = lambda _s, **_k: (["tailoring trace: a line changed with no row"], [])
            globals()["is_dossier_resume"] = lambda _s: True
            try:
                _got = check_cached([_d5 / "sample-resume.pdf"], use_cache=False)
            finally:
                globals()["tailoring_trace"], globals()["is_dossier_resume"] = _orig_trace, _orig_is
            ok &= _t0("[trace] an unrecorded change fails even when a PDF sits beside the HTML",
                      bool(_got[0]) and _got[0].is_fail())
        finally:
            globals()["check_pdf"] = _orig_check
            CACHE, FACTS = _saved_cache, _saved_facts

    return ok


# Result cache: reuse PDF verdicts only while path, mtime, size, gate, canon, config, and 00-facts
# are unchanged. Pass --no-cache to re-check every file.
CACHE = REPO / ".claude" / "tmp" / "resume_gate_cache.json"


def _salt() -> str:
    import hashlib
    h = hashlib.sha256()
    for p in (Path(__file__).resolve(), REPO / "scripts" / "canon.py",
              REPO / "scripts" / "config.py", FACTS):
        try:
            h.update(p.read_bytes())
        except OSError:
            h.update(b"missing:" + str(p).encode())
    return h.hexdigest()


def _load_cache(salt: str) -> dict:
    import json
    try:
        c = json.loads(CACHE.read_text(encoding="utf-8"))
        return c.get("files", {}) if c.get("salt") == salt else {}
    except Exception:
        return {}


def _save_cache(salt: str, files: dict) -> None:
    import json, os, tempfile as _tf
    try:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = _tf.mkstemp(dir=str(CACHE.parent), prefix=".resume_gate_cache-")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"salt": salt, "files": files}, f)
        os.replace(tmp, CACHE)
    except Exception:
        pass


def check_cached(paths: list[Path], use_cache: bool = True) -> list[Finding | None]:
    """Run check_pdf/check_html over `paths`, reusing unchanged PDF verdicts when `use_cache`."""
    salt = _salt() if use_cache else ""
    old = _load_cache(salt) if use_cache else {}
    new: dict = {}
    out: list[Finding | None] = []
    for p in paths:
        if p.suffix.lower() == ".html":
            out.append(check_html(p))
            continue
        try:
            st = p.stat()
            key = f"{p.resolve()}|{st.st_mtime_ns}|{st.st_size}"
        except OSError:
            key = None
        hit = old.get(key) if key else None
        if hit is not None:
            f = Finding(**hit["f"]) if hit["f"] else None
        else:
            f = check_pdf(p)
        if key:
            new[key] = {"f": ({"path": f.path, "problems": f.problems,
                               "advisories": f.advisories, "open_items": f.open_items}
                              if f else None)}
        out.append(f)
    if use_cache:
        _save_cache(salt, new)
    # a dossier's changed-lines check reads resume.html, so it runs beside the PDF's page check too
    seen = {p.resolve() for p in paths if p.suffix.lower() == ".html"}
    for i, p in enumerate(paths):
        src = p.parent / "resume.html"
        if p.suffix.lower() != ".pdf" or src.resolve() in seen or not src.is_file() or not is_dossier_resume(src):
            continue
        seen.add(src.resolve())
        hard, adv = tailoring_trace(src)
        if hard or adv:
            f = out[i] or Finding(str(p.relative_to(REPO)) if p.is_relative_to(REPO) else str(p), [])
            f.problems, f.advisories = list(f.problems) + hard, list(f.advisories) + adv
            out[i] = f
    return out


def main(argv: list[str]) -> int:
    if "--selftest" in argv:
        return selftest()
    args = [a for a in argv if not a.startswith("-")]
    paths = targets(args)
    print(f"resume_gate.py checks {len(paths)} résumé PDF(s): one page, filled to at least "
          f"{MIN_FILL:.0f}%, current employer listed as employment")
    print("  NOT checked: whether the content is TRUE (canon.py / verify_claims.py own that),")
    print("               whether it reads well, or whether it is tailored to the target.\n")
    if not paths:
        print("no résumé PDFs found")
        return 2
    findings = [f for f in check_cached(paths, "--no-cache" not in argv) if f]
    hard = [f for f in findings if f.is_fail()]
    advisory = [f for f in findings if f.advisories and not f.is_fail()]
    opened = [f for f in findings if f.open_items and not f.is_fail()]
    if not hard and opened:
        print(f"OPEN ITEM: {len(opened)} résumé(s) are one page with every employer listed, but run "
              f"well short of a full page. Not a failure and not a pass: your decision.\n")
        for f in opened:
            print(f"  {f.path}")
            for o in f.open_items:
                print(f"      {o}")
            print()
        return 3
    if not hard:
        if advisory:
            print(f"{len(advisory)} résumé(s) carry an ADVISORY, not a failure:")
            for f in advisory[:8]:
                print(f"  {f.path}: {f.advisories[0]}")
            if len(advisory) > 8:
                print(f"  ...and {len(advisory) - 8} more")
            print()
        print(f"CLEAN: all {len(paths)} résumé(s) are one page with the current employer "
              f"listed{'; the advisories above say what to look at' if advisory else ' and the page filled'}.")
        return 0
    print(f"{len(hard)} RÉSUMÉ(S) WASTING THE PAGE OR MISSING THE CURRENT JOB:\n")
    for f in hard:
        print(f"  {f.path}")
        for p in f.problems:
            print(f"      {p}")
        for a in f.advisories:
            print(f"      (advisory) {a}")
        for o in f.open_items:
            print(f"      (open item) {o}")
        print()
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
