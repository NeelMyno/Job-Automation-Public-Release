#!/usr/bin/env python3
"""canon.py: the retired-claim checker. Guards the WELL, not just the door.

WHY THIS EXISTS
A career-automation repo generates outbound copy (resumes, cover letters, positioning notes)
from a knowledge base about you. When a fact changes (a project's real scope gets corrected, a
claim turns out to be an overclaim, a title turns out to map to the wrong job family), the fix
gets written in ONE place (a decision record, a knowledge-base file) and the retired wording is
expected to disappear everywhere else. It doesn't, by default. Markdown and HTML get copied,
pasted, and reworded constantly, and a retired claim has a way of surviving in a sibling file, a
stale bullet, or a résumé PDF nobody re-checked.

A checker that only reads outbound application copy is not enough, because that copy is
*generated from* the knowledge base. If the retired claim is still live at the source, a
per-dossier check just keeps catching the same defect at the door while the well stays poisoned.
This file checks the source surfaces directly: the knowledge base, the résumé, and this repo's
own instruction files.

THE HARD PART: assertion vs prohibition
A naive substring search is wrong, because the retired string appears constantly in CORRECT text
too: a prohibition ("never say X"), a documented correction ("X is retired; say Y instead"), a
historical record of the mistake itself. A checker that flags every occurrence fires mostly on
correct work, and a linter that cries wolf gets turned off within a week.

So every hit is classified:
  * NEGATED:   a negation marker sits in the line or the window immediately before it. The text
                is telling you NOT to say the thing. Allowed, silently.
  * ASSERTED:  no negation, or the line carries an assertion marker ("Résumé-ready:", "Say:",
                "Use this line") that OVERRIDES any nearby negation, because a line labelled as
                ready-to-paste copy is copy that WILL get pasted, whatever the surrounding prose
                warns.

THE OTHER HARD PART: one claim has infinite spellings
A line-oriented ASCII regex guards exactly one spelling of a claim. In ordinary use, no exotic
attack required, a retired claim keeps reappearing through mundane text transformations:

    line split          a claim that wraps across a markdown line break
    HTML interpolation  a bold/em/anchor tag landing mid-phrase
    HTML entity         `&nbsp;` where the source had a literal space
    unicode dashes      a smart editor substituting a hyphen for an en dash or non-breaking hyphen
    zero-width          an invisible character, pasted in from another document, sitting inside a word
    confusable letters  a Cyrillic or Greek letter that renders pixel-identical to its Latin lookalike
    fullwidth           a fullwidth punctuation mark from an IME or a paste from CJK-adjacent text
    whitespace slack    a doubled space, or a trailing "+" where the pattern expected bare digits

None of these is exotic. Every one is something a human, an editor, or a paste from another
document produces by accident. A checker that only guards the canonical spelling is a checker
that passes the moment the copy is touched, which is exactly when it matters most.

So every file is matched through a NORMALISED VIEW (see `normalise()`):
    * HTML tags stripped: inline tags (`<b>`, `<em>`, `<a>`) close up, block tags (`<li>`, `<p>`)
      become a space, so a word boundary at a block-tag join is preserved;
    * HTML entities decoded (`&nbsp;` -> space, `&amp;` -> `&`);
    * invisibles deleted (zero-width space/joiner, word joiner, BOM, soft hyphen);
    * every unicode dash -> `-`, every unicode space -> ` `, fullwidth ASCII -> ASCII;
    * confusable Cyrillic/Greek letters folded to Latin;
    * ALL whitespace (newlines included) collapsed to one space.

Every normalised character keeps a pointer back to its source offset, so a finding still reports
the ORIGINAL line number and the ORIGINAL text. The classification logic is unchanged by
normalisation:

    * the before-window still CLAMPS to the line the match starts on, and the after-window to the
      line it ends on. That clamp is load-bearing: collapsing newlines is what closes the
      line-split bypass, but letting the CONTEXT windows collapse across lines too would let an
      unrelated correction on a neighbouring line excuse an assertion on this one.
    * an ASSERTION label is read from the normalised text, so a marked-up "**Résumé-<b>ready</b>:**"
      still counts, but only on the lines the match itself spans, deliberately not extended to a
      preceding line, since "Use this line: ..." followed by "Never say ... on the next line" is a
      legitimate and common markdown shape.

SCOPE: stated out loud, because a silent scope is a lie by omission
SCANNED (the live surfaces an agent generates copy from): see `SCAN_GLOBS` below.
NOT SCANNED, deliberately:
    ops/**            immutable history. Decision records legitimately quote the strings they
                      retired, as part of documenting the retirement.
    applications/**   per-application outbound copy is a separate concern; a dedicated
                      claim-verification tool, if you have one, owns that surface. `sources/`
                      subfolders are verbatim snapshots, and editing one to make a check pass is
                      forgery.
    gitignored files  scratch and disposable generated output (for example a generated outreach
                      bundle that copies dossier text). Skipped by the default sweep only; a path
                      named on the command line is always scanned, ignored or not.

USAGE
    python3 scripts/canon.py                # check every live surface   -> exit 1 on any finding
    python3 scripts/canon.py <path> ...     # check specific files (used by the PostToolUse hook)
    python3 scripts/canon.py --selftest     # prove the detection machinery still catches its
                                             # bypass classes, against fictional example claims
    python3 scripts/canon.py --list         # print the registry
"""

from __future__ import annotations

import bisect
import html as _html
import re
import sys
from dataclasses import dataclass
from pathlib import Path

if __name__ == "__main__" and "--selftest" in sys.argv:
    import voice_check
    voice_check.selftest_in_sandbox(__file__)

REPO = Path(__file__).resolve().parents[1]

# THE REGISTRY
# One entry per retired claim about YOU: a fact, framing, or number that used to be true (or used
# to be your best phrasing) and has since been corrected. `pattern` is a case-insensitive regex,
# matched against the NORMALISED view of the text (see `normalise()` below), so it catches the
# claim however it's spelled, tagged, or pasted.
#
# Entry schema:
#   {
#       "id":       "short-kebab-id",     # stable identifier; referenced by canon:allow escapes
#       "pattern":  r"...",                # case-insensitive regex, matched against normalised text
#       "why":      "...",                 # the decision that retired this claim
#       "instead":  "...",                 # the wording that IS true; a rule that says "no"
#                                           # without saying "what then" just gets argued with
#       "scope":     "substring",          # optional: only checked on paths containing this
#       "scope_any": ("a/", "b/"),         # optional: only checked on paths containing ANY of these
#   }
#
# TO ADD ONE: the moment you correct or retire a claim about yourself, add an entry here IN THE
# SAME COMMIT as the correction. That is the whole point of this file: the registry is how a
# decision propagates instead of quietly evaporating everywhere except the one place you fixed it.

RETIRED: list[dict] = []

# Context classification

# Negation must be ABOUT the retired string, not merely on the same line. A checker that matched
# any "not" anywhere in the line would MISS defects where the "not" belongs to a different clause
# than the one asserting the retired claim (fictional examples):
#   "Night-shift lead is now my official title, not a temporary role"   <- "not" negates
#                                         *temporary role*, and the sentence asserts the claim
#   "Title reflects current reality (Senior Accountant, not "Staff Accountant")"
#   "a store that runs on trust ("the friendliest checkout in town"), owner, not manager"
# Each would be suppressed by a "not" from a different clause. Hence: a window, not a line.
LOOKBACK_CHARS = 80   # "never say X", "Drop X", "they are NOT X", "Delete X everywhere"
LOOKAHEAD_CHARS = 40  # only for strong retirement verbs: "X is RETIRED", "X: superseded"

NEGATION = re.compile(
    # Plain "no" earns its place: `- No "friendliest checkout in town" slogan.` is a prohibition,
    # and the 80-char before-window keeps it from excusing unrelated prose.
    # The lookarounds exclude hyphen-joined compounds: `owner-not-manager` is an identity, not a
    # negation, and an embedded "not" like that could hide a slogan survivor from this checker.
    #
    # "instead of" / "rather than" and "correct(s|ed|ion)" used to sit in this list as bare
    # markers, and both turned out to excuse an ASSERTION instead of a retraction:
    #   "Instead of paper charts, I set up the whole ward's digital records alone." asserts the
    #   retired claim (set up the records alone) in a LATER clause; a bare "instead of" earlier
    #   in the sentence would wrongly excuse it.
    #   "The correction here is that the audit closed with zero findings." asserts the retired
    #   claim while wearing the word "correction"; a bare "correct*" would wrongly excuse it.
    # Both are re-added below as NARROWER checks that require the retired claim to actually be
    # the thing being retracted (`_INSTEAD_OF`, `_corrected_with_cue`), not just nearby vocabulary.
    r"(?<![-\w])(?:never|not|no|no longer|nowhere|drop(?:ped|s)?|delete[sd]?|retire[sd]?|forbidden|"
    r"banned?|blocklist(?:ed)?|avoid|supersed(?:e|ed|es)|"
    r"wrong|incorrect|do not|don't|must not|cannot|false|fabricat\w*|"
    # "old" is narrowed to old *wording*, never old *things*. A bare "the old" would suppress an
    # invented claim like "The old inventory sheet double-counted every return": the sheet was
    # genuinely old; the claim about it was invented.
    r"stop saying|off the r[ée]sum[ée]|old (?:figure|number|line|wording|framing|metric|claim)s?|"
    r"former|previously|used to)(?![-\w])|[⛔❌]|~~",
    re.I,
)
# 🔴 is deliberately NOT a negation marker. This repo may use it as an ALERT/emphasis marker on a
# line that emphasises a *retired* rule itself; treating it as negation would hide exactly that.

STRONG_RETIREMENT = re.compile(
    r"\b(?:retired?|superseded?|forbidden|banned|deprecated|removed|dead|obsolete|"
    r"fabricat\w*|not real|historical record)\b|[⛔❌]|~~", re.I
)

# "correct*" excuses a retired claim only when the same window ALSO carries a corroborating cue:
# the shape of a real correction note (a date, an ADR-style reference, "old", "instead", or the
# quoted old claim itself). Without a cue, "correction/corrected" is being used to ASSERT the claim
# while dressed as a retraction, not to retract it.
_CORRECT_MARKER = re.compile(r"\bcorrect(?:s|ed|ion)?\b", re.I)
_CORRECTION_CUE = re.compile(r"ADR-\d{4}|20\d\d|\bold\b|\binstead\b|[\"“'][^\"”']+[\"”']", re.I)


def _corrected_with_cue(window: str) -> bool:
    return bool(_CORRECT_MARKER.search(window)) and bool(
        _CORRECTION_CUE.search(window) or STRONG_RETIREMENT.search(window))

# "instead of X" / "rather than X" rejects X, but only when X is its IMMEDIATE object. Anchored
# to the END of the before-window with no comma between, so "instead of the old approach, I built
# X" excuses the OLD approach (its true object) while "Instead of a plain answer, I built X"
# does NOT excuse X, which sits in a later, separate clause.
_INSTEAD_OF = re.compile(r"\b(?:instead\s+of|rather\s+than)\b[^,\n]{0,25}$", re.I)

# The explicit escape hatch. Heuristics handle the ordinary "never say X" idioms; this covers the
# rest: a section-level supersession banner too far above to see, a quotation of the retired claim
# in a record, a legitimate homonym. It is deliberately NOT a bare "ignore":
#   * it must NAME the rule it silences, so it cannot blanket-suppress a future rule; and
#   * it must carry a reason, because a silent suppression is the same lie by omission this whole
#     file exists to stop.
# Audit every escape in the repo with:  grep -rn 'canon:allow' --include=*.md .
#
# One escape may name SEVERAL rule-ids as a comma list: a single DO-NOT-SAY line legitimately
# quotes a whole family of related retired claims at once ("don't say X, Y, or Z") and needs each
# one excused. A single id is just a one-element list, so this stays backward-compatible.
ALLOW = re.compile(r"<!--\s*canon:allow\s+([a-z0-9-]+(?:\s*,\s*[a-z0-9-]+)*)\s*(?:\u2014|--|-)\s*(.+?)-->", re.I)

# ...UNLESS the line is labelled as copy meant to be used. A line that says "Résumé-ready:" is a
# line an agent will paste, no matter what the paragraph above it warns. This override is the
# specific thing that catches a retired claim hiding on an assertion-labelled line.
_PROHIBITION_LINE = re.compile(
    r"^[\s>|#*_\-+\d.]*(?:\*\*|__)?\s*(?:don'?t|do\s+not|never|avoid)\s+(?:say|use|claim|write)\b"
    r"|^[\s>|#*_\-+\d.]*(?:\*\*|__)?\s*(?:don'?t\s+say|never\s+say|not|never|avoid|banned)\s*(?:\*\*|__)?\s*[.:]",
    re.I,
)

ASSERTION = re.compile(
    r"(?:r[ée]sum[ée][- ]ready|resume[- ]ready|ready to use|use this line|copy this|"
    r"the line to (?:use|print)|(?<!never )(?<!not )(?<!n't )say\s*:)",
    re.I,
)

# NORMALISATION: guard the CLAIM, not one spelling of it. See the module docstring for the
# eight bypass classes this normalisation closes.
#
# Design constraint: every normalised character must remember where it came from, because a
# finding that cannot name the ORIGINAL line number is not actionable. So this is a hand-rolled
# left-to-right pass rather than `unicodedata.normalize` + `html.unescape`: those give you a
# string with no offset map, and a finding at "normalised offset 4127" is useless to a human.

# Inline tags close up (`<b>Wid</b>get` IS "Widget"); everything else becomes a space, so
# `<li>2024</li><li>1 million active users` keeps the `\b` in front of 1. An unknown tag is treated as
# block-level, the conservative choice, since joining across it could destroy a word boundary.
INLINE_TAGS = {
    "a", "abbr", "b", "bdi", "bdo", "big", "cite", "code", "data", "del", "dfn", "em", "font",
    "i", "ins", "kbd", "mark", "q", "rp", "rt", "ruby", "s", "samp", "small", "span", "strike",
    "strong", "sub", "sup", "time", "tt", "u", "var", "wbr",
}
TAG = re.compile(r"</?([A-Za-z][A-Za-z0-9]*)[^<>]*>")
# `&nbsp;` `&#8209;` `&#x2011;` `&amp;`. The trailing `;` is required, so "R&D" is left alone.
ENTITY = re.compile(r"&(?:#[0-9]{1,7}|#[xX][0-9A-Fa-f]{1,6}|[A-Za-z][A-Za-z0-9]{1,31});")

# Invisible. Deleted outright: that is what a reader sees, so it is what the checker must see.
# Written as escapes, not glyphs, because a table of invisible characters that you cannot see in
# the source is a table nobody can audit.
INVISIBLE = set(
    "​"   # ZERO WIDTH SPACE            <- e.g. `auto-de​ploy`
    "‌‍⁠﻿"               # ZWNJ, ZWJ, WORD JOINER, BOM
    "­"   # SOFT HYPHEN (renders as nothing except at a line break)
    "͏᠎⁡⁢⁣⁤"
)
# Every dash a word processor, a smart-quote setting, or a paste from Word can produce.
DASHES = set(
    "‐"   # HYPHEN                      <- proven bypass
    "‑"   # NON-BREAKING HYPHEN         <- proven bypass
    "\u2013"   # EN DASH                     <- proven bypass
    "‒\u2014―"                     # FIGURE DASH, EM DASH, HORIZONTAL BAR
    "−⁃˗֊᠆"         # MINUS SIGN, HYPHEN BULLET, MODIFIER, ARMENIAN, MONGOLIAN
    "﹘﹣－"                     # SMALL EM DASH, SMALL HYPHEN-MINUS, FULLWIDTH HYPHEN
)
QUOTES = {**{c: "'" for c in "‘’‚‛′‵´"},
          **{c: '"' for c in "“”„‟″‶«»"}}

# Confusable folding. These are the codepoints that render identically to a Latin letter in the
# fonts this repo's files are read in: `аuto-deploy` (Cyrillic a) is invisible to a human reviewer
# AND to an ASCII regex, which is the worst combination a checker can have.
_CYR_UP, _LAT_UP = "АВЕКМНОРСТУХІЈЅԚԜЁ", "ABEKMHOPCTYXIJSQWE"
_CYR_LO, _LAT_LO = "аеорсухіјѕԛԝё", "aeopcyxijsqwe"
_GRK_UP, _GLAT_UP = "ΑΒΕΖΗΙΚΜΝΟΡΤΥΧ", "ABEZHIKMNOPTYX"
_GRK_LO, _GLAT_LO = "αορικντυχε", "aopikvtuxe"
CONFUSABLE = {}
for _src, _dst in ((_CYR_UP, _LAT_UP), (_CYR_LO, _LAT_LO), (_GRK_UP, _GLAT_UP), (_GRK_LO, _GLAT_LO)):
    assert len(_src) == len(_dst), "confusable table is misaligned"
    CONFUSABLE.update(dict(zip(_src, _dst)))


def _map_char(c: str) -> str | None:
    """One source character -> its normalised form, or None to delete it."""
    if c in INVISIBLE:
        return None
    if c.isspace():
        return " "          # collapsed downstream; newlines included, which is the point
    o = ord(c)
    if 0xFF01 <= o <= 0xFF5E:
        return chr(o - 0xFEE0)   # fullwidth ASCII: `example．com` -> `example.com`
    if c in DASHES:
        return "-"
    return QUOTES.get(c) or CONFUSABLE.get(c) or c


def normalise(text: str) -> tuple[str, list[int]]:
    """Return (normalised text, src[i] = source offset of normalised char i).

    `src` is monotonically non-decreasing, which is what lets `bisect` map a match back to its
    original line. Deleted characters emit nothing; expanded ones (an entity decoding to several
    characters) all point at the entity's own start offset.
    """
    out: list[str] = []
    src: list[int] = []

    def emit(s: str, at: int) -> None:
        for ch in s:
            if ch == " ":
                if not out or out[-1] == " ":
                    continue     # collapse runs, and never lead with whitespace
                out.append(" ")
            else:
                out.append(ch)
            src.append(at)

    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "<":
            # Comment delimiters vanish but the comment BODY is still scanned. Dropping the body
            # would quietly stop guarding it, and a retired claim parked in a comment is one
            # uncomment away from being asserted.
            if text.startswith("<!--", i):
                i += 4
                continue
            m = TAG.match(text, i)
            if m:
                if m.group(1).lower() not in INLINE_TAGS:
                    emit(" ", i)
                i = m.end()
                continue
        elif c == "-" and text.startswith("-->", i):
            i += 3
            continue
        elif c == "&":
            m = ENTITY.match(text, i)
            if m:
                emit("".join(_map_char(x) or "" for x in _html.unescape(m.group(0))), i)
                i = m.end()
                continue
        mapped = _map_char(c)
        if mapped is not None:
            emit(mapped, i)
        i += 1
    return "".join(out), src


def line_starts(text: str) -> list[int]:
    """Source offset of every line start. `text.split('\\n')` indexes 1:1 against this."""
    starts = [0]
    pos = text.find("\n")
    while pos != -1:
        starts.append(pos + 1)
        pos = text.find("\n", pos + 1)
    return starts


SCAN_GLOBS = [
    "knowledge-base/**/*.md",
    "resume/*.html",
    "resume/*.md",
    "CLAUDE.md",
    "STRUCTURE.md",
    "README.md",
    "docs/DESIGN.md",
    ".claude/commands/*.md",
    ".claude/rules/*.md",          # path-scoped law files (the application protocol lives here)
    ".claude/workflows/*.js",
    # Project reservoir text files (nested repos and non-NN loose files stay excluded via _projects_ok).
    "projects/*.md",
    "projects/_shared/*.md",
    "projects/*/[0-9][0-9]-*.md",
]

# Unsent dossiers' outbound files, read for `unsent_only` registry entries only.
DOSSIER_GLOBS = [
    "applications/*/cover-letter/cover-letter.html",
    "applications/*/cover-letter/cover-note.md",
    "applications/*/resume/resume.html",
    "applications/*/application.md",
]

# Never scanned. See the module docstring for why each is here.
EXCLUDE_PARTS = ("/ops/", "/applications/", "/source-material/", "/archive/", "/.git/")

# Employer-authored text that happens to live inside a scanned folder, e.g. a saved JD or a
# tracker file that quotes a company's own listing verbatim. A rule about how YOU describe your
# own work must never fire on how a company describes theirs. Starts empty; add a file here the
# moment you find one that needs the exclusion.
_PROJ_NUMBERED = re.compile(r"^\d\d-[^/]*\.md$")


def _projects_ok(parts: list[str]) -> bool:
    """`parts` = path components after `projects/`."""
    if len(parts) == 1:
        return parts[0].endswith(".md")
    if len(parts) == 2 and parts[0] == "_shared":
        return parts[1].endswith(".md")
    if len(parts) == 2:
        return bool(_PROJ_NUMBERED.match(parts[1]))
    return False


EXCLUDE_FILES: tuple[str, ...] = (
    "projects/CLAIMS-MANIFEST.md",
)


@dataclass
class Finding:
    path: str
    line_no: int
    rule_id: str
    text: str
    why: str
    instead: str

    def render(self) -> str:
        snippet = self.text.strip()
        if len(snippet) > 150:
            snippet = snippet[:147] + "..."
        return (
            f"  {self.path}:{self.line_no}  [{self.rule_id}]\n"
            f"      says:    {snippet}\n"
            f"      why:     {self.why}\n"
            f"      instead: {self.instead}"
        )


_DOSSIER_SURFACE = re.compile(
    r"(?:^|/)(?:cover-letter/[^/]+\.(?:html|md)|resume/[^/]+\.(?:html|md|pdf)|application\.md)$"
)
_SENT_OR_DEAD = ("applied", "interview", "offer", "rejected", "ghosted", "passed", "withdrawn")
_TRACKER_STATUS: dict | None = None


def _rel_parts(p: Path) -> tuple[str, ...]:
    try:
        return Path(p).resolve().relative_to(REPO.resolve()).parts
    except ValueError:
        return Path(p).parts


def _dossier_of(rel: str) -> str | None:
    """The dossier folder name of `applications/<d>/...` or `<d>/...`, else None."""
    parts = rel.replace("\\", "/").lstrip("/").split("/")
    if len(parts) >= 3 and parts[0] == "applications":
        return parts[1]
    if len(parts) >= 2 and not parts[0].startswith(".") and (REPO / "applications" / parts[0]).is_dir():
        return parts[0]
    return None


def _dossier_path(p: Path) -> str | None:
    """`applications/<d>/<surface>` for a dossier cover, resume or application.md (never sources/)."""
    parts = _rel_parts(p)
    rel = "/".join(parts)
    if rel.startswith("applications/") and "/sources/" not in rel and _DOSSIER_SURFACE.search(rel) \
            and _dossier_of(rel):
        return rel
    return None


def _tracker_status(folder: str) -> str | None:
    global _TRACKER_STATUS
    if _TRACKER_STATUS is None:
        _TRACKER_STATUS = {}
        try:
            t = (REPO / "pipeline" / "tracker.html").read_text(encoding="utf-8")
        except Exception:
            t = ""
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import records
        for row in records.load_tracker(t, use_node=False).apps if t else []:
            f = records.folder_of(row)
            if f and row.get("status"):
                _TRACKER_STATUS[f.split("/", 1)[1]] = records.s(row["status"])
    return _TRACKER_STATUS.get(folder)


def _unsent(folder: str | None) -> bool:
    if not folder:
        return False
    app = REPO / "applications" / folder / "application.md"
    try:
        if re.search(r"(?m)^## SUBMITTED", app.read_text(encoding="utf-8", errors="replace")):
            return False
    except OSError:
        pass
    return _tracker_status(folder) not in _SENT_OR_DEAD


def _excluded(p: Path) -> bool:
    if _dossier_path(p):
        return False  # read for `unsent_only` entries only
    parts = _rel_parts(p)
    s = "/" + "/".join(parts).lstrip("/")
    if any(part in s for part in EXCLUDE_PARTS):
        return True
    if parts and parts[0] == "projects" and not _projects_ok(list(parts[1:])):
        return True
    return any(s.endswith("/" + f) for f in EXCLUDE_FILES)


def scan_text(rel: str, text: str, only_unsent: bool = False) -> list[Finding]:
    """Classify every retired-string hit in one file as NEGATED (fine) or ASSERTED (a finding).

    `only_unsent` limits the registry to its `unsent_only` entries (used when sweeping dossiers).

    Matching happens against `normalise(text)`, a whitespace-collapsed, tag-stripped,
    unicode-folded view, so a claim is caught however it is spelled. Every window the
    classification uses is then mapped back onto the ORIGINAL lines, so nothing about the
    assertion-vs-prohibition logic changed shape.
    """
    out: list[Finding] = []
    lines = text.split("\n")          # split, not splitlines: indexes 1:1 against `starts`
    norm, src = normalise(text)
    starts = line_starts(text)

    def line_of(offset: int) -> int:
        return bisect.bisect_right(starts, offset) - 1

    def norm_at(offset: int) -> int:
        """First normalised index whose source offset is >= `offset` (src is monotone)."""
        return bisect.bisect_left(src, offset)

    dossier_file = _dossier_of(rel) is not None and _DOSSIER_SURFACE.search(rel) is not None
    for entry in RETIRED:
        scope = entry.get("scope")
        if scope and scope not in rel:
            continue
        if entry.get("unsent_only") and not (dossier_file and _unsent(_dossier_of(rel))):
            continue
        if only_unsent and not entry.get("unsent_only"):
            continue
        scope_any = entry.get("scope_any")
        if scope_any and not any(s in rel for s in scope_any):
            continue
        rx = re.compile(entry["pattern"], re.I)
        reported: set[int] = set()    # one finding per (rule, line), as before

        for m in rx.finditer(norm):
            # Map the match back onto the original file.
            first = line_of(src[m.start()])
            last = line_of(src[m.end() - 1]) if m.end() > m.start() else first
            if first in reported:
                continue
            spanned = lines[first:last + 1]

            # The line window, in normalised coordinates. 🔴 The before-window CLAMPS to the line
            # the match starts on and the after-window to the line it ends on. Collapsing newlines
            # is what closes the line-split bypass, but letting the windows collapse with them
            # would hand the previous line's vocabulary an excuse for this line's claim.
            lo = norm_at(starts[first])
            hi = norm_at(starts[last + 1]) if last + 1 < len(starts) else len(norm)

            # Explicit, named, reasoned escape, checked before anything else. See ALLOW.
            # Read from the RAW lines: the escape is a literal comment a human wrote, and it is
            # honoured on any line the match touches. The comma-list form means this entry's id
            # only needs to be ONE of the names in the escape, not the only one.
            if any((a := ALLOW.search(rl))
                   and entry["id"] in {i.strip() for i in a.group(1).lower().split(",")}
                   for rl in spanned):
                continue

            # An "assertion" label beats every excuse: a line marked Résumé-ready is copy meant
            # to be pasted, whatever the paragraph around it warns. Read from the NORMALISED text,
            # so `**Résumé-<b>ready</b>:**` still counts.
            if ASSERTION.search(norm[lo:hi]):
                out.append(Finding(rel, first + 1, entry["id"], " ⏎ ".join(spanned),
                                   entry["why"], entry["instead"]))
                reported.add(first)
                continue

            # (1) Negation immediately BEFORE the match: "never say X", "Drop X", "NOT X".
            before = norm[max(lo, m.start() - LOOKBACK_CHARS):m.start()]
            # (2) A STRONG retirement verb just AFTER: "X is RETIRED", "X: superseded".
            #     Generic "not" is deliberately excluded here: "official title, not a temporary
            #     role" negates *temporary role* and asserts the retired claim.
            #
            #     🔴 The window STOPS at the first clause boundary, and that is not a nicety.
            #     A retirement verb 40 chars later can belong to a COMPLETELY DIFFERENT retired
            #     claim, inside a parenthetical; excusing THIS claim on THAT verb's word alone
            #     is adjacent-verification laundering performed by the tool built to prevent it.
            #     A retirement verb only excuses the claim it is attached to, so a new clause ends
            #     its reach.
            after_raw = norm[m.end():min(hi, m.end() + LOOKAHEAD_CHARS)]
            # A retirement verb in the trailing text excuses this claim ONLY if that text is about
            # THIS claim. The discriminator: does the trailing text name a DIFFERENT retired claim?
            names_other = any(
                re.search(o["pattern"], after_raw, re.I)
                for o in RETIRED if o["id"] != entry["id"]
            )
            after = "" if names_other else after_raw
            # (3) A correction banner on one of the two preceding non-blank lines.
            #     A TABLE ROW is never a banner for the row beneath it: it is a sibling record
            #     about a different subject.
            in_table = lines[first].lstrip().startswith("|")
            banner = ""
            j, taken = first - 1, 0
            while j >= 0 and taken < 2:
                if lines[j].strip():
                    if not (in_table and lines[j].lstrip().startswith("|")):
                        banner += lines[j] + "\n"
                    taken += 1
                j -= 1

            # The banner must be a genuine CORRECTION banner, not merely a nearby word. A bare
            # "removed" or "NOT real" on a neighbouring line, about a completely different
            # subject, can excuse a real defect if allowed to. So a banner now also needs an ADR
            # reference or a date: the shape of an actual correction note, not an accident of
            # vocabulary.
            banner_ok = bool(STRONG_RETIREMENT.search(banner)) and bool(
                re.search(r"ADR-\d{4}|20\d\d-\d\d-\d\d", banner)
            )
            # A SAME-LINE correction banner. A record note can carry both its correction and the
            # quoted old value in ONE sentence ("the files now carry the corrected dates (…).
            # What was actually sent said '…'"), so the correcting words sit on the match's own
            # line, BEFORE the match, past the 80-char before-window. Held to the SAME bar as a
            # preceding-line banner: either STRONG_RETIREMENT plus an ADR/date, or a `correct*`
            # marker with a corroborating cue. Outbound copy does not cite an ADR before asserting
            # a claim, so this excuses documentation records, never fresh assertions.
            line_prefix = norm[lo:m.start()]
            same_line_banner = (
                (bool(STRONG_RETIREMENT.search(line_prefix))
                 and bool(re.search(r"ADR-\d{4}|20\d\d-\d\d-\d\d", line_prefix)))
                or _corrected_with_cue(line_prefix)
            )
            excused = (
                NEGATION.search(before)
                or STRONG_RETIREMENT.search(after)
                or banner_ok
                or same_line_banner
                # a "correction" in the before-window, but ONLY if it cites what it corrects:
                # an assertion dressed as a correction no longer excuses on the bare word alone.
                or _corrected_with_cue(before)
                # "instead of / rather than <match>" excuses ONLY when the retired claim is its
                # immediate object (within 25 chars, no clause boundary), never a later clause.
                or _INSTEAD_OF.search(before)
                # A line opening with a prohibition label ("Don't say:", "Never say:", "Avoid:", "Banned:")
                # excuses items past the 80-char lookback window.
                or _PROHIBITION_LINE.match(lines[first])
            )
            if excused:
                continue  # documenting the ban, not committing it
            out.append(Finding(rel, first + 1, entry["id"], " ⏎ ".join(spanned),
                               entry["why"], entry["instead"]))
            reported.add(first)
    return out


SKIPPED: list[str] = []   # files handed to us that we could NOT read. Never silently.
STAMPED: list[str] = []   # projects/ files stamped OUTDATED at the top. Listed, never silent.

_STAMP = re.compile(r"^\W{0,6}OUTDATED\b", re.M)
_STAMP_CITES = re.compile(r"superseded\s+by|ADR-\d{4}|00-facts", re.I)


def _stamped_outdated(rel: str, text: str) -> bool:
    if not rel.startswith("projects/"):
        return False
    head = "\n".join(text.split("\n")[:12])
    return any(_STAMP_CITES.search(ln) for ln in head.split("\n") if _STAMP.search(ln))


def scan_paths(paths: list[Path]) -> list[Finding]:
    """Scan the readable files, and RECORD the ones we could not read.

    Printing "CLEAN: no retired claim is asserted" for a file this checker silently refused to
    open manufactures exactly the false confidence it exists to end. It cannot read a PDF (that
    is fine and honest), but it must say so, not report CLEAN for a file it never opened.
    """
    global SKIPPED, STAMPED
    SKIPPED = []
    STAMPED = []
    findings: list[Finding] = []
    for p in paths:
        if _excluded(p):
            continue
        if not p.is_file():
            SKIPPED.append(f"{p} (not a file)")
            continue
        if p.suffix.lower() not in (".md", ".html", ".js", ".txt", ".py"):
            SKIPPED.append(f"{p} ({p.suffix or 'no extension'} is not a text format this reads)")
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        try:
            rel = str(p.resolve().relative_to(REPO))
        except ValueError:
            rel = str(p)
        if _stamped_outdated(rel, text):
            STAMPED.append(rel)
            continue
        findings.extend(scan_text(rel, text, only_unsent=bool(_dossier_path(p))))
    return findings


def _gitignored(rels: list[str]) -> set[str] | None:
    """The subset of repo-relative paths git ignores, or None if git could not answer.

    None means "unknown", and the caller then scans everything: a broken or missing git must
    never shrink the scope silently.
    """
    if not rels:
        return set()
    import subprocess
    try:
        r = subprocess.run(["git", "-C", str(REPO), "check-ignore", "--stdin"],
                           input="\n".join(rels), capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode not in (0, 1):            # 1 = none ignored; anything else is an error
        return None
    return {ln.strip() for ln in r.stdout.splitlines() if ln.strip()}


def live_surface() -> list[Path]:
    """Every file under SCAN_GLOBS, minus EXCLUDE_*, minus anything git ignores.

    Gitignored files are not live surfaces: they are scratch or disposable generated output.
    A generated bundle that copies dossier text can otherwise flood the sweep with findings
    whose real home is checked by another gate. A file named explicitly on the command line
    (the PostToolUse hook) is still scanned, ignored or not.
    """
    seen: dict[str, Path] = {}
    for g in SCAN_GLOBS:
        for p in REPO.glob(g):
            if p.is_file() and not _excluded(p):
                seen[str(p.resolve())] = p
    for g in DOSSIER_GLOBS:
        for p in REPO.glob(g):
            if p.is_file() and _dossier_path(p) and _unsent(_dossier_of(_dossier_path(p))):
                seen[str(p.resolve())] = p
    rel = {str(p.resolve().relative_to(REPO)): k for k, p in seen.items()}
    ignored = _gitignored(sorted(rel))
    if ignored:
        for r in ignored:
            seen.pop(rel.get(r, ""), None)
    return sorted(seen.values())


# Self-test: every rule must catch the claim it exists for, and must NOT fire on the correct
# wording that legitimately sits beside it. A test that only proves the happy path is not a test;
# a rule with no negative control is a false-positive generator.
#
# RETIRED ships EMPTY (above); there is nothing of yours to test until you add your own entries.
# To prove the DETECTION MACHINERY itself still works (normalisation, the eight unicode-bypass
# classes, the assertion/negation/banner classifier), the selftest below temporarily registers a
# handful of CLEARLY FICTIONAL example claims, runs CASES against them, then restores RETIRED to
# empty. These example entries are never present outside `--selftest`.

_EXAMPLE_RETIRED: list[dict] = [
    {
        "id": "example-solo-build",
        "pattern": r"built\s+the\s+entire\s+platform\s+solo",
        "why": "(fictional, --selftest only) a corrected overclaim: the platform had a team.",
        "instead": "describe the specific piece you actually owned",
    },
    {
        "id": "example-user-count",
        "pattern": r"\b1\s*million\s*\+?\s*active\s*users\b",
        "why": "(fictional, --selftest only) a corrected/fabricated metric.",
        "instead": "the real, sourced number, or no number claim at all",
    },
    {
        "id": "example-auto-deploy",
        "pattern": r"\bauto-deploy\b",
        "why": "(fictional, --selftest only) a retired feature name.",
        "instead": "the current, correct feature name",
    },
    {
        "id": "example-old-codename",
        "pattern": r"\bProject Nightingale\b",
        "scope_any": ("case-studies/", "portfolio/"),
        "why": "(fictional, --selftest only) an internal codename retired from public-facing "
               "surfaces only; it may still appear in private planning notes.",
        "instead": "the shipped product name",
    },
    {
        "id": "example-understated-count",
        # A rule can carry a lookbehind so the TRUE neighbouring wording never fires:
        # "one integration" is retired, "more than one integration" is correct.
        "pattern": r"(?<!than )\b(?:one|only)\s+integration\b",
        "why": "(fictional, --selftest only) the product ships several integrations; "
               "'its one integration' understates it.",
        "instead": "\"its integrations include ...\"",
    },
]

CASES: list[tuple[str, str, str, bool]] = [
    # (label, fake-path, text, should_flag)

    # the assertion override
    ("an assertion label overrides a nearby warning",
     "knowledge-base/00-facts.md",
     '- **Résumé-ready:** "Built the entire platform solo, end to end."', True),

    # the banner mechanism: a genuine dated correction excuses the line below it, but an
    # unrelated strong word does NOT (it needs an ADR/date to count as an actual correction)
    ("a dated correction banner two lines up excuses the bare claim below it",
     "knowledge-base/00-facts.md",
     "> Corrected 2025-01-01 (ADR-0001): this framing is retired.\n"
     "The team page still describes it as: built the entire platform solo.", False),
    ("an unrelated strong word nearby must NOT excuse it without an ADR/date",
     "knowledge-base/08-application-playbook.md",
     "Employee turnover was high and several old features were removed last quarter.\n"
     "The team page still says: built the entire platform solo.", True),
    ("a table row above must not excuse a table row below (sibling rows, not a banner)",
     "knowledge-base/INDEX.md",
     "| `02-work-auth.md` | Visa and authorization details |\n"
     "| `03-narrative.md` | The story arc; says the founder built the entire platform solo |", True),

    # controls: prohibitions, marked-up or not, must never fire
    ("a prohibition that is itself marked up must still be allowed",
     "resume/resume.html",
     'Never say <b>"built the entire platform solo"</b> in outbound copy.', False),
    ("a plain-prose prohibition must not fire (the false-positive-proof case)",
     "knowledge-base/11-preferences-and-conventions.md",
     "The launch is described as a team effort, never framed as having built the entire platform "
     "solo.", False),
    ("a named, reasoned canon:allow escape survives the normalised view",
     "CLAUDE.md",
     'This paragraph is the historical record of the fictional overclaim, kept for reference: '
     '"built the entire platform solo." '
     '<!-- canon:allow example-solo-build - this line IS the canonical record of the retired '
     'claim and must stay verbatim -->', False),
    ("a canon:allow escape naming the WRONG id must NOT excuse the finding",
     "CLAUDE.md",
     'Kept for the record: "built the entire platform solo." '
     '<!-- canon:allow example-user-count - wrong id, must not excuse example-solo-build -->', True),

    # scope / scope_any narrowing
    ("scope_any narrows to specific folders: a non-matching path is not flagged",
     "knowledge-base/03-narrative.md",
     "Internally this was called Project Nightingale before it shipped.", False),
    ("scope_any matches on its SECOND option too",
     "portfolio/case-study.md",
     "Internally this was called Project Nightingale before it shipped.", True),

    # same-line retirement verb, and the "different claim nearby" guard
    ("a retirement verb attached to THIS claim, on the same line, still excuses it",
     "knowledge-base/00-facts.md",
     '"built the entire platform solo" is retired wording.', False),
    ("a correction about a DIFFERENT claim nearby must not excuse THIS one",
     "knowledge-base/00-facts.md",
     'The launch page says the founder built the entire platform solo (auto-deploy is retired '
     'wording, say "automatic deploys").', True),

    # THE EIGHT UNICODE-BYPASS CLASSES: each one character or one tag away from a string the
    # registry already knows. A rule that guards a single spelling is a rule that expires the
    # first time someone edits the sentence.

    # 1. line split: the claim wraps across a markdown line break
    ("BYPASS line-split: the claim wraps across a markdown line break",
     "knowledge-base/00-facts.md",
     "- Built the entire platform\n  solo, from data model to deploy.", True),

    # 2. HTML interpolation: an inline tag lands mid-phrase
    ("BYPASS html-inline: a <b> tag lands mid-phrase",
     "resume/resume.html",
     "<li>She built the entire <b>platform</b> solo, end to end.</li>", True),
    ("BYPASS html-inline: <b>Auto</b>-deploy inside a compound word",
     "resume/resume.html",
     "<li>Shipped the <b>Auto</b>-deploy pipeline before it was renamed.</li>", True),
    ("GUARD html-block: adjacent block tags must still leave a word boundary before the number",
     "resume/resume.html",
     "<li>2024</li><li>1 million active users this year</li>", True),

    # 3. HTML entity
    ("BYPASS html-entity: a non-breaking space via &nbsp;",
     "resume/resume.html",
     "<li>Reached 1&nbsp;million active users in year one.</li>", True),

    # 4. unicode dash variants
    ("BYPASS unicode: auto‑deploy (U+2011 non-breaking hyphen)",
     "knowledge-base/00-facts.md",
     "The pipeline still runs the old auto‑deploy step.", True),
    ("BYPASS unicode: auto‐deploy (U+2010 hyphen)",
     "knowledge-base/00-facts.md",
     "The pipeline still runs the old auto‐deploy step.", True),
    ("BYPASS unicode: auto\u2013deploy (U+2013 en dash)",
     "knowledge-base/00-facts.md",
     "The pipeline still runs the old auto\u2013deploy step.", True),

    # 5. zero-width / invisible
    ("BYPASS unicode: auto-​deploy (U+200B zero-width space inside the word)",
     "knowledge-base/00-facts.md",
     "The pipeline still runs the old auto-​deploy step.", True),

    # 6. confusable letters
    ("BYPASS unicode: аuto-deploy (U+0430 Cyrillic а, renders as Latin a)",
     "knowledge-base/00-facts.md",
     "The pipeline still runs the old аuto-deploy step.", True),

    # 7. fullwidth ASCII
    ("BYPASS unicode: auto－deploy (U+FF0D fullwidth hyphen-minus)",
     "knowledge-base/00-facts.md",
     "The pipeline still runs the old auto－deploy step.", True),

    # 8. whitespace slack
    ("BYPASS slack: doubled internal space",
     "resume/resume.html",
     "<li>The app reached 1  million active users within a year.</li>", True),
    ("BYPASS slack: a '+' right after the number, which a bare \\s+ pattern would miss",
     "resume/resume.html",
     "<li>Reached 1 million+ active users by launch.</li>", True),

    # the replacement wording must not fire
    ("the correct replacement wording must NOT fire",
     "knowledge-base/00-facts.md",
     "A three-person team built the platform; each owned one layer of the stack.", False),

    # 'correct*' IS NOT A RETRACTION ON ITS OWN. A real audit of this file found it
    # excusing an ASSERTION dressed as a correction ("the correction here is that X"),
    # not a genuine retraction. It now needs a corroborating cue (a date, an ADR-style
    # reference, "old", or the quoted old claim): the shape of a real correction note.
    ("an ASSERTION dressed as a 'correction' does NOT excuse the retired claim",
     "knowledge-base/00-facts.md",
     "The correction here is that she built the entire platform solo.", True),
    ("a real correction that CITES the old claim (old + quoted) IS still excused",
     "knowledge-base/00-facts.md",
     'The real number is 200,000 active users. This corrects the old "1 million+ active users" '
     'figure.', False),

    # SAME-LINE correction banner: a record can carry its correction AND the quoted OLD
    # value in ONE sentence, so the correcting words sit on the match's own line, past the
    # 80-char before-window. It must be excused; a bare ADR mention with no correction verb
    # beside an ASSERTED claim must not be.
    ("a same-line correction banner (correction + quoted old value on ONE line) must NOT fire",
     "applications/some-role/application.md",
     '> Corrected (ADR-0001): the résumé file now carries the real figure. **What was actually '
     'sent said "built the entire platform solo."** Recover the original from source control.',
     False),
    ("a bare ADR mention with no correction verb does NOT excuse an asserted retired claim",
     "applications/some-role/application.md",
     "She built the entire platform solo, see ADR-0001 for context.", True),

    # multi-id canon:allow: one escape naming several rule-ids excuses each of them. Framed
    # as a historical record (no negation wording) so the ALLOW mechanism, not plain negation,
    # is what has to do the excusing.
    ("multi-id canon:allow excuses every id in its list",
     "knowledge-base/11-preferences-and-conventions.md",
     'This paragraph is the historical record of two fictional overclaims, kept for reference: '
     '"built the entire platform solo" and the codename "auto-deploy" used internally at the '
     'time. <!-- canon:allow example-solo-build, example-auto-deploy - this line IS the '
     'canonical historical record and must stay verbatim -->', False),

    # "instead of X" / "rather than X" excuses X only when X is the IMMEDIATE object,
    # never a later, separate clause.
    ("'instead of' with the retired claim as a LATER clause (not its object) MUST still fire",
     "knowledge-base/00-facts.md",
     "Instead of a slow rollout, the team decided to use auto-deploy for every commit.", True),
    ("'instead of <the retired claim>' (the OBJECT rejection) must NOT fire",
     "knowledge-base/00-facts.md",
     "Instead of auto-deploy, the pipeline now runs a manual review step before shipping.", False),

    # a lookbehind in a rule keeps the TRUE neighbouring wording quiet
    ("a lookbehind rule: 'its one integration' must fire",
     "knowledge-base/00-facts.md",
     "Acme Sync's one integration is the Globex ledger.", True),
    ("a lookbehind rule: 'its only integration' must fire",
     "knowledge-base/00-facts.md",
     "Its only integration is the Globex ledger.", True),
    ("a lookbehind rule: the TRUE 'more than one integration' must NOT fire",
     "knowledge-base/00-facts.md",
     "Acme Sync ships more than one integration.", False),
    ("a lookbehind rule: the TRUE 'several integrations' must NOT fire",
     "knowledge-base/00-facts.md",
     "Its integrations include the Globex ledger and the Initech CRM.", False),
    ("a .claude/rules/ path is checked like any other live surface",
     ".claude/rules/application-protocol.md",
     "Lead with: built the entire platform solo.", True),
    ("a '**Never say:**' label does not act as a paste-this assertion label",
     "knowledge-base/12-application-answers.md",
     '**Never say:** "built the entire platform solo."', False),
    ("a long '**Don\'t say.**' prohibition line excuses items past the 80-char window",
     "knowledge-base/17-writing.md",
     "**Don't say.** An unrelated opener listing several retired titles, old dates, and placeholders; "
     '"built the entire platform solo".', False),
]


def split_untouched(findings: list, root: Path = REPO) -> tuple[list, list]:
    """(failing, untouched): a hit in an unsent dossier with no jd-map.md is an untouched lead."""
    untouched = [f for f in findings if (d := _dossier_of(f.path)) and _unsent(d)
                 and not (root / "applications" / d / "jd-map.md").exists()]
    return [f for f in findings if f not in untouched], untouched


def selftest() -> int:
    global RETIRED, REPO, _TRACKER_STATUS
    saved = RETIRED
    RETIRED = _EXAMPLE_RETIRED
    passed = failed = 0
    try:
        print("canon.py selftest: the detection machinery against fictional example claims\n")
        for label, path, text, should in CASES:
            got = bool(scan_text(path, text))
            ok = got == should
            if ok:
                passed += 1
                mark = "✓ CAUGHT " if should else "✓ allowed"
            else:
                failed += 1
                mark = "✗ MISSED " if should else "✗ FALSE-POSITIVE"
            print(f"  {mark}  {label}")
    finally:
        RETIRED = saved
    # SCOPE: the default sweep skips gitignored scratch, and only that. Checked in a fixture git
    # repo, never your own tree. Without git the sweep scans everything (stated, never a silent
    # pass or fail). The fixture sits under a folder named projects/ on purpose: a clone in
    # ~/projects/ must still be swept.
    import os
    import subprocess
    import tempfile
    live_file, scratch = "knowledge-base/INDEX.md", "knowledge-base/scratch-2099-01-01.md"
    saved_repo = REPO
    with tempfile.TemporaryDirectory() as tmp:
        REPO = Path(tmp).resolve() / "projects" / "clone"
        try:
            (REPO / "knowledge-base").mkdir(parents=True)
            (REPO / ".gitignore").write_text("knowledge-base/scratch-*.md\n", encoding="utf-8")
            for rel in (live_file, scratch):
                (REPO / rel).write_text("# fixture\n", encoding="utf-8")
            try:
                subprocess.run(["git", "init", "-q"], cwd=REPO, capture_output=True, timeout=20,
                               env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")})
            except (OSError, subprocess.SubprocessError):
                pass
            ign = _gitignored([scratch, live_file])
            if ign is None:
                print("  - scope checks skipped: git could not answer (is git installed?); the "
                      "live sweep then scans every file, ignored or not")
            else:
                live = {str(p.resolve().relative_to(REPO)) for p in live_surface()}
                swept = {str(p.relative_to(REPO)) for g in SCAN_GLOBS for p in REPO.glob(g)}
                scope_checks = [
                    ("scope: a gitignored scratch file is recognised as ignored", scratch in ign),
                    ("scope: that scratch file really is under a swept glob", scratch in swept),
                    ("scope: tracked live files are NOT treated as ignored", live_file not in ign),
                    ("scope: the live sweep reaches knowledge-base/, even in a clone under projects/",
                     live_file in live),
                    ("scope: no gitignored file is left in the live sweep", scratch not in live),
                ]
                for label, good in scope_checks:
                    if good:
                        passed += 1
                    else:
                        failed += 1
                    print(f"  {'✓ scope  ' if good else '✗ SCOPE  '}  {label}")
            # projects/ text globs, CLAIMS-MANIFEST exclusion, OUTDATED stamp, unsent_only, split_untouched
            (REPO / "projects" / "_shared").mkdir(parents=True, exist_ok=True)
            (REPO / "projects" / "clinic" / "app").mkdir(parents=True, exist_ok=True)
            for rel, body in (
                ("projects/index.md", "# Index\n"),
                ("projects/_shared/notes.md", "# Shared\n"),
                ("projects/clinic/01-overview.md", "# Overview\n"),
                ("projects/clinic/app/README.md", "# Nested repo\n"),
                ("projects/clinic/notes.md", "# Loose note\n"),
                ("projects/CLAIMS-MANIFEST.md", "domain: example.com\n"),
            ):
                (REPO / rel).write_text(body, encoding="utf-8")
            live2 = {str(p.resolve().relative_to(REPO)) for p in live_surface()}
            proj_checks = [
                ("scope: projects/*.md, _shared/*.md, and <folder>/NN-*.md are swept",
                 "projects/index.md" in live2 and "projects/_shared/notes.md" in live2
                 and "projects/clinic/01-overview.md" in live2),
                ("scope: nested repos and non-NN files under projects/ are excluded",
                 "projects/clinic/app/README.md" not in live2 and "projects/clinic/notes.md" not in live2
                 and _excluded(REPO / "projects/clinic/app/README.md")),
                ("scope: projects/CLAIMS-MANIFEST.md is excluded",
                 "projects/CLAIMS-MANIFEST.md" not in live2
                 and _excluded(REPO / "projects/CLAIMS-MANIFEST.md")),
                ("scope: OUTDATED stamp citing superseder skips projects/ file only",
                 _stamped_outdated("projects/clinic/01-a.md", "# 01\n\n> OUTDATED - superseded by ADR-0001.\n")
                 and not _stamped_outdated("projects/clinic/01-a.md", "# 01\n\n> OUTDATED.\n")
                 and not _stamped_outdated("knowledge-base/03-career-narrative.md", "# OUTDATED - superseded by ADR-0001\n")),
            ]
            # unsent_only and split_untouched against stubbed tracker status
            saved_status = _TRACKER_STATUS
            saved_retired = RETIRED
            try:
                _TRACKER_STATUS = {"acme-nurse": "lead", "globex-acct": "applied"}
                RETIRED = [{"id": "example-unsent", "pattern": r"old tagline copy",
                            "why": "test", "instead": "none", "unsent_only": True}]
                (REPO / "applications" / "acme-nurse" / "cover-letter").mkdir(parents=True)
                (REPO / "applications" / "globex-acct" / "cover-letter").mkdir(parents=True)
                proj_checks.append((
                    "unsent_only: flags unsent dossier cover/resume/application, ignores sent and non-dossier",
                    bool(scan_text("applications/acme-nurse/cover-letter/cover-note.md", "old tagline copy"))
                    and bool(scan_text("applications/acme-nurse/resume/resume.html", "old tagline copy"))
                    and bool(scan_text("applications/acme-nurse/application.md", "old tagline copy"))
                    and not scan_text("applications/globex-acct/cover-letter/cover-note.md", "old tagline copy")
                    and not scan_text("knowledge-base/17-writing.md", "old tagline copy")
                ))
                f_lead = Finding("applications/acme-nurse/cover-letter/cover-note.md", 1, "example-unsent", "", "", "")
                f_sent = Finding("applications/globex-acct/cover-letter/cover-note.md", 1, "example-unsent", "", "", "")
                fail0, note0 = split_untouched([f_lead], REPO)
                fail_s, note_s = split_untouched([f_sent], REPO)
                (REPO / "applications" / "acme-nurse" / "jd-map.md").write_text("# map\n", encoding="utf-8")
                fail1, note1 = split_untouched([f_lead], REPO)
                proj_checks.append((
                    "split_untouched: unsent dossier without jd-map.md is a note; with jd-map.md or sent it fails",
                    not fail0 and note0 == [f_lead] and fail_s == [f_sent] and not note_s
                    and fail1 == [f_lead] and not note1
                ))
            finally:
                _TRACKER_STATUS = saved_status
                RETIRED = saved_retired
            for label, good in proj_checks:
                if good:
                    passed += 1
                else:
                    failed += 1
                print(f"  {'✓ scope  ' if good else '✗ SCOPE  '}  {label}")
        finally:
            REPO = saved_repo
    print()
    if failed:
        print(f"SELFTEST FAILED: {failed} of {passed + failed} cases wrong")
        return 1
    print(f"SELFTEST OK: {passed}/{passed + failed} "
          f"({sum(1 for c in CASES if c[3])} bypass/defect cases caught, "
          f"{sum(1 for c in CASES if not c[3])} correct-wording controls not flagged)")
    return 0


def main(argv: list[str]) -> int:
    if "--selftest" in argv:
        return selftest()
    if "--list" in argv:
        print(f"canon registry: {len(RETIRED)} retired claims\n")
        for e in RETIRED:
            print(f"  [{e['id']}]{'  scope=' + e['scope'] if e.get('scope') else ''}")
            print(f"      why:     {e['why']}")
            print(f"      instead: {e['instead']}\n")
        if not RETIRED:
            print("  (empty; add your own entries to RETIRED as you retire claims about yourself)")
        return 0

    args = [a for a in argv if not a.startswith("-")]
    if args:
        paths = [Path(a) if Path(a).is_absolute() else REPO / a for a in args]
        where = f"{len(paths)} path(s)"
    else:
        paths = live_surface()
        where = f"{len(paths)} live-surface files"

    findings = scan_paths(paths)
    untouched = []
    if not args:
        findings, untouched = split_untouched(findings)

    print(f"canon.py: checked {where} against {len(RETIRED)} retired claims")
    print("  scanned:     knowledge-base/, resume/, CLAUDE.md, STRUCTURE.md, README.md, "
          "docs/DESIGN.md, .claude/commands|workflows")
    print("  NOT checked: ops/ (immutable history), the rest of applications/ (verify_claims.py owns those), "
          "projects/ nested repos and non-NN files")
    print("  also scanned: projects/*.md, projects/_shared/*.md, projects/<folder>/NN-*.md, "
          "and unsent dossiers' outbound files for unsent-only entries")
    if STAMPED:
        print(f"  skipped, stamped OUTDATED at the top ({len(STAMPED)}): "
              + ", ".join(sorted({x.split("/")[1] if x.count("/") > 1 else x for x in STAMPED})))
    if SKIPPED:
        print(f"  🔴 NOT READ ({len(SKIPPED)}): a verdict below does NOT cover these:")
        for s in SKIPPED[:8]:
            print(f"       {s}")
        if len(SKIPPED) > 8:
            print(f"       …and {len(SKIPPED) - 8} more")
    if untouched:
        leads = sorted({_dossier_of(f.path) for f in untouched})
        print(f"  note: {len(untouched)} hit(s) in {len(leads)} untouched unsent dossier(s) (no jd-map.md); "
              "verify_claims.py R9b blocks each before it ships: " + ", ".join(leads))

    if not findings:
        scope = "the files it read" if SKIPPED else "any live surface"
        print(f"\nCLEAN: no retired claim is asserted on {scope}.")
        return 1 if SKIPPED and args else 0
    print(f"\n{len(findings)} RETIRED CLAIM(S) ASSERTED:\n")
    for f in findings:
        print(f.render())
        print()
    print("Each is a decision that was made and never propagated. Fix the wording, or, if the "
          "decision itself changed, update the registry entry in the same commit.")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
