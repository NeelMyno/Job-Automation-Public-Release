#!/usr/bin/env python3
"""render_cover.py: put a dossier's cover-note.md body into its cover-letter.html and render the one-page PDF.

The body is the text between the first two '---' lines of cover-letter/cover-note.md (the sendable letter, written
per knowledge-base/17-writing.md). The first paragraph ("Hi ...,") becomes the salutation, a closing paragraph
("Thanks," plus your name) the signoff, and every other paragraph a <p>. A dossier without a cover-letter.html gets
applications/TEMPLATE-company-role/cover-letter/cover-letter.html and its fonts. The page header (name, title,
contact line, and city when filled) is rebuilt on every render from knowledge-base/00-facts.md (with fallback to
knowledge-base/12-application-answers.md and knowledge-base/07-master-resume.md if present), so a copied HTML never
keeps a stale header.

--answer N renders a why-us file field's answer instead: the text after the arrow in item N of application.md's
newest "## Draft answers" section, under the field's own question, to answers/<Name> - <question>.pdf, one page.

If application.md sets `Cover slot: none` and there is no cover-note.md, exits 0 with nothing to render.

Needs weasyprint (python3 -m pip install weasyprint). pdfinfo is used for the page count when it is installed.

Usage:
    python3 scripts/render_cover.py applications/<dossier> [--meta "Company \u00b7 Role \u00b7 City, ST"] [--answer N]
    python3 scripts/render_cover.py --selftest
Exit 0 = rendered, one page (or nothing to render for Cover slot: none); 1 = a problem (printed, with what to fix);
3 = rendered but the page count could not be read.
"""
from __future__ import annotations

import html
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import config as _config
except Exception:
    _config = None

REPO = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = REPO / "applications/TEMPLATE-company-role/cover-letter"
FACTS = REPO / "knowledge-base/00-facts.md"
KB12 = REPO / "knowledge-base/12-application-answers.md"
KB07 = REPO / "knowledge-base/07-master-resume.md"
MIDDOT = " &nbsp;&middot;&nbsp; "

CLOSING = re.compile(r"^(thanks|thank you|many thanks|best|best regards|kind regards|warm regards|regards|sincerely|cheers|talk soon|yours)\s*[,.!]?$", re.I)
UNFILLED = re.compile(r"\[[^\]]*\]")
COVER_SLOT_FALLBACK_RX = re.compile(
    r"(?im)^[\s*_>-]*cover slot[*_]*\s*:[*_]*\s*(upload|attachment|text|none|unknown)\b(?:\W*field\s+(\d+))?"
)


def _cover_slot(dossier: Path) -> str:
    try:
        from fill_ready import cover_slot
        return cover_slot(dossier)
    except Exception:
        f = dossier / "application.md"
        text = f.read_text(encoding="utf-8", errors="replace") if f.is_file() else ""
        m = COVER_SLOT_FALLBACK_RX.search(text)
        return m.group(1).lower() if m else ""


def _show_location() -> bool:
    return bool(getattr(_config, "COVER_SHOW_LOCATION", True))


def body_of(note: Path) -> str:
    parts = re.split(r"^---\s*$", note.read_text(errors="ignore"), flags=re.M)
    return parts[1].strip() if len(parts) >= 3 else ""


_NONE = re.compile(r"(?:none|n/?a|-+)(?:[ .,;(].*)?", re.I)
_NO_NAME = re.compile(r"none|n/a|-+", re.I)  # "Na" is a real name


def _is_none(v: str, name: bool = False) -> bool:
    return bool((_NO_NAME if name else _NONE).fullmatch(v))


def _cell(md: str, field: str) -> str:
    """A '| field | value |' row's value, '' while it is still a placeholder."""
    m = re.search(r"^\|\s*" + re.escape(field) + r"\s*\|\s*(.*?)\s*\|\s*$", md, re.M | re.I)
    v = m.group(1).strip() if m else ""
    return "" if not v or v.startswith("[") or _is_none(v, "name" in field.lower()) else v


def _fact_entry(md: str, fid: str) -> str:
    m = re.search(r"^-\s+\*\*" + re.escape(fid) + r"\*\*\s*(.+)$", md, re.M)
    return m.group(1).strip() if m else ""


def _strip_comments(md: str) -> str:
    return re.sub(r"<!--.*?-->", "", md, flags=re.S)


def _clean_val(v: str, name: bool = False) -> str:
    v = v.strip().strip("*` ")
    if not v or v.startswith("[") or _is_none(v, name):
        return ""
    return v


def read_profile(kb12: str = "", kb07: str = "", facts: str = "") -> dict:
    """Header details from 00-facts.md first, falling back to 12-application-answers.md and 07-master-resume.md."""
    facts = _strip_comments(facts or "")
    kb12 = _strip_comments(kb12 or "")
    kb07 = _strip_comments(kb07 or "")

    def exact(key: str) -> str:
        for src in (facts, kb07):
            m = re.search(r"(?m)^[ \t]*```canonical-facts[ \t]*\n(.*?)^[ \t]*```", src, re.S)
            block = m.group(1) if m else src
            em = re.search(r"^exact:\s*" + re.escape(key) + r"\s*\|\s*([^|\n]+)", block, re.M)
            if em:
                val = _clean_val(em.group(1))
                if val:
                    return val
        return ""

    # Name
    f_name = _clean_val(_fact_entry(facts, "F-NAME"), name=True)
    if f_name:
        # a period ends the name only after a full word: "J. Rivera" and "Rivera Jr." keep theirs
        name = re.split(r"[;\u00b7]|(?<=[^\W\d_]{3})(?<!\bProf)(?<!\bRev)(?<!\bHon)(?<!\bMrs)(?<!\bSgt)(?<!\bCapt)(?<!\bGen)(?<!\bCol)(?<!\bMaj)(?<!\bGov)(?<!\bSen)(?<!\bAtty)(?<!\bEsq)\.(?=\s|$)|(?:\s+\*src:)", f_name, maxsplit=1)[0].strip()
    else:
        name = " ".join(x for x in (_cell(kb12, "First name"), _cell(kb12, "Last name")) if x)

    # Contact (phone, email)
    f_contact = _fact_entry(facts, "F-CONTACT")
    pm = re.search(r"(\+\d[\d ()-]{6,}\d|\(\d{3}\)\s*\d{3}[ -]\d{4}|\d{3}[ .-]\d{3}[ .-]\d{4})", f_contact)
    em = re.search(r"([\w.+-]+@[\w.-]+\.[A-Za-z]{2,})", f_contact)
    phone = _clean_val(pm.group(1)) if pm else ""
    email = _clean_val(em.group(1)) if em else ""
    phone = _cell(kb12, "Phone") or phone
    email = exact("email") or email or _cell(kb12, "Email")

    # Links (site, linkedin)
    f_links = _fact_entry(facts, "F-LINKS")
    lm = re.search(r"(https?://(?:www\.)?linkedin\.com/in/[\w-]+|linkedin\.com/in/[\w-]+)", f_links, re.I)
    sm = re.search(r"(?:portfolio|site|website)\s*[: ]+\s*(https?://[^\s;,]+)", f_links, re.I)
    if not sm:
        urls = [u.rstrip(".,;)") for u in re.findall(r"https?://[^\s;,)]+", f_links)]
        urls = [u for u in urls if "linkedin.com" not in u.lower() and "github.com" not in u.lower()]
        site = urls[0] if urls else ""
    else:
        site = sm.group(1).rstrip(".,;)")
    linkedin = _clean_val(lm.group(1)) if lm else ""
    site = exact("portfolio") or _clean_val(site) or _cell(kb12, "Portfolio / personal site")
    linkedin = exact("linkedin") or linkedin or _cell(kb12, "LinkedIn")

    site, linkedin = (x if "." in x else "" for x in (site, linkedin))  # "no" is an answer, not a link

    # Title
    f_title = _clean_val(_fact_entry(facts, "F-TITLE"))
    if f_title:
        f_title = re.split(r"[.\n]|(?:\s+\*src:)", f_title, maxsplit=1)[0].strip()
        f_title = re.sub(r"\*\*", "", f_title).strip()
    title = exact("title") or f_title

    # Location (city printed when filled)
    f_loc = _clean_val(_fact_entry(facts, "F-LOCATION"))
    if f_loc:
        city = re.split(r"[;\n]|(?:\s+\*src:)", f_loc, maxsplit=1)[0].strip()
        city = re.sub(r"\*\*", "", city).strip().rstrip(".")
    else:
        city = ""
    if not city:
        city = _cell(kb12, "City and time zone")
    city = re.sub(r",\s*[A-Za-z ]*\b(time|standard|daylight)\b.*$", "", city, flags=re.I).strip()

    return {
        "name": name,
        "title": title,
        "email": email,
        "phone": phone,
        "site": site,
        "linkedin": linkedin,
        "city": city,
    }


def _short(url: str) -> str:
    return re.sub(r"^https?://(www\.)?", "", url).rstrip("/")


def _href(url: str) -> str:
    return url if re.match(r"^https?://", url) else "https://" + url


def fill_header(src: str, p: dict, show_location: bool | None = None) -> str:
    """Rebuild the name, tagline, contact line, and optional location div from `p`."""
    if show_location is None:
        show_location = _show_location()
    sep = ' <span class="sep">|</span>\n  '
    items = []
    if p.get("phone"):
        items.append(html.escape(p["phone"]))
    if p.get("email"):
        items.append(f'<a href="mailto:{html.escape(p["email"])}">{html.escape(p["email"])}</a>')
    for u in (p.get("site"), p.get("linkedin")):
        if u:
            items.append(f'<a href="{html.escape(_href(u))}">{html.escape(_short(u))}</a>')

    contact_div = '<div class="contact">\n  ' + sep.join(items) + "\n</div>\n"
    city = p.get("city", "") if show_location else ""
    where_div = f'<div class="contact where">{html.escape(city)}</div>\n' if city else ""

    if p.get("name"):
        src = re.sub(r'<div class="name">.*?</div>', lambda m: f'<div class="name">{html.escape(p["name"])}</div>', src, count=1, flags=re.S)
    src = re.sub(r'<div class="tagline">.*?</div>\n?', lambda m: f'<div class="tagline">{html.escape(p["title"])}</div>\n' if p.get("title") else "", src, count=1, flags=re.S)

    # Replace one or more contact / contact-where divs in place with the freshly built block.
    block = contact_div + where_div
    new, n = re.subn(r'(?:<div class="contact(?: where)?">.*?</div>\s*)+', lambda m: block, src, count=1, flags=re.S)
    if n == 1:
        src = new
    return src


def to_html(body: str, name: str, site: str = "") -> str:
    paras = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
    if not paras or not re.match(r"^(Hi|Hello|Dear)\b", paras[0]):
        raise ValueError("the letter must open with its greeting line (Hi ...,)")
    sal, rest = paras[0], paras[1:]
    closing, signer = "Thanks,", name
    if rest:
        lines = [l.strip() for l in rest[-1].splitlines() if l.strip()]
        words = rest[-1].split()
        if len(words) <= 7:
            if len(lines) == 2 and CLOSING.match(lines[0]):
                closing, signer = lines[0], lines[1]
                rest.pop()
            elif len(lines) == 1:
                m = re.match(r"^(.+?[,.!])\s+(\S.*)$", lines[0])
                if m and CLOSING.match(m.group(1)):
                    closing, signer = m.group(1), m.group(2)
                    rest.pop()
                elif name and lines[0].rstrip(".") == name:
                    signer = name
                    rest.pop()
                    if rest and CLOSING.match(rest[-1]):
                        closing = rest.pop()
                    else:
                        closing = ""
                elif CLOSING.match(lines[0]):
                    closing = rest.pop()
    if not signer:
        raise ValueError("no name to sign with: fill in F-NAME in knowledge-base/00-facts.md (or First/Last name in 12-application-answers.md section 1), or end the letter with your name")
    host = re.escape(_short(site)) if site else ""

    def esc(t: str) -> str:
        t = html.escape(" ".join(t.split()), quote=False)
        t = re.sub(r"https?://[^\s<]+[^\s<.,)]", lambda m: f'<a href="{m.group(0)}">{m.group(0)}</a>', t)
        if host:
            t = re.sub(r"(?<![/\w.\">])" + host + r"(?![\w/])", lambda m: f'<a href="{_href(m.group(0))}">{m.group(0)}</a>', t)
        return t

    out = [f'<p class="salutation">{esc(sal)}</p>', ""]
    for p in rest:
        out += [f"<p>{esc(p)}</p>", ""]
    out.append(f'<p class="signoff">{html.escape(closing) + "<br>" if closing else ""}{html.escape(signer)}</p>')
    return "\n".join(out)


def _format_meta(meta: str) -> str:
    if "\u00b7" in meta:
        parts = [x.strip() for x in meta.split("\u00b7")]
    else:
        parts = [x.strip() for x in re.split(r"\s*,\s*", meta, maxsplit=2)]
    return MIDDOT.join(html.escape(x) for x in parts if x)


def _apply_meta(src: str, meta) -> str:
    if meta:
        safe = _format_meta(meta)
        return re.sub(r'<div class="meta">.*?</div>', lambda m: f'<div class="meta">{safe}</div>', src, count=1, flags=re.S)
    if re.search(r'<div class="meta">\s*Company\b', src):
        raise ValueError('this letter has no company line yet: pass --meta "Company \u00b7 Role \u00b7 City, ST"')
    return src


def build_page(src: str, body: str, profile: dict, meta, show_location: bool | None = None) -> str:
    """The finished HTML. Rebuilds header and applies --meta on every render."""
    if UNFILLED.search(body):
        raise ValueError("cover-note.md still holds a [placeholder]: " + UNFILLED.search(body).group(0)[:60])
    if profile.get("name"):
        src = fill_header(src, profile, show_location=show_location)
    elif ">Your Name<" in src:
        raise ValueError("no name for the letterhead: fill in knowledge-base/00-facts.md (or run /setup)")
    src = _apply_meta(src, meta)
    letter = to_html(body, profile.get("name", ""), profile.get("site", ""))
    new, n = re.subn(r'<p class="salutation">.*<p class="signoff">.*?</p>', lambda m: letter, src, flags=re.S)
    if n != 1:
        raise ValueError('could not find the <p class="salutation"> .. <p class="signoff"> block in cover-letter.html')
    return new


def answer_of(d: Path, n: str) -> tuple:
    """(question, body) of item n in application.md's newest "## Draft answers" section; ("", "") when absent."""
    f = d / "application.md"
    if not f.is_file():
        return "", ""
    secs = re.findall(r"(?ms)^## Draft answers.*?(?=^## |\Z)", f.read_text(errors="ignore"))
    m = re.search(rf"(?ms)^\s*{re.escape(str(n))}\.\s+(.*?)(?=^\s*\d+\.\s|^#|\Z)", secs[-1]) if secs else None
    if not m or "\u2192" not in m.group(1):
        return "", ""
    head, body = m.group(1).split("\u2192", 1)
    q = re.search(r'\*\*"?(.+?)"?\*\*', head)
    return (q.group(1).strip() if q else head.strip()), body.strip()


def page_count(pdf: Path):
    if shutil.which("pdfinfo"):
        out = subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True).stdout
        m = re.search(r"Pages:\s+(\d+)", out)
        if m:
            return int(m.group(1))
    n = len(re.findall(rb"/Type\s*/Page\b", pdf.read_bytes()))
    return n or None


def render(page: Path, pdf: Path):
    """None on success, or the error text."""
    cmd = ["weasyprint"] if shutil.which("weasyprint") else [sys.executable, "-m", "weasyprint"]
    r = subprocess.run(cmd + [str(page), str(pdf)], capture_output=True, text=True)
    if r.returncode != 0 or not pdf.exists():
        return r.stderr[-400:] or "weasyprint did not produce a PDF"
    return None


def _load_profile() -> dict:
    facts = FACTS.read_text(errors="ignore") if FACTS.is_file() else ""
    kb12 = KB12.read_text(errors="ignore") if KB12.is_file() else ""
    kb07 = KB07.read_text(errors="ignore") if KB07.is_file() else ""
    return read_profile(kb12=kb12, kb07=kb07, facts=facts)


def _render_and_check(new_html: str, page: Path, pdf: Path, fonts_parent: Path) -> int:
    page.parent.mkdir(parents=True, exist_ok=True)
    if not (fonts_parent / "fonts").exists() and (TEMPLATE_DIR / "fonts").exists():
        shutil.copytree(TEMPLATE_DIR / "fonts", fonts_parent / "fonts")
    page.write_text(new_html, encoding="utf-8")
    err = render(page, pdf)
    if err:
        print("render_cover: weasyprint failed (install it with: python3 -m pip install weasyprint): " + err)
        return 1
    pages = page_count(pdf)
    if pages is None:
        print(f"render_cover: {pdf} rendered, but its page count could not be read. NOT CHECKED: rasterize it and look.")
        return 3
    if pages != 1:
        print(f"render_cover: the PDF has {pages} pages; the letter must fit one page. Cut a paragraph and run this again.")
        return 1
    print(f"render_cover: {pdf} rendered, 1 page, {pdf.stat().st_size} bytes")
    return 0


def _signer_name(page_html: str, profile: dict) -> str:
    signer = re.search(r'<div class="name">(.*?)</div>', page_html, re.S)
    return html.unescape(signer.group(1)).strip() if signer else profile.get("name", "")


def main(argv) -> int:
    if argv[1:] == ["--selftest"]:
        return selftest()
    if len(argv) < 2 or argv[1].startswith("--"):
        print(__doc__)
        return 1
    d = Path(argv[1])
    d = d if d.is_absolute() else REPO / d
    meta = argv[argv.index("--meta") + 1] if "--meta" in argv and argv.index("--meta") + 1 < len(argv) else None
    answer = argv[argv.index("--answer") + 1] if "--answer" in argv and argv.index("--answer") + 1 < len(argv) else None
    cl = d / "cover-letter"
    note = cl / "cover-note.md"
    page = cl / "cover-letter.html"
    template = TEMPLATE_DIR / "cover-letter.html"

    if answer:
        q, body = answer_of(d, answer)
        if not body:
            print(f"render_cover: application.md's Draft answers have no item {answer} with text after its \u2192")
            return 1
        if not page.exists() and not template.exists():
            print(f"render_cover: no cover-letter.html here and no template at {template}")
            return 1
        profile = _load_profile()
        src = page.read_text() if page.exists() else template.read_text()
        try:
            if profile.get("name"):
                src = fill_header(src, profile)
            elif ">Your Name<" in src:
                raise ValueError("no name for the letterhead: fill in knowledge-base/00-facts.md (or run /setup)")
            src = _apply_meta(src, meta)
        except ValueError as e:
            print(f"render_cover: {e}")
            return 1
        esc = lambda t: html.escape(" ".join(t.split()), quote=False)
        paras = [x for x in re.split(r"\n\s*\n", body) if x.strip()]
        inner = f'<p class="salutation">{esc(q)}</p>\n\n' + "\n\n".join(f"<p>{esc(x)}</p>" for x in paras)
        new_html, n = re.subn(r'<p class="salutation">.*<p class="signoff">.*?</p>', lambda m: inner, src, flags=re.S)
        if n != 1:
            print('render_cover: could not find the <p class="salutation"> .. <p class="signoff"> block in cover-letter.html')
            return 1
        who = _signer_name(new_html, profile) or "Applicant"
        safe = lambda t: re.sub(r"\s+", " ", re.sub(r"[^\w &',.-]", "", t)).strip(" .")[:60]
        safe_q = safe(q) or f"Answer {answer}"
        if any(safe(answer_of(d, str(i))[0]).casefold() == safe_q.casefold() for i in range(1, 60) if str(i) != str(answer)):
            safe_q += f" ({answer})"  # another question starts with the same words: keep both files
        ans_dir = d / "answers"
        return _render_and_check(new_html, ans_dir / f"answer-{answer}.html", ans_dir / f"{who} - {safe_q}.pdf", ans_dir)

    if _cover_slot(d) == "none" and (not note.exists() or not body_of(note) or UNFILLED.search(body_of(note))):
        print(f"render_cover: {d.name} has `Cover slot: none`: no cover to render")
        return 0
    if not note.exists():
        print(f"render_cover: no {note}")
        return 1
    body = body_of(note)
    if not body:
        print("render_cover: cover-note.md has no body between its first two '---' lines")
        return 1
    if not page.exists() and not template.exists():
        print(f"render_cover: no cover-letter.html here and no template at {template}")
        return 1
    profile = _load_profile()
    src = page.read_text() if page.exists() else template.read_text()
    try:
        new_html = build_page(src, body, profile, meta)
    except ValueError as e:
        print(f"render_cover: {e}")
        return 1
    who = _signer_name(new_html, profile) or "Applicant"
    return _render_and_check(new_html, page, cl / f"{who} - Cover Letter.pdf", cl)


SAMPLE = """<!doctype html><style>@page { size: A4; margin: 0.75in 1in; } .name{font-weight:700}</style>
<div class="name">Your Name</div>
<div class="tagline">Your Title<br>A one-line description</div>
<div class="contact">
  +1 (555) 555-5555 <span class="sep">|</span>
  <a href="mailto:you@example.com">you@example.com</a>
</div>
<div class="contact where">Old City, ST</div>
<hr>
<div class="meta">Company &nbsp;&middot;&nbsp; Role &nbsp;&middot;&nbsp; Location</div>
<p class="salutation">Hi,</p>
<p>[Paragraph 1]</p>
<p class="signoff">Thanks,<br>Your name</p>
"""
FACTS_FILLED = """# 00-facts
## 1. Identity and contact
- **F-NAME** Jordan Rivera
- **F-CONTACT** Phone +1 (555) 010-2222. Email jordan@example.org
- **F-LINKS** Portfolio https://example.org/jordan. LinkedIn https://linkedin.com/in/jordan-rivera
- **F-TITLE** Registered Nurse
- **F-LOCATION** Dayton, OH
## 9. Machine block
```canonical-facts
exact: email | jordan@example.org
exact: title | Registered Nurse
```
"""
KB12_FILLED = "| First name | Jordan |\n| Last name | Rivera |\n| Email | jordan@example.com |\n| Phone | [ ] |\n| Portfolio / personal site | https://example.org/jordan |\n| LinkedIn | [ ] |\n| City and time zone | Dayton, OH, Central Time |\n"
KB07_FILLED = "```canonical-facts\nexact: title | Registered Nurse\n```\n"
KB12_BLANK = "| First name | [ ] |\n| Last name | [ ] |\n| Email | [ ] |\n"
BODY = "Hi Sam,\n\nYour clinic in Dayton is hiring for nights.\n\nMy work is at example.org/jordan and https://example.org/more, if useful.\n\nThanks,\nJordan Rivera"


def selftest() -> int:
    ok = True

    def expect(name, cond):
        nonlocal ok
        if not cond:
            ok = False
            print("SELFTEST FAIL:", name)

    def raises(fn):
        try:
            fn()
        except ValueError as e:
            return str(e)
        return ""

    p0 = read_profile(facts=FACTS_FILLED)
    expect("00-facts read", p0["name"] == "Jordan Rivera" and p0["title"] == "Registered Nurse"
           and p0["phone"] == "+1 (555) 010-2222" and p0["email"] == "jordan@example.org"
           and p0["site"] == "https://example.org/jordan" and p0["city"] == "Dayton, OH")

    p = read_profile(KB12_FILLED, KB07_FILLED)
    expect("KB-12/07 fallback read", p["name"] == "Jordan Rivera" and p["title"] == "Registered Nurse"
           and p["phone"] == "" and p["city"] == "Dayton, OH")

    out = build_page(SAMPLE, BODY, p, "Acme Clinic, Night Nurse, Dayton, OH")
    expect("letterhead filled", ">Jordan Rivera<" in out and "Registered Nurse" in out and "you@example.com" not in out and "555-5555" not in out)
    expect("city printed when filled", "Dayton, OH" in out and 'class="contact where"' in out)
    expect("the placeholder paragraph is gone", "[Paragraph" not in out and "Your name" not in out)
    expect("the closing is the note's own", "Thanks,<br>Jordan Rivera" in out and out.count('class="signoff"') == 1)
    expect("meta filled", "Acme Clinic" in out and "Night Nurse" in out and ">Company" not in out)
    expect("an unrecorded contact item is left out", "linkedin" not in out.lower())
    expect("the user's own site and any full URL are linked", 'href="https://example.org/more"' in out and 'href="https://example.org/jordan"' in out)

    # Stale header rebuilt even when >Your Name< is already gone.
    stale_html = out.replace("Dayton, OH", "Stale Town, ZZ").replace("jordan@example.com", "old@example.invalid")
    rebuilt = build_page(stale_html, BODY, p0, "Beta, Inc. \u00b7 Charge Nurse \u00b7 Columbus, OH")
    expect("stale header rebuilt on re-render", "old@example.invalid" not in rebuilt and "jordan@example.org" in rebuilt and "Stale Town" not in rebuilt)
    expect("middot meta preserves comma in company name", "Beta, Inc." in rebuilt and "Charge Nurse" in rebuilt and "Columbus, OH" in rebuilt)

    # show_location=False omits where div.
    no_loc = build_page(SAMPLE, BODY, p0, "Acme \u00b7 Nurse \u00b7 OH", show_location=False)
    expect("location omitted when show_location=False", 'class="contact where"' not in no_loc and "Dayton, OH" not in no_loc)

    # Empty city omits where div; later filled city restores it.
    p_no_city = dict(p0, city="")
    stripped = build_page(SAMPLE, BODY, p_no_city, "Acme \u00b7 Nurse \u00b7 OH")
    expect("location omitted when city blank", 'class="contact where"' not in stripped)
    restored = build_page(stripped, BODY, p0, "Acme \u00b7 Nurse \u00b7 OH")
    expect("location restored when city later filled", "Dayton, OH" in restored and 'class="contact where"' in restored)

    expect("a salutation is required", "greeting" in raises(lambda: to_html("Your clinic is hiring.\n\nThanks,\nSam Lee", "Sam Lee")))
    expect("a name-only last paragraph signs without a closing", '<p class="signoff">Sam Lee</p>' in to_html("Hi,\n\nA line.\n\nSam Lee", "Sam Lee"))
    expect("a closing with no name uses the recorded name", 'Best,<br>Sam Lee' in to_html("Hi,\n\nA line.\n\nBest,", "Sam Lee"))
    expect("a short title before the name never ends it",
           read_profile(facts="- **F-NAME** Gen. Mar\u00eda Garc\u00eda. Legal: same.")["name"] == "Gen. Mar\u00eda Garc\u00eda")
    expect("Na is a real name, none and n/a are not",
           read_profile(facts="- **F-NAME** Na Li")["name"] == "Na Li"
           and read_profile(kb12="| First name | Jin |\n| Last name | Na |\n")["name"] == "Jin Na"
           and read_profile(kb12="| First name | Jin |\n| Last name | n/a |\n")["name"] == "Jin")
    expect("no name anywhere is refused, with the fix", "00-facts.md" in raises(lambda: build_page(SAMPLE, BODY, read_profile(KB12_BLANK, ""), "A, B, C")))
    for none in ("none", "n/a", "None (I don't use one)"):
        q = read_profile(kb12=f"| First name | Robin |\n| Last name | Sample |\n| Email | robin@example.com |\n"
                              f"| Portfolio / personal site | {none} |\n| LinkedIn | {none} |\n",
                         facts=f"- **F-LINKS** {none}\n")
        expect(f"a link recorded as {none!r} never prints", not q["site"] and not q["linkedin"] and q["name"] == "Robin Sample")
    expect("a template note is refused", "placeholder" in raises(lambda: build_page(SAMPLE, "Hi,\n\n[Paragraph 1 goes here]\n\n[Your name]", p, "A, B, C")))
    expect("a missing company line is refused, with the fix", "--meta" in raises(lambda: build_page(SAMPLE, BODY, p, None)))
    expect("no owner of this script is hard-coded in the signoff", "Thanks,<br>Sam Lee" in to_html("Hi,\n\nA line.", "Sam Lee"))

    import contextlib
    import io
    with tempfile.TemporaryDirectory() as td:
        none_d = Path(td) / "slot-none"
        none_d.mkdir()
        (none_d / "application.md").write_text("# a\n- **Cover slot:** none\n", encoding="utf-8")
        unk_d = Path(td) / "slot-unknown"
        unk_d.mkdir()
        (unk_d / "application.md").write_text("# a\nCover slot: unknown\n", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            got = (main(["render_cover.py", str(none_d)]), main(["render_cover.py", str(unk_d)]))
        expect("Cover slot: none exits 0; unknown with no note exits 1", got == (0, 1))

        why_d = Path(td) / "why-us"
        why_d.mkdir()
        (why_d / "application.md").write_text(
            '# a\n## Draft answers\n'
            '7. **"License number"** \u2192 RN-12345\n'
            '8. **"Why Northwind Clinic?"** (file) \u2192 Your night team serves rural patients.\n\nI want to help cover that shift.\n'
            '9. **"Other"** \u2192 x\n### Sentence sources\n',
            encoding="utf-8",
        )
        expect("--answer 8 extracts question and two paragraphs",
               answer_of(why_d, "8") == ("Why Northwind Clinic?", "Your night team serves rural patients.\n\nI want to help cover that shift.")
               and answer_of(why_d, "5") == ("", ""))

    if shutil.which("weasyprint") or subprocess.run([sys.executable, "-c", "import weasyprint"], capture_output=True).returncode == 0:
        with tempfile.TemporaryDirectory() as td:
            page, pdf = Path(td) / "c.html", Path(td) / "c.pdf"
            page.write_text(out)
            err = render(page, pdf)
            if err is not None or not pdf.is_file():
                print(f"  render skipped (weasyprint is installed but did not render: {str(err).strip()[-120:]})")
            else:
                expect("a short letter is one page", page_count(pdf) == 1)
    else:
        print("  render skipped (weasyprint not installed)")
    print("render_cover selftest", "OK" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
