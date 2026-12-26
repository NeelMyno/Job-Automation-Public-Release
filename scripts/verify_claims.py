#!/usr/bin/env python3
"""
verify_claims.py: the grounding gate.

WHY THIS EXISTS
A false claim in outbound copy is exactly as easy to write as a true one: a fabricated quote, a
stretched framing of your own past work, or a rounded-up metric all read as well-formed, confident
prose. None of them look different from something true, which is what makes them dangerous, and
what makes "I re-read it and it seemed fine" an unreliable check: a plausible sentence does not
announce itself as invented.

So this is a MECHANICAL gate, not an editorial one. It checks specific, falsifiable properties:
does this quotation exist in a file you actually fetched, is it tied to the person the copy says
said it, has this exact phrasing already been corrected once before, rather than asking an agent
to "be careful," which is not a check.

WHAT IT ENFORCES
On every piece of OUTBOUND copy in an application dossier (the referral messages, the sendable
cover-letter body, the form answers):

  R0  STRUCTURE     Stored sources must exist, and a `referrals.md` that exists must
                     have a locatable `## The messages` (outreach is built on demand by
                     /outreach: no referrals.md is normal, and R1/R2/R4/R7 are then
                     named not applicable in the NOT-checked line). Also FAILS CLOSED per
                     person: a section carrying a bold message label from which no
                     sendable body could be parsed is a loud finding, never a silent pass.
  R1  QUOTATION      Every quoted string must appear verbatim in a file under `sources/`,
                     and, when the copy attributes it to a PERSON, in a file that
                     plausibly belongs to THAT person. A job posting may never source a
                     human being's speech; a posting is the company's words, not a
                     person's. (See THE OWNERLESS HAYSTACK below.)
  R2  ATTRIBUTION    Any sentence that attributes speech, belief, or authorship to the
                     recipient must carry a sourced quotation (one that is not sourced
                     only to the posting), or the section must carry an explicit
                     `OPERATOR-VERIFY:` line naming what you must confirm yourself.
  R3  REGRESSION     A claim you have already corrected once may never reappear, anywhere,
                     in any wording. Populate `RETRACTED` below the first time you catch one.
  R4  LENGTH         LinkedIn connection notes stay under 300 characters.
  R5  VOICE          No em-dashes, plus voice_check.py's register (over-confidence, an unasked
                     work-authorization mention, your never-say list in 17-writing.md).
  R6  NUMBERS        A metric you have already proven fabricated and purged may never
                     reappear. Populate `RETRACTED_NUMBERS` below the first time.
  R7  DEFAULT DENY   Any person's section carrying messages must have EITHER a sourced
                     quotation OR an `OPERATOR-VERIFY:` line. Silence is not evidence:
                     you only cold-message someone because you claim to know something
                     about them, so that something must be checkable.
  R8  PRE-SEND GATE  `pre-send-check.md` must exist with all six items genuinely marked:
                     FULL-TEXT · MEDIA · NO-ANSWERED-QUESTIONS · PERSON · COMPANY ·
                     ABSENCE-CLAIMS. Born from a real miss where the answer to a question
                     the copy asked was sitting in the posting's own attached image.
                     FULL-TEXT marked [x] also needs the stored posting on disk: the
                     dossier's `jd-*.md` (CLAUDE.md §13.3), or a jd/posting-named file
                     under `sources/`. One copy is enough; never store it twice.
  R9  RESUME RETIRED `resume/resume.html` must not contain a string you have explicitly
                     retired from your résumé (a former employer you decided not to list,
                     a title correction). Populate `RESUME_RETIRED` below. This rule also
                     imports `canon.py`'s retired-claims registry and applies it to EVERY
                     outbound surface an employer or a real person receives (R9b): the
                     résumé HTML and rendered PDF, the cover-letter HTML/md and rendered
                     PDF, `application.md` (the exact form answers and free-text),
                     `correspondence/*.md`, and `referrals.md`'s sendable message blocks.
                     A decision recorded only in a knowledge base and never applied to the
                     actual outbound document is not a decision that shipped. A rendered
                     PDF that cannot be read, or that yields almost no extractable text
                     (image-only, or a broken text layer), is a loud finding, never a
                     silent skip: the stale-PDF shape is exactly how a corrected claim
                     keeps shipping after the source file was fixed. An embedded
                     `canon:allow` comment inside outbound copy is stripped before
                     scanning, so a dossier can never silence its own gate.
  R10 LINK-CLAIM     Every portfolio link in a sendable block or a résumé entry is checked
                     against `projects/CLAIMS-MANIFEST.md`: a term from the slug's
                     `never-claim-here:` list in the same block/entry = RED; a work-claim
                     noun (your own, from the manifest's `claim-nouns:` lines) near the
                     link absent from its `shows:` = AMBER; an unknown slug
                     = RED. Exists because a claim can be true about your career and still
                     false about the specific link sitting next to it; every rule above
                     sails past that gap, because every clause in the sentence is
                     individually true.
  R11 CARD RULE      `resume/tailoring.md` declares which real strengths ("cards") you led
                     with and which you held back for this application. A card marked IN
                     must APPEAR in the shipped copy; a card marked OUT must be ABSENT from
                     every artifact, résumé bullets included. Exists because a tailoring
                     record that just states an intent, with nothing checking it against
                     what actually shipped, silently drifts from the truth.
  R12 CORE FACTS     Your OWN load-bearing facts (who you worked for, what that work
                     actually was) have a grounded truth, and a false framing of them must
                     never appear in outbound copy even when every individual word in the
                     sentence is common English. Populate `CORE_FACTS` below the first time
                     a false framing of your own work reaches a draft. Every pattern must
                     be ANCHORED to your own employer/domain, so this rule never fires on a
                     TARGET company that is truthfully described the same way.
  R13 SOURCE SLOT    (Deck mode, `--deck <dir>`) Every slide that states a figure or a
                     generalization carries a source (`data-source` on the slide or a
                     `source:` line under its id in deck notes). Opt out with
                     `data-claims="none"`.
  R14 SLIDE CAP      (Deck mode, `--deck <dir>`) Declares its round (`deck-round`) and
                     fits within round slide cap (`first-call`: 4) and `deck-minutes`
                     against `data-budget-sec`.
  R15 REAL SCREENS   (Deck mode, `--deck <dir>`) Every raster image in the deck is a
                     registered real-screen asset under `projects/*/assets/` named in a
                     `SOURCES.md` beside it, by path or identical bytes.
  R16 JD MAP         `jd-map.md`: the requirements table exists; each row's Type is
                     must/preferred/hard-gate/posting and Fit is STRONG/ADJACENT/GAP (a
                     posting row: n/a); every cited ID resolves (`F-` in `00-facts.md`,
                     `KB18-C/S/O/R` in `18-in-your-own-words.md`, `KB-12 §N` in
                     `12-application-answers.md`, `posting: <file>` exists); must and
                     preferred rows cite evidence about you; every GAP has a row under
                     `## Gap closers`. A resume PDF rendered on or after 2026-12-25 with
                     no `jd-map.md` is a finding.

THE BIGGEST SCOPE GAP, NAMED: THIS GATE READS ONLY WHAT `sendable_blocks()` COLLECTS:
referrals.md, cover-letter/cover-note.md, and application.md form answers, plus, for R9/R10/R12,
the résumé and cover-letter files themselves (and prep surfaces for R9b). Anything outside those
files is invisible to it. Automated coverage narrows this gap; it does not close it. One honesty
review remains the only thing that catches general semantic drift in a sentence that touches none
of the above.

SCOPE LIMIT, STATED PLAINLY: R1/R2/R4/R7 sweep `referrals.md` ONLY. R3/R5/R6/R10/R12 sweep the
wider sendable set (cover-note body + application.md answers + résumé/cover-letter artifacts). So
an invented quotation inside `cover-letter/cover-note.md` is NOT currently matched against
`sources/`. That is a real hole in the surface this gate is trusted to cover, documented rather
than silently carried; closing it means widening the R1/R2 scope.

THE OWNERLESS HAYSTACK, AND WHY OWNERSHIP MATTERS.
A naive version of this gate concatenates every stored source into ONE flat string and asks only
"do these words exist SOMEWHERE in the pile?". That check is not enough: a quotation put in person
A's mouth would pass if the words merely lived in person B's profile, or in the job posting. A
posting's own boilerplate ("we're looking for someone who thinks like X and ships like Y") is
real, verbatim, stored text; it is also never something a human being said to you personally, and
attributing it to them by name is exactly how a fabricated quote gets built out of entirely
genuine material.

So sources are kept as an INDEX (`Sources`), one entry per file, and every match carries its
owner. When the copy attributes a quotation to a PERSON, R1 additionally asks WHOSE file it came
from:
  · sourced only to a posting/JD-class file      -> RED. A posting is the company's words.
  · sourced only to files that cannot be tied to that person -> reported, named, and the
    reviewer sees "sourced, but to a DIFFERENT file than this person's".
  · attributed to a DOCUMENT instead ("the posting says", "your listing describes", "the job
    description asks for") -> the posting is the right source and the gate stays quiet. That
    is not a loophole, it is the honest way to quote a posting.
The flat-haystack answer is kept as the lower-severity signal underneath the ownership answer, so
no coverage is lost by adding this, only gained.

THE ANNOTATION EXEMPTIONS, AND WHY THEY ARE NARROW.
`OPERATOR-VERIFY:` and a `SENT LOG` prefix mark a block as something other than a fresh outbound
draft: a record of something already sent, or a flag that a fact needs your own eyes before it
ships. Either one COULD be used as a kill switch: prefix anything with `SENT LOG:` and the whole
block goes invisible to every rule. That is worse than no gate, because the reviewer sees a clean
PASS and trusts it.

So an annotation may silence ONLY the rule class it is actually ABOUT (see ANNOTATION_EXEMPTIONS):
a note that says "I have not independently verified this claim" speaks to whether a claim is
PROVEN (R1/R2/R7), never to whether the copy is honest (R3/R6), in voice (R5), inside LinkedIn's
cap (R4), or truthful about a portfolio link (R10/R12). And every block an annotation silences is
COUNTED AND NAMED in the `NOT checked:` line, because a gate that turns itself off without saying
so is worse than one that was never built: the PASS is trusted.

The split that matters is PREFIX, not SUBSTRING:
  · The marker PREFIXES the block -> the block IS a record addressed to you, not copy for a
    recipient, so length/voice rules do not apply. THE TRUTH ALARMS STILL RUN (R3/R6/R10/R12):
    a retracted fabrication inside a "sent" record means it REACHED A REAL PERSON, which is the
    single most important thing this gate can discover.
  · The marker sits INSIDE a real draft -> the block IS outbound copy that happens to carry an
    annotation. It gets ONLY the evidence-class exemption; voice, length, retracted claims,
    purged metrics, and link claims all still run on it.

`sources/*.md` files hold VERBATIM fetched page text with a `url:` and `fetched:` header. Editing
a source file so a quote passes is forgery. It is the one thing this system exists to prevent, and
the one thing this script cannot detect. Don't.

USAGE
    python3 scripts/verify_claims.py "applications/<company>-<role>"
    python3 scripts/verify_claims.py --deck "applications/<dossier>/deck"
    python3 scripts/verify_claims.py --selftest      # asserts the gate catches every rule

Exit 0 = clean. Exit 1 = something unsourced is about to be sent to a real human.
"""

from __future__ import annotations
import html
import re
import sys
import textwrap
import unicodedata
from pathlib import Path

if __name__ == "__main__" and "--selftest" in sys.argv:  # a throwaway copy that holds none of your files
    import voice_check
    voice_check.selftest_in_sandbox(__file__)

# Rule 3: fabrications this repo has already corrected.
# Ships EMPTY. Add an entry the moment you catch a claim being corrected: once a
# wording has been retracted, it must never be able to silently resurface, in this
# wording or a paraphrase of it. `pattern` is a regex, matched case-insensitively
# against the normalized block text.
#
# Shape of each entry:
#   {"pattern": r"a regex matching the retracted wording",
#    "why":     "why this was retracted, so a future reader understands the correction",
#    "instead": "what to say instead"}
RETRACTED: list[dict] = []

# Rule 12: the core-facts guard.
# R3 above catches corrected claims and retired phrasings in general. This catches
# FABRICATED FRAMINGS OF YOUR OWN load-bearing facts specifically: your own employer,
# your own past work, which nothing else in this gate is positioned to catch, because
# R1/R2 guard OTHER people's words, not your own.
#
# 🔴 A STRUCTURAL RULE FOR THIS SECTION, LEARNED THE HARD WAY: `truth` must never itself
# contain a claim that was fabricated and then retired, even as a "for context" mention.
# A downstream file that reads `truth` as ground truth cannot tell the difference between
# "this is what really happened" and "this is the fabrication we corrected away from":
# it just sees the words and repeats them. A retired claim that keeps resurfacing because
# some OTHER file still teaches it as fact is a symptom of exactly this mistake: the
# correction lived in one place while the disproved wording kept sitting, quotable, in
# another. Write `truth` as the corrected fact alone; if you need to document what was
# wrong for the historical record, do that in an ADR or a decision log, never here.
#
# Ships EMPTY. Each entry carries `truth` (the grounded descriptor to reach for instead)
# and `banned` (compiled regexes for the FALSE framings, ANCHORED to your own
# employer/domain). The anchor is the whole discipline: a false framing of YOUR employer
# must never be confused with a TRUE statement about a target company that happens to
# share the same words. A blanket ban with no anchor would fire on every honest dossier
# and get switched off within a week. `[^.\n]{0,N}` keeps each match inside one clause so
# it cannot span a paragraph and misfire.
#
# Shape of each entry:
#   {"id": "short-slug", "truth": "the grounded descriptor",
#    "banned": [(re.compile(r"...", re.I), "human-readable label for this false framing"), ...]}
CORE_FACTS: list[dict] = []

# Rule 6: metrics you have proven fabricated and purged.
# Ships EMPTY. Add a string here the moment a fabricated or wrong number gets caught,
# so it can never silently resurface in outbound copy.
RETRACTED_NUMBERS: list[str] = []

# Rule 9: strings you have explicitly RETIRED FROM THE RÉSUMÉ.
# Not fabrications: real facts you decided not to list (a former employer you no
# longer name, a title correction). Ships EMPTY. The gate enforces the decision so it
# cannot ship logged-but-unexecuted: a change recorded only in a knowledge base and
# never applied to the actual résumé file is not a change that happened.
#
# Shape: {"the retired string": "why it was retired, so a future reader understands"}
RESUME_RETIRED: dict[str, str] = {}

# Rule 10: the claims manifest.
# `projects/CLAIMS-MANIFEST.md` records, per published portfolio route, what the
# deployed artifact actually presents (`shows:`) and the known traps
# (`never-claim-here:`). The manifest is data, this gate is the teeth. A missing
# manifest is a loud failure in check_dossier, never a silent skip.
MANIFEST_PATH = Path(__file__).resolve().parents[1] / "projects" / "CLAIMS-MANIFEST.md"

# The portfolio domain itself is READ FROM THE MANIFEST, not hardcoded here. A public
# release must not assume any one person's domain: `load_manifest()` parses a
# `domain: <your-domain>` header line from the top of the manifest file, and
# `get_link_re()` (below) compiles the link-matching regex from it at runtime, cached
# alongside the rest of the manifest. Fail-safe: if the manifest is missing, or carries
# no `domain:` line, `get_link_re()` returns None and R10 simply finds no links to
# check for that dossier, identical in effect to today's behavior for a link on any
# domain the manifest does not recognize.
_LINK_RE_CACHE: re.Pattern | None = None
_LINK_RE_LOADED = False


def get_link_re() -> re.Pattern | None:
    """The `<your-domain>/<slug>` matcher, built from the manifest's `domain:` line.

    Cached alongside `_MANIFEST_CACHE` for the life of the process (mirrors
    `load_manifest()`'s own caching; both are re-read once, on first use).
    """
    global _LINK_RE_CACHE, _LINK_RE_LOADED
    if _LINK_RE_LOADED:
        return _LINK_RE_CACHE
    _LINK_RE_LOADED = True
    manifest = load_manifest()
    domain = manifest.get("domain") if manifest else None
    _LINK_RE_CACHE = re.compile(re.escape(domain) + r"/([a-z0-9][a-z0-9_.#/-]*)") if domain else None
    return _LINK_RE_CACHE


def resolve_link_path(path: str, aliases: dict) -> str | None:
    """Map a linked path to its manifest section: the longest known prefix, by segment.

    `work/audit/` and `work/audit/#sec` -> audit; `cases/old/index` -> target section;
    `resume/sample.pdf` -> resume. None = no section knows this path.
    """
    p = path.split("#", 1)[0].strip("/.-_")
    parts = [s for s in p.split("/") if s]
    while parts and parts[-1] in ("index", "index.html"):
        parts.pop()
    while parts:
        key = "/".join(parts)
        if key in aliases:
            return aliases[key]
        parts.pop()
    return None


# Work-claim nouns R10 verifies against a linked slug's `shows:` list. They are YOURS: the
# distinctive nouns of your own work (a nurse might list "discharge checklist", "staff
# schedule"; an accountant "month-end close", "audit"), so they are read from the
# `claim-nouns:` lines at the top of projects/CLAIMS-MANIFEST.md, never hardcoded here.
# Pick distinctive nouns, not everyday words ("research", "team" sit in every honest
# sentence and would only make the gate cry wolf). The built-in default is EMPTY: with no
# `claim-nouns:` line, R10 still checks unknown links and never-claim-here terms, and only
# this noun check finds nothing to compare.
WORK_CLAIM_NOUNS: list[str] = []


def work_claim_nouns() -> list[str]:
    """The manifest's `claim-nouns:` list, else the (empty) built-in default."""
    manifest = load_manifest()
    nouns = (manifest or {}).get("claim_nouns") or []
    return nouns or list(WORK_CLAIM_NOUNS)

_MANIFEST_CACHE: dict | None = None


def load_manifest() -> dict | None:
    """Parse projects/CLAIMS-MANIFEST.md once. None = missing/empty (a loud R10 failure).

    Returns {"sections": {slug: sec}, "aliases": {alias_or_slug: canonical_slug},
    "domain": str | None}. Each sec: shows (normed haystack), never ([(term, lineno)]),
    source, link_only, shows_line (first `shows:` line number, for AMBER messages that
    name the line).
    """
    global _MANIFEST_CACHE
    if _MANIFEST_CACHE is not None:
        return _MANIFEST_CACHE
    if not MANIFEST_PATH.is_file():
        return None
    sections: dict = {}
    domain: str | None = None
    claim_nouns: list[str] = []
    cur = None
    for lineno, raw in enumerate(MANIFEST_PATH.read_text(encoding="utf-8").splitlines(), 1):
        if raw.startswith("## "):
            slug = raw[3:].strip().lower()
            cur = {"shows_parts": [], "never": [], "aliases": [], "link_only": False,
                   "no_page": False, "source": "", "shows_line": lineno}
            sections[slug] = cur
            continue
        # The top-level `domain:` header line, read wherever it sits (normally before
        # any `## ` section). First one wins; checked before the `cur is None: continue`
        # skip below so it is captured even though it lives outside any section.
        if domain is None:
            dm = re.match(r"domain:\s*(.+)", raw.strip(), re.I)
            if dm:
                domain = dm.group(1).strip()
                continue
        # `claim-nouns:` header lines (repeatable, comma-separated), before any section.
        if cur is None:
            cm = re.match(r"claim-nouns:\s*(.*)", raw.strip(), re.I)
            if cm:
                claim_nouns += [norm(n) for n in cm.group(1).split(",") if n.strip()]
            continue
        m = re.match(r"(route|aliases|scope-line|shows|never-claim-here|source-of-truth|check):\s*(.*)", raw)
        if not m:
            continue
        key, val = m.group(1), m.group(2).strip()
        if key in ("route", "aliases"):
            cur["aliases"] += [norm(a).strip("/") for a in val.split(",") if a.strip()]
        elif key in ("scope-line", "shows"):
            cur["shows_parts"].append(norm(val))
            if key == "shows" and "_first_shows" not in cur:
                cur["_first_shows"] = True
                cur["shows_line"] = lineno  # AMBER messages point at the first shows: line
        elif key == "never-claim-here":
            # Split on list commas only, never on thousands separators (e.g. "1,250, old metric").
            cur["never"] += [(norm(t), lineno) for t in re.split(r",(?!\d{3}(?!\d))", val) if t.strip()]
        elif key == "source-of-truth":
            cur["source"] = val
        elif key == "check" and val == "link-only":
            cur["link_only"] = True
        elif key == "check" and val == "no-page":
            cur["no_page"] = True
    if not sections:
        return None
    aliases: dict = {}
    for slug, sec in sections.items():
        sec["shows"] = " ; ".join(sec.pop("shows_parts"))
        aliases[slug] = slug
        for a in sec["aliases"]:
            aliases[a] = slug
    _MANIFEST_CACHE = {"sections": sections, "aliases": aliases, "domain": domain,
                       "claim_nouns": list(dict.fromkeys(claim_nouns))}
    return _MANIFEST_CACHE


def check_link_claims(where: str, block: str, findings: list, entry_scope: bool = False) -> None:
    """R10: every `<domain>/<slug>` in a block/entry is checked against the manifest.

    RED  (1) any `never-claim-here:` term for that slug anywhere in the same block/entry
         (a claim placed one clause away from the link is still beside it; block scope is
         what catches that proximity laundering); (3) an unknown slug (forces manifest
         upkeep when a new case study deploys).
    AMBER(2) a work-claim noun near the link (its own sentence for prose blocks, the
         whole entry for a résumé <li> when `entry_scope=True`), absent from the slug's
         `shows:` list. Names the manifest line so the fix is a lookup, not a hunt.
    """
    link_re = get_link_re()
    if link_re is None:
        return  # no manifest, or no `domain:` line; nothing to check (fail-safe)
    nb = norm(block)
    links = list(dict.fromkeys((m.group(0).rstrip("/.-_"), m.group(1))
                               for m in link_re.finditer(nb)))  # ordered, deduped
    if not links:
        return
    manifest = load_manifest()
    if manifest is None:
        return  # check_dossier already raised the loud MISSING finding once
    sentences = re.split(r"(?<=[.!?])\s+", nb)
    for link, path in links:
        slug = resolve_link_path(path, manifest["aliases"])
        if slug is None:
            findings.append(Finding(
                "R10", where,
                f"RED: unknown link '{link}': no section in "
                "projects/CLAIMS-MANIFEST.md. Either the link is wrong (a 404 in copy a "
                "real person will click), or a new case study deployed and the manifest "
                "was not updated. Fix the link or add the section; never ignore this."))
            continue
        sec = manifest["sections"][slug]
        if sec.get("no_page"):
            findings.append(Finding(
                "R10", where,
                f"RED: '{link}' links a page that does not exist on the live site "
                f"(projects/CLAIMS-MANIFEST.md section '{slug}', check: no-page): it redirects "
                "or 404s, so claims beside it are false about the link. Drop the link or point "
                "at a live page."))
            continue
        if sec["link_only"]:
            continue
        never_hay = " ; ".join(t for t, _ in sec["never"])
        # (1) RED: never-claim terms anywhere in the same block/entry.
        for term, lineno in sec["never"]:
            if term in nb:
                findings.append(Finding(
                    "R10", where,
                    f"RED: '{term}' appears in the same block/entry as a {link} "
                    f"link, and the published artifact does not support it "
                    f"(projects/CLAIMS-MANIFEST.md:{lineno}, never-claim-here). The claim may be "
                    f"career-true, but next to THIS link it is false about the link. "
                    f"Source of truth: {sec['source']}.",
                    block[:120] + ("…" if len(block) > 120 else "")))
        # (2) AMBER: work-claim nouns near the link, absent from shows.
        if entry_scope:
            scopes = [nb]
        else:
            scopes = [s for s in sentences if link in s]
        for scope in scopes:
            for noun in work_claim_nouns():
                if noun in scope and noun not in sec["shows"] and noun not in never_hay:
                    findings.append(Finding(
                        "R10", where,
                        f"AMBER: work-claim noun '{noun}' sits next to the {link} "
                        f"link but is not in that slug's shows: list "
                        f"(projects/CLAIMS-MANIFEST.md:{sec['shows_line']}). Either the claim does "
                        f"not belong beside this link, or the manifest is stale; reconcile "
                        f"against {sec['source']} before shipping.",
                        scope[:120] + ("…" if len(scope) > 120 else "")))


# Rule 5: voice.
# Kept as an EMPTY list so importers do not break. A hardcoded style word list here was a second
# copy of the voice rules; the voice owner is knowledge-base/17-writing.md, and the phrases you ban
# go on ITS never-say list, which voice_check.py reads. R5 calls voice_check (below), never a copy.
BANNED_WORDS: list[str] = []

# Rule 2: phrases that put words, beliefs, or authorship onto the recipient.
# If any of these appear in a message, the message must quote them from a stored source,
# or the section must carry an OPERATOR-VERIFY line.
ATTRIBUTION_TRIGGERS = [
    # speech / belief
    "you said", "you say", "you wrote", "you argue", "you argued", "you called",
    "you mentioned", "you talk about", "you framed", "you think", "you believe",
    "you want", "you look for", "you hire for", "the bit about",
    "your point about", "your line about", "your bio says", "your post",
    # authorship / role
    "you lead", "you built", "you build", "you created", "you own", "you run",
    "you head", "you architected", "you designed",
    # biography (cannot be fetched from an auth-walled profile you must not scrape)
    "you joined", "you moved", "your jump from", "your path",
]

OPERATOR_MARK = "OPERATOR-VERIFY:"

# Prefix labels that mark a quote-block as an INTERNAL RECORD for you rather than copy
# addressed to a recipient. Must appear at the START of the block (see
# internal_record_mark) so outbound copy cannot go dark by mentioning one mid-sentence.
INTERNAL_RECORD_MARKS = ("SENT LOG", "RETRACTED", "DO NOT SEND", "NOT SENT")

# WHAT AN ANNOTATION MAY SILENCE (narrow by design; see the module docstring).
# An annotation may silence only the rule class it is ABOUT, and every block it
# silences is counted and named in the `NOT checked:` line.
#
# The rule classes:
#   R1/R2/R7      "is this PROVEN?"          : an annotation about evidence may speak here
#   R3/R6         "is this TRUE?"            : a retracted claim, or a purged metric
#   R4            "does LinkedIn accept it?" : only meaningful for copy actually being sent
#   R5            "is it in your voice?"     : likewise
#   R10/R12       "is it true about the LINK / about your own facts?"
#
# THE SPLIT THAT MATTERS is PREFIX, NOT SUBSTRING. Two different things wear the same
# words.
#   · The marker PREFIXES the block  -> the block IS a record addressed to you. It is
#     not copy for a recipient, so the "is this good copy" rules (R4 length, R5 voice)
#     do not apply, and neither do the evidence rules, since the record's whole content
#     is what you saw with your own eyes and no agent can fetch.
#     THE TRUTH ALARMS STILL RUN: R3 (retracted claim), R6 (purged metric) and R10/R12
#     (false about a portfolio link / your own facts). A hit there means it REACHED A
#     REAL PERSON, which is the single most important discovery this gate can make.
#   · The marker sits INSIDE a real draft -> the block IS outbound copy that happens to
#     carry an annotation. It gets ONLY the evidence-class exemption. Voice, length,
#     retracted claims, purged metrics and link claims all still run on it.
# Collapsing those two is measurably worse: it puts real dossiers red over an em-dash
# inside an operator note that no human will ever receive. A gate that cries wolf gets
# disabled.
_RECORD = frozenset({"R1", "R2", "R7", "R4", "R5"})   # a note to you, not copy
_SENT_COPY = frozenset({"R4", "R5"})                  # a message that already left: length + voice only
ANNOTATION_EXEMPTIONS: dict[str, frozenset[str]] = {
    # A record of copy ALREADY SENT. It legitimately quotes what you saw on a profile,
    # and its length and voice are history. R3/R6 stay live: see above.
    "SENT LOG": _RECORD,
    # "I must confirm this with my own eyes", written as its own note. Same shape.
    # If such a note genuinely needs to NAME a retracted phrase, `RETRACTED` is the
    # label that exists for that; OPERATOR-VERIFY does not get to hold one silently.
    "OPERATOR-VERIFY prefix": _RECORD,
    # A draft explicitly held back. Not addressed to anyone, so voice, length and link
    # claims are moot, but a fabrication in a held draft is still a fabrication that a
    # later session can pick up and send, so R3 and R6 stay live.
    "DO NOT SEND": _RECORD,
    "NOT SENT": _RECORD,
    # A killed phrase, preserved so it cannot be reused. R3 MUST be silent here or the
    # repo's own memory trips the gate, and the fix an agent reaches for under pressure
    # is to DELETE the record: the wrong direction, since the record is the honest
    # part. The ONE row that silences the truth alarms, and it should stay narrow in
    # practice: this label has to be typed on purpose.
    "RETRACTED": _RECORD | frozenset({"R3", "R6", "R10", "R12"}),
    # THE NARROWING. An `OPERATOR-VERIFY:` line trailing a real draft annotates the
    # EVIDENCE for a claim: the documented escape hatch for facts an agent cannot
    # fetch. It says nothing whatever about whether the copy is honest, in voice, or
    # inside the 300-character cap, and it may not pretend otherwise.
    "OPERATOR-VERIFY inline": frozenset({"R1", "R2", "R7"}),
}

# Every block an annotation silenced on the last check_dossier() run:
# (where, mark, rules). Printed into the NOT-checked line with a count, because a gate
# that turns itself off without saying so is worse than no gate: the PASS is trusted.
_SUPPRESSED: list[tuple[str, str, tuple[str, ...]]] = []

# Rule 8: the pre-send research gate.
# Before ANY outbound copy ships, the dossier must carry pre-send-check.md with every
# item below marked [x]. A dossier whose outbound was sent before this rule existed
# carries SENT-BEFORE-RULE with the send date instead.
PRESEND_ITEMS = [
    ("FULL-TEXT", "the primary posting's full text is stored in the dossier as jd-<slug>.md (or, if it is kept with the other sources, under sources/ with jd/posting in its name) and was read"),
    ("MEDIA", "every image/video attached to the posting was VIEWED WITH EYES and stored (or 'none attached' stated after checking)"),
    ("NO-ANSWERED-QUESTIONS", "every question in the outbound copy was checked against the full posting INCLUDING its media; none asks what the posting already answers"),
    ("PERSON", "the recipient's profile AND their public WORK (portfolio, posts, writing) were hunted, fetched, and stored under sources/, or a per-person NOTHING-FOUND is recorded; messages may reference only fetched work. A dossier with no message to a named person (outreach is on demand) says so on this line: the cover and answers name no person"),
    ("COMPANY", "the company's official site and careers/ATS surface were checked this session"),
    ("ABSENCE-CLAIMS", "every 'not stated / does not exist' claim names exactly which surfaces were checked"),
]
GRANDFATHER_MARK = "SENT-BEFORE-RULE"


def norm(s: str) -> str:
    """Fold the typography that makes verbatim matching fail for cosmetic reasons."""
    s = unicodedata.normalize("NFKC", s)
    for a, b in [("’", "'"), ("‘", "'"), ("“", '"'), ("”", '"'),
                 ("\u2014", " "), ("\u2013", "-"), (" ", " ")]:
        s = s.replace(a, b)
    return re.sub(r"\s+", " ", s).strip().lower()


_HISTORY_SKIPPED: list[str] = []

_DEAD_STATUSES = ("rejected", "passed", "withdrawn", "ghosted")


def _dossier_status_if_dead(folder: Path) -> str | None:
    """Return the tracker status if this dossier is dead (rejected/passed/withdrawn/ghosted), else None.

    Authority is pipeline/tracker.html, which only your real outcomes update, so a dossier can
    never mark ITSELF dead to dodge a gate. A read failure returns None: the gate stays ON. That
    direction is deliberate: an unreadable tracker must never silently exempt a live dossier.
    """
    try:
        t = (Path(__file__).resolve().parents[1] / "pipeline" / "tracker.html").read_text(encoding="utf-8")
    except Exception:
        return None
    for m in re.finditer(r'\{co:"[^"]+"[^}]*\}', t):
        s = m.group(0)
        if re.search(r'folder:"applications/' + re.escape(folder.name) + r'/?"', s):
            st = re.search(r'status:"([a-z]+)"', s)
            return st.group(1) if st and st.group(1) in _DEAD_STATUSES else None
    return None


class Finding:
    def __init__(self, rule: str, where: str, detail: str, evidence: str = ""):
        self.rule, self.where, self.detail, self.evidence = rule, where, detail, evidence

    def __str__(self) -> str:
        line = f"  [{self.rule}] {self.where}\n        {self.detail}"
        if self.evidence:
            line += f"\n        > {self.evidence}"
        return line


# A job posting is the COMPANY's words. It may source a claim about the role; it may
# NEVER source a human being's speech. Detected by filename, because a posting does not
# always live at `jd-*.md`; other stored postings under sources/ carry names like
# `sources/<company>-jd-<role>.md` or `sources/posting-<role>.md`. Deliberately NOT
# matching bare "post": `<person>-linkedin-post.md` is a person's own writing and is
# exactly the file that SHOULD source their speech.
_EM_DASH = "\u2014"  # written as an escape so no dash character sits in this file
JD_FILENAME_RE = re.compile(r"(?:^|[-_])(jd|job|jobs|jobdesc|posting|postings|req|requisition)(?:[-_]|$)")

def stored_posting(folder: Path) -> list[Path]:
    """Where a dossier keeps its job posting: `jd-*.md` at the dossier root (the template's place),
    or a jd/posting-named file under sources/. Either one satisfies R8 FULL-TEXT."""
    found = sorted(p for p in folder.glob("jd-*.md") if p.name != "jd-map.md")
    src = folder / "sources"
    if src.is_dir():
        found += [p for p in sorted(src.glob("*.md")) if JD_FILENAME_RE.search(p.stem.lower())]
    return found


# How much of a file counts as its "header" for the does-this-belong-to-them test: the
# `url:` / `fetched:` block plus the page title and opening content.
HEADER_CHARS = 2000
# How far from a quotation the person's name may sit and still count as attribution
# inside the source itself. This is what makes a shared page (a team page, a company
# blog carrying several people's quotes) able to legitimately source one person.
NEIGHBOURHOOD_CHARS = 500


class SourceFile:
    """One stored primary source, kept SEPARATE from every other one.

    The whole point: a match must carry its owner. Concatenating these was the bug.
    """

    __slots__ = ("name", "text", "is_jd")

    def __init__(self, name: str, text: str):
        self.name = name
        self.text = norm(text)
        stem = Path(name).name.rsplit(".", 1)[0].lower()
        self.is_jd = bool(JD_FILENAME_RE.search(stem))

    @property
    def filename_words(self) -> str:
        return re.sub(r"[-_.]+", " ", Path(self.name).name.rsplit(".", 1)[0].lower())

    def carries(self, nquote: str) -> bool:
        return bool(nquote) and nquote in self.text

    def mentions(self, needle: str, nquote: str = "") -> bool:
        """Does this file tie `needle` (a person's name) to itself, or to `nquote`?

        Three acceptance paths, cheapest first:
          1. the FILENAME says so  (`person-name-linkedin.md`, `namewhatever-profile.md`)
          2. the HEADER says so    (the `url:`/`fetched:` block and the page title)
          3. the name sits within NEIGHBOURHOOD_CHARS of the quotation IN THE FILE,
             which is the strongest signal of all, and the one that lets a team page
             or a multi-quote article correctly source the person it attributes to.
        """
        if not needle:
            return False
        if needle in self.filename_words or needle in self.text[:HEADER_CHARS]:
            return True
        if nquote:
            i = self.text.find(nquote)
            if i >= 0:
                lo = max(0, i - NEIGHBOURHOOD_CHARS)
                hi = i + len(nquote) + NEIGHBOURHOOD_CHARS
                return needle in self.text[lo:hi]
        return False


class Sources:
    """The per-file index that replaced the ownerless haystack (see the module docstring).

    `.haystack` is preserved so the ORIGINAL "does it exist anywhere" answer stays
    available as the lower-severity signal underneath the ownership answer. Coverage
    was added, never traded away.
    """

    def __init__(self, files: list[SourceFile]):
        self.files = files
        self.haystack = " \n ".join(f.text for f in files)

    @property
    def names(self) -> list[str]:
        return [f.name for f in self.files]

    def __bool__(self) -> bool:
        return bool(self.files)

    def owners(self, quote: str) -> list[SourceFile]:
        """EVERY file carrying this quotation, so the caller can ask WHOSE it is."""
        nq = norm(quote)
        return [f for f in self.files if f.carries(nq)]


def load_sources(folder: Path) -> Sources:
    """Index every stored primary source, ONE ENTRY PER FILE.

    Two kinds count as primary:
      sources/*.md  : verbatim fetched page text (a person's own words)
      jd-*.md       : the verbatim job posting, pulled from the ATS with its URL and date
    Nothing else. A claim is not sourced because another file in this repo repeats it,
    and a person's claim is not sourced because the COMPANY's posting happens to
    contain the same sentence.
    """
    files: list[SourceFile] = []
    sdir = folder / "sources"
    if sdir.is_dir():
        for f in sorted(sdir.glob("*.md")):
            files.append(SourceFile(f"sources/{f.name}", f.read_text(encoding="utf-8", errors="replace")))
    for f in sorted(folder.glob("jd-*.md")):
        if f.name == "jd-map.md":  # the agent's own map: it can never source a quotation
            continue
        files.append(SourceFile(f.name, f.read_text(encoding="utf-8", errors="replace")))
    return Sources(files)


# WHO is this quotation attributed to?
# The load-bearing question, and the one that decides whether a posting may source it.
# Both detectors are PROXIMITY-BOUND to the quotation (the window below), never
# block-wide, because a block-wide detector produces false positives on an honest
# posting quote whose "you wrote" trigger sits several paragraphs away. A gate that
# cries wolf gets disabled.
ATTRIBUTION_WINDOW = 150

# The copy names a DOCUMENT as the speaker. Then a posting/JD-class source is exactly
# right, and R1's ownership test must stay quiet: "the job description can say ...",
# "the posting describes ...", "your listing says ...".
DOCUMENT_SPEAKER_RE = re.compile(
    r"\b(job description|jd|job ad|job post|posting|listing|req|requisition|"
    r"role description|the description|careers page|the ad|the spec|"
    r"the site|the website|the page|the docs|documentation|readme|changelog|"
    r"press release|announcement|the manifesto|the handbook)\b")

# The copy names the PERSON as the speaker. Second-person forms dominate here because
# every one of these messages is addressed to the person it quotes.
PERSON_SPEECH_RE = re.compile(
    r"\b(you (?:said|say|told|wrote|write|argued|argue|called|call|mentioned|framed|"
    r"described|describe|noted|asked|posted|put it|think|believe)|"
    r"in your words|as you put it|the bit about|"
    r"your (?:[\w'-]+ ){0,4}"
    r"(?:post|posts|note|thread|comment|essay|piece|article|talk|interview|writing|"
    r"words|line|point|bio|profile|newsletter|blog|video|podcast|answer|reply|tweet))\b")

# `<Somebody> said "..."`: third-person speech verb immediately before the quotation.
NEAR_SPEECH_VERB_RE = re.compile(
    r"\b(said|says|say|wrote|writes|told|argued|argues|puts? it|called|calls|"
    r"describ\w+|framed|frames|noted|notes|mentioned|mentions|asked|posted|quote[ds]?)\b")


def quote_attribution(block: str, quote: str) -> str:
    """'person' | 'document' | '': who the COPY says these words belong to.

    Proximity-bound: only the ATTRIBUTION_WINDOW characters immediately before the
    quotation are read. '' means the copy claims no speaker at all, in which case the
    original flat-haystack answer is the only one R1 asks (coverage preserved).
    """
    nb, nq = norm(block), norm(quote)
    i = nb.find(nq)
    if i < 0:
        i = nb.find(nq[:40])
    if i < 0:
        return ""
    pre = nb[max(0, i - ATTRIBUTION_WINDOW):i]
    # Person wins over document: "your listing" is still the recipient's listing, but
    # "you said" beats a stray "the page" every time.
    if PERSON_SPEECH_RE.search(pre):
        return "person"
    if DOCUMENT_SPEAKER_RE.search(pre):
        return "document"
    if NEAR_SPEECH_VERB_RE.search(pre[-90:]):
        return "person"
    return ""


# Headings under `## The messages` that are NOT a person. Ownership FAILS OPEN on these
# (checks skip): the cost of a wrong "not a person" is zero, the cost of a wrong
# "is a person" is a false positive, so this list is deliberately generous.
NON_PERSON_HEADINGS = {
    "none", "no", "not", "ruled", "unified", "drafted", "additional", "backup", "other",
    "others", "more", "how", "what", "why", "the", "notes", "note", "operator", "day",
    "wave", "pack", "misc", "tbd", "unknown", "remaining", "extra", "warm", "cold",
    "status", "summary", "index", "plan", "next", "sent", "retracted", "all", "everyone",
    "team", "people", "contacts", "nodes", "node", "hiring", "recruiters", "alumni",
    "ranked", "candidates", "targets", "pending", "open", "also", "first", "second",
    "third", "fourth", "fifth", "message", "messages", "draft", "drafts", "who", "where",
    "when", "which", "if", "after", "before", "optional", "bonus", "appendix", "honest",
    "gaps", "everyone", "nobody", "todo", "unsent", "held", "skip", "skipped",
}


def person_name_tokens(heading: str) -> list[str] | None:
    """Name tokens for a `### ` heading, or None when it is not confidently a person.

    Real headings this must survive:
        ### 1 · A Person, "a role at a company" (1st°, viewed ~2w ago)
        ### 1. A Person, Head of Product (THE hiring node) · **url**
        ### A Person, SHORT variant (253 chars, fits LinkedIn's 300-char note)
        ### 4. A B (Middle) Person, nurse at a company · https://...
        ### 1. A Person (recruiter who owns the req)
    and must REFUSE, so ownership fails open rather than crying wolf:
        ### None drafted yet · ### Ruled out / honest gaps · ### Unified pack (pointer)
        ### 4 · QX, the warm lane      (a nickname; no file could ever match it)
    """
    h = re.sub(r"^\s*[#\s]*\d+\s*[.)·\-\u2013\u2014]\s*", "", heading.strip())
    # Drop multi-word parentheticals ("(recruiter who owns the req)"); KEEP a
    # single-token one, which is how a second given name is written: "A (Middle) Person".
    h = re.sub(r"\(([^)]*)\)", lambda m: m.group(1) if len(m.group(1).split()) == 1 else " ", h)
    h = re.split(r"[\u2014\u2013·|]|\s-\s|https?:|[\"“”]|:|,", h)[0]
    h = re.sub(r"[^\w\s'.\-]", " ", h)
    toks: list[str] = []
    for raw in h.split():
        t = raw.strip("().,'\"").rstrip(".")
        if not t or not re.fullmatch(r"[A-Za-z][A-Za-z'\-]*", t):
            break
        toks.append(t)
    if not toks or len(toks) > 4:
        return None
    if toks[0].lower() in NON_PERSON_HEADINGS:
        return None
    if not any(len(t) >= 3 and t[0].isupper() for t in toks):
        return None  # "QX" and other initials-only nicknames: unmatchable, so skip
    return [t.lower() for t in toks]


def source_belongs_to(sf: SourceFile, tokens: list[str], quote: str) -> bool:
    """Does this source file plausibly belong to the person named by `tokens`?

    Full name OR surname, matched as a SUBSTRING so a concatenated filename style
    (`namehandle-linkedin-profile.md`) and a surname-only style
    (`person-surname-linkedin.md`) both resolve.
    """
    nq = norm(quote)
    full = " ".join(tokens)
    if sf.mentions(full, nq):
        return True
    surname = tokens[-1]
    if len(surname) >= 4 and sf.mentions(surname, nq):
        return True
    return False


_DM_WORDS = re.compile(r"\bdm\b|direct message|\binmail\b|\bemail\b", re.I)
_INMAIL_NEGATED = re.compile(r"inmail\s*:?\s*no\b[^;,)]*|\bno inmail\b[^;,)]*|inmail\s+not\b[^;,)]*", re.I)


def _sent_kinds_from_text(s: str) -> set[str]:
    s = _INMAIL_NEGATED.sub(" ", s)          # "(InMail: NO)" names the channel NOT used
    has_note = "connection note" in s.lower() or re.search(r"\bnote\b", s, re.I) is not None
    has_dm = _DM_WORDS.search(s) is not None
    if has_note and not has_dm:
        return {"note"}
    if has_dm and not has_note:
        return {"dm"}
    return {"note", "dm"}


def sent_kinds(section: str) -> set[str]:
    """Which of this person's messages already LEFT: {'note'}, {'dm'}, both, or none.

    Read from a dated SENT marker inside the person's section (outreach_format's ALREADY_SENT
    grammar). Only the SENTENCE carrying the marker says what left: "SENT 2024-01-02 (connection
    note). DM: send after accept." names the DM in a different sentence, as still to go, and
    reading the whole line would hide the unsent DM from every gate. An explicit not-yet-sent
    declaration in the section outranks the marker. Fails toward "nothing sent" (gate stays on).
    """
    try:
        from outreach_format import ALREADY_SENT, UNSENT_TAIL
    except Exception:
        return set()
    m = ALREADY_SENT.search(section)
    if not m or UNSENT_TAIL.search(section):
        return set()
    ls = section.rfind("\n", 0, m.start()) + 1
    le = section.find("\n", m.end())
    line = section[ls:(le if le != -1 else len(section))]
    stop_ = re.search(r"[.!?](?:\s|$)", line[m.end() - ls:])
    clause = line[: (m.end() - ls) + stop_.start()] if stop_ else line
    return _sent_kinds_from_text(clause)


def sendable_blocks(folder: Path) -> list[tuple[str, str, frozenset[str]]]:
    """(where, text, exempt_rules) for EVERY string a real human will actually read.

    This is deliberately narrow. A markdown blockquote in a documentation section is
    not sendable copy, and a linter that flags it will be turned off within a week.

    `exempt_rules` is empty for everything except an ANNOTATED referral block, and even
    there it is now a narrow row of ANNOTATION_EXEMPTIONS rather than "all of them".
    """
    out: list[tuple[str, str, frozenset[str]]] = []

    ref = folder / "referrals.md"
    if ref.exists():
        for person, section in extract_referral_sections(ref.read_text(encoding="utf-8")):
            # A message that already LEFT is history. Its copy-QUALITY rules (R4 length, R5 voice)
            # cannot be acted on, and leaving them red walls off the dossier, so the unsent DMs in
            # it cannot be rewritten. Sent-ness is per message KIND (sent_kinds above). The HONESTY
            # rules (R1/R2/R3/R6/R7/R10/R12) still run on sent copy: a fabrication that reached a
            # real person is the single most important thing this gate can find.
            left = sent_kinds(section)
            for kind, msg, exempt in message_blocks(section):
                where = f"referrals.md · {person} · {kind}"
                _record_suppression(where, annotation_exemption(msg)[0], exempt)
                if ("note" if "note" in kind.lower() else "dm") in left:
                    exempt = exempt | _SENT_COPY
                    _record_suppression(where, "already SENT (history): copy-quality rules only", _SENT_COPY)
                out.append((where, msg, exempt))

    cover = folder / "cover-letter" / "cover-note.md"
    if not cover.exists():
        cover = folder / "cover-note.md"          # backward-compat: an older dossier shape
    if cover.exists():
        parts = cover.read_text(encoding="utf-8").split("\n---\n")
        if len(parts) >= 3:  # the sendable letter lives between the first pair of fences
            # The label names the subfolder path, so a Stop hook that treats an untouched
            # cover-letter/ file as frozen history (the employer already has it) can read it.
            rel = cover.relative_to(folder).as_posix()
            out.append((f"{rel} · the sendable letter", parts[1], frozenset()))

    app = folder / "application.md"
    if app.exists():
        t = app.read_text(encoding="utf-8")
        # `Q\d` (single digit) would make every form answer from Q10 onward invisible to
        # the gate. `Q\d+` covers any question number; long ATS forms routinely run past
        # ten questions, so this matters on exactly the dossiers with the most typed-in
        # free text.
        for m in re.finditer(r"### Q\d+\..*?\n((?:>.*\n|\n)+)", t):
            body = "\n".join(l.lstrip("> ") for l in m.group(1).splitlines() if l.startswith(">"))
            if body.strip():
                out.append(("application.md · a form answer", body, frozenset()))
        # The template's shape: `3. "<question as printed>" -> <answer>` under `## Draft answers`.
        for sec in re.findall(r"(?ms)^##[ \t]+Draft answers\b[^\n]*\n(.*?)(?=^##[ \t]|\Z)", re.sub(r"(?s)<!--.*?-->", "", t)):
            sec = re.split(r"(?m)^#{3,6} ", sec)[0]
            for item in re.split(r"(?m)^[ \t]*(?=\d+\.[ \t])", sec)[1:]:
                num, body = item.split(".", 1)[0].strip(), re.split(r"\u2192|->", item, maxsplit=1)
                if len(body) == 2 and body[1].strip() and not body[1].strip().startswith("["):
                    out.append((f"application.md · draft answer {num}", body[1].strip(), frozenset()))

    return out


def extract_referral_sections(text: str) -> list[tuple[str, str]]:
    """Return (person_heading, section_body) for each numbered person in referrals.md.

    The sendable zone is everything after `## The messages` UP TO THE NEXT LEVEL-2
    HEADING, whatever it is named. An earlier version of this cut at one specific
    hardcoded heading name, which meant any dossier that closed `## The messages` with
    a differently-named (or absent) trailing heading had its trailing prose swept in as
    if it were outbound copy: a real false-positive risk, since that trailing prose is
    exactly where documentation/process notes tend to live. Cutting at the next `## `
    heading generically closes that regardless of what the heading is called.
    """
    if "## The messages" not in text:
        return []
    body = text.split("## The messages", 1)[1]
    body = re.split(r"\n## ", body, 1)[0]
    parts = re.split(r"\n### ", body)
    return [(p.split("\n", 1)[0].strip(), p) for p in parts[1:]]


def quoted_strings(s: str) -> list[str]:
    """Double-quoted spans of 3+ words. Short quotes are usually product names, not claims."""
    out = []
    for m in re.findall(r'"([^"]{6,300})"', s):
        if len(m.split()) >= 3:
            out.append(m)
    return out


def internal_record_mark(body: str) -> str:
    """The internal-record label PREFIXING this block, or '', rather than a bool.

    Every quote-block in a person's section counts as sendable copy by default, which is
    right for catching unlabelled drafts but would misfire on internal records that
    legitimately live in the same section: a `SENT LOG` recording what you confirmed
    with your own eyes on a profile, and a `RETRACTED` note preserving a killed phrase
    so it cannot be reused. Both quote a third party, so R1 would flag them as unsourced
    quotations, and the fix an agent reaches for under pressure is to DELETE the record.
    That is the wrong direction: the record is the honest part.

    The marker must PREFIX the block, so it is a deliberate label rather than a word
    buried in prose. That keeps the R8 hole shut: outbound copy cannot go dark by
    mentioning "sent log" mid-sentence.

    Returning the mark instead of True/False is what lets the exemption be NARROWED: the
    label no longer deletes the block from the gate, it selects a row of
    ANNOTATION_EXEMPTIONS (see the module docstring).
    """
    for mark in INTERNAL_RECORD_MARKS:
        if block_head(body).startswith(mark):
            return mark
    return ""


def block_head(body: str) -> str:
    """The block's opening, stripped of quoting, emphasis and status emoji, upper-cased.

    One helper for both marker families, so `**SENT LOG (date):**` and
    `⚠ **OPERATOR-VERIFY:** confirm ...` resolve by the same prefix law.
    """
    return body.lstrip("*_>#~ \t\n").lstrip("⚠🔴🟠🟡🟢✅⛔❌📌 ").lstrip("*_ ").upper()


def annotation_exemption(body: str) -> tuple[str, frozenset[str]]:
    """(label, rules this annotation may silence) for one quote-block. ('', empty) = none.

    PREFIX means the block IS a record for you. INLINE means real outbound copy that
    carries an annotation, and it gets the evidence-class exemption only.
    """
    mark = internal_record_mark(body)
    if mark:
        return mark, ANNOTATION_EXEMPTIONS[mark]
    if block_head(body).startswith("OPERATOR-VERIFY"):
        return "OPERATOR-VERIFY prefix", ANNOTATION_EXEMPTIONS["OPERATOR-VERIFY prefix"]
    if OPERATOR_MARK in body:
        return "OPERATOR-VERIFY inline", ANNOTATION_EXEMPTIONS["OPERATOR-VERIFY inline"]
    return "", frozenset()


def _record_suppression(where: str, mark: str, rules: frozenset[str]) -> None:
    """Remember a silenced block so the NOT-checked line can name it."""
    if not mark:
        return
    entry = (where, mark, tuple(sorted(rules)))
    if entry not in _SUPPRESSED:
        _SUPPRESSED.append(entry)


# Message-body extraction: label + body, robust to every house format.
# A dossier corpus written by several agents over time drifts into MULTIPLE body shapes
# for the same kind of content, none of them wrong, all of them different:
#   1. a `> ` blockquote at column 0
#   2. an INDENTED `  > ` blockquote (a list-continuation quote under a bullet)
#   3. an INDENTED plain-text block (a bold label, then a 2-space-indented body)
#   4. a fenced ``` code block
#   5. an INLINE body on the label line itself (`**Connection note** (223 chars): Hi …`)
#   6. a FLUSH-LEFT plain-text block (a bold label at column 0, then a column-0 body)
# and the labels themselves drift too: `**Connection note**` / `**First DM**` /
# `**Direct message**` alongside a newer house style like `**Note (...)**` /
# `**DM (...)**` / `**DM · Use InMail: NO**`.
#
# A parser that recognizes only shape 1 under the two original labels misses real,
# drafted outreach copy the moment a dossier is written in any of the other shapes: the
# copy is invisible to every rule below, and the gate reports a false PASS on content it
# never read. This version reads the body by STRUCTURE and derives the kind from the
# nearest message label, closing all six shapes.
#
# The deliberate restraints that keep this from crying wolf (a linter that flags
# documentation gets turned off within a week, which is why sendable_blocks is, and
# stays, deliberately narrow):
#   · An INDENTED or FLUSH-LEFT plain-text block is swept only when it is anchored to a
#     message LABEL, never arbitrary prose. Blockquotes and fences are swept anywhere in
#     a person's section, exactly as the old catch-all did for `>` blocks.
#   · The label regexes anchor the keyword to the START of the bold span (after an
#     optional `#N` ordinal), so a bold PROSE sentence that merely mentions the words
#     ("**Messages: NOT-DRAFTED … (profile · connection note · DM) …**",
#      "**The question in the DM was checked …**") is NOT read as a label.
#   · A flush-left body stops at the next label, heading, rule, blockquote/fence, italic
#     grounding note, or operator line, so it collects the message, not the prose after.

# An optional ordinal prefix inside the bold: "#1 ", "2. ", "3 · ".
_LABEL_ORD = r"(?:#?\s*\d+\s*[.):·\-\u2013\u2014]*\s*)?"
# A DM label wins over a note label: a DM label routinely names its InMail alternative,
# e.g. "**First DM (Use InMail: NO, free connection note is available)**", so a loose
# note pattern would otherwise claim the DM's body and R4 would cap a long DM at 300.
# Keyword anchored to the START of the bold span (after the optional ordinal) so a bold
# prose sentence that only mentions "DM"/"note" mid-sentence is not mistaken for a label.
# The tail is unbounded WITHIN the line (`[^*\n]*` stops at the first `*`/newline, i.e.
# the closing `**`): the keyword-at-START anchor is what rejects prose, so no length cap
# is needed, and a real label with a verbose qualifier must not be missed: a missed
# label lets a preceding flush-left body run through it.
_DM_LABEL = re.compile(
    rf"\*\*\s*{_LABEL_ORD}(?:First\s+DM|Direct\s+message|DM)\b[^*\n]*\*\*", re.I)
_NOTE_LABEL = re.compile(
    rf"\*\*\s*{_LABEL_ORD}(?:Connection\s+note|Connection\s+request|Note)\b[^*\n]*\*\*", re.I)
# `**Note on the req ID:**` / `**Note on the req reference:**` are operator annotations,
# never sendable copy: they must not be read as a message label.
_NOTE_ANNOTATION = re.compile(r"\*\*\s*Note\s+on\b", re.I)
# A section (or an inline body) that explicitly says there is nothing to send is
# legitimately empty; fail-closed must not cry wolf on it (a research-stage roster with
# no drafted copy yet, or an email-only channel with no LinkedIn note to draft).
_NOT_SENDABLE = re.compile(
    r"\b(not\s+drafted|not\s+sendable|not\s+applicable|none\s+(are\s+)?drafted|no\s+message|"
    r"no\s+recipient|no\s+draft|no\s+second\s+note|superseded|do\s+not\s+use|"
    r"invite\s+already\s+pending|excluded)\b", re.I)
# Where a FLUSH-LEFT body ends: the next label, a heading, a horizontal rule, a
# blockquote/fence (a differently-shaped body), an italic grounding note `*(…)*`, or an
# operator line. Everything up to that boundary is the message.
_BODY_BOUNDARY = re.compile(
    r"^\s*(?:#{1,6}\s|-{3,}\s*$|>|```|\*\(|\*[A-Z].*\*\s*$|"
    r"(?:🔴|⚠|🎯|✅|📌)|\*{0,2}OPERATOR-VERIFY|\*\*OPERATOR)")


def _label_kind(line: str) -> str | None:
    """'DM' | 'connection note' | None: the message kind a bold label declares."""
    if _DM_LABEL.search(line):
        return "DM"
    if _NOTE_ANNOTATION.search(line):
        return None
    if _NOTE_LABEL.search(line):
        return "connection note"
    return None


def has_message_label(section: str) -> bool:
    """Does this section carry a bold outreach-message label at all?

    Used by the FAIL-CLOSED check in check_dossier: a section with a message label but
    zero extracted blocks means real outreach copy went UNPARSED, and the whole rule set
    ran on nothing, a loud finding, never a silent pass. A section that carries no such
    label (a "None drafted / NOT DRAFTED" research-stage roster) stays clean, so the
    backstop never fires on a legitimately empty section.
    """
    return any(_label_kind(l) for l in section.splitlines())


def _quote_body(lines: list[str], i: int) -> tuple[str, int]:
    """Collect a contiguous blockquote: `>` at col 0 OR indented `  > `, from line i."""
    body = []
    while i < len(lines) and lines[i].lstrip().startswith(">"):
        s = lines[i].lstrip()
        body.append(s[2:] if s.startswith("> ") else s[1:])
        i += 1
    return "\n".join(body), i


def _fence_body(lines: list[str], i: int) -> tuple[str, int]:
    """Collect a fenced ``` code block; lines[i] is the opening fence."""
    body = []
    i += 1
    while i < len(lines) and not lines[i].lstrip().startswith("```"):
        body.append(lines[i])
        i += 1
    i += 1  # consume the closing fence (past-end is harmless)
    return textwrap.dedent("\n".join(body)).strip("\n"), i


def _indented_body(lines: list[str], i: int) -> tuple[str, int]:
    """Collect an indented (>= 2 spaces or a tab) plain-text block; blanks preserved as
    paragraph breaks; stops at the first non-blank line indented < 2 (the next label)."""
    body = []
    while i < len(lines):
        l = lines[i]
        if l.strip() == "":
            body.append("")
            i += 1
            continue
        if l.startswith("\t") or (len(l) - len(l.lstrip(" ")) >= 2):
            body.append(l)
            i += 1
            continue
        break
    return textwrap.dedent("\n".join(body)).strip("\n"), i


def _inline_body(label_line: str) -> str:
    """Body text written on the SAME line as the label, or '' (shape 5).

    `**Connection note** (223 chars): Hi Sam, …`  ->  "Hi Sam, …"
    Strips the leading `(N chars)` / `(Use InMail: …)` qualifier parentheticals and the
    separating colon. Returns '' when nothing sendable follows the label (the body is on
    the next lines instead), e.g. `**Note (270 chars):**` or `**DM …:** ` then a newline.
    """
    m = re.search(r"\*\*.*?\*\*", label_line)
    if not m:
        return ""
    rest = label_line[m.end():]
    prev = None
    while rest != prev:                        # peel one or more leading parentheticals
        prev = rest
        rest = re.sub(r"^\s*\([^)]*\)", "", rest)
    return rest.lstrip(" :·\u2013\u2014-\t").strip()


def _flush_left_body(lines: list[str], i: int, single_para: bool = False) -> tuple[str, int]:
    """Collect a column-0 plain-text body after a label (shape 6), stopping at the next
    label / heading / rule / blockquote / fence / grounding note / operator line (see
    _BODY_BOUNDARY). Anchored to a label by the caller, never used on free prose.

    `single_para=True` (a connection note, always one paragraph under LinkedIn's 300-char
    cap) stops at the FIRST blank line, so a trailing annotation paragraph after the note
    is not swept into the message. A DM is multi-paragraph, so it spans blank lines until
    a structural boundary."""
    body = []
    while i < len(lines):
        l = lines[i]
        if l.strip() == "":
            if single_para and body:            # a note ends at its first blank line
                break
            body.append("")
            i += 1
            continue
        if _label_kind(l.strip()) or _BODY_BOUNDARY.match(l):
            break
        body.append(l)
        i += 1
    return "\n".join(body).strip("\n"), i


def message_blocks(section: str) -> list[tuple[str, str, frozenset[str]]]:
    """(kind, text, exempt_rules) for every sendable quote-block in a person's section.

    Reads the body by STRUCTURE (blockquote, col-0 or indented; fenced ```; or a
    label-anchored indented/flush-left block), so it is robust to every house format in
    the corpus rather than one hardcoded shape. See the format note above.

    The third element is the set of rules an ANNOTATION on the block may legitimately
    silence; every rule outside that set still runs on it. See ANNOTATION_EXEMPTIONS.
    """
    lines = section.split("\n")
    blocks: list[tuple[str, str, frozenset[str]]] = []
    seen: set[str] = set()
    current_kind: str | None = None  # kind implied by the nearest preceding label

    def add(kind: str | None, body: str) -> None:
        body = body.strip("\n")
        if not body.strip():
            return
        key = norm(body)
        if key in seen:
            return
        blocks.append((kind or "message", body, annotation_exemption(body)[1]))
        seen.add(key)

    i, n = 0, len(lines)
    while i < n:
        stripped = lines[i].strip()

        k = _label_kind(stripped)
        if k:
            current_kind = k
            # Shape 5: an inline body on the label line itself (>= 20 chars of real copy,
            # never a short trailing qualifier remnant). A not-sendable inline ('not
            # applicable (email)') consumes the label without adding a block.
            inline = _inline_body(lines[i])
            if len(inline) >= 20:
                if not _NOT_SENDABLE.search(inline):
                    add(k, inline)
                i += 1
                continue
            j = i + 1
            while j < n and lines[j].strip() == "":  # skip blanks after the label line
                j += 1
            if j < n and lines[j].lstrip().startswith("```"):
                body, i = _fence_body(lines, j)
                add(k, body)
                continue
            if j < n and lines[j].lstrip().startswith(">"):
                body, i = _quote_body(lines, j)
                add(k, body)
                continue
            if j < n and (lines[j].startswith("\t")
                          or (len(lines[j]) - len(lines[j].lstrip(" ")) >= 2)):
                body, i = _indented_body(lines, j)
                add(k, body)
                continue
            # Shape 6: a flush-left (column-0) plain-text body under the label. A
            # connection note is one paragraph (stops at its first blank line); a DM
            # spans paragraphs to a structural boundary.
            if j < n and not _label_kind(lines[j].strip()) and not _BODY_BOUNDARY.match(lines[j]):
                body, i = _flush_left_body(lines, j, single_para=(k == "connection note"))
                add(k, body)
                continue
            i += 1
            continue

        # Bare bodies (no message label just before): keep the old catch-all's reach, so
        # any blockquote or fence in a person's section is sendable copy, classified by
        # the nearest preceding label. Indented plain text is NOT swept here (only when
        # label-anchored above), so documentation prose never trips the gate.
        if stripped.startswith("```"):
            body, i = _fence_body(lines, i)
            add(current_kind, body)
            continue
        if stripped.startswith(">"):
            body, i = _quote_body(lines, i)
            add(current_kind, body)
            continue

        i += 1

    return blocks


# R11: THE CARD RULE, AS A GATE.
#
# A tailoring record kept as prose alone (in `resume/tailoring.md`) is enforced by
# nothing, and prose drifts from reality in both directions at once: a card can be
# marked "OUT" while still shipping in the cover letter, and a card can be marked "IN"
# while never actually appearing anywhere a recipient reads. Either way, the record
# itself becomes false, which is worse than no record, because the next session trusts
# it. So: a card marked IN must APPEAR in the shipped copy, and a card marked OUT must
# be ABSENT from every artifact, résumé bullets included.

# name -> (regex that detects the card in copy, regex that detects it in a declaration)
# Ships EMPTY. This is for R11's "which real strengths did you lead with vs. hold back
# per application" check; add your own entries once you have real positioning facts
# worth tracking (a scale metric, a specific past role, a specific technical claim).
CARD_SIGNATURES: dict[str, tuple[str, str]] = {}

# Artifacts a human actually receives. resume.html is INCLUDED on purpose: a card
# rechecked only against the cover letter and the form, and never against the résumé
# itself, would miss the exact surface most likely to carry it by default.
def _card_artifacts(folder: Path) -> list[tuple[str, str]]:
    out = []
    for rel in ("resume/resume.html", "cover-letter/cover-note.md", "application.md"):
        f = folder / rel
        if not f.exists():
            continue
        txt = f.read_text(encoding="utf-8", errors="replace")
        if rel.endswith(".html"):
            txt = re.sub(r"<[^>]+>", " ", txt)
        elif rel.endswith("cover-note.md"):
            # ONLY the sendable body, which sits between the first pair of --- fences.
            # The rest of the file is process commentary a recipient never sees;
            # matching a card there is a false positive, and a gate that cries wolf
            # gets ignored.
            parts = txt.split("\n---\n")
            if len(parts) >= 3:
                txt = parts[1]
        out.append((rel, txt))
    return out


def check_card_rule(folder: Path, findings: list) -> None:
    """R11: reconcile resume/tailoring.md's declared cards against the real artifacts."""
    tf = folder / "resume" / "tailoring.md"
    if not tf.exists():
        # Deliberately silent. A dossier built before R11 existed (or a dead one, which
        # stays read-only forever) has no declaration, and nagging about it would make
        # every historical dossier red, and a gate that is always red gets ignored. R11's
        # job is to catch a declaration that CONTRADICTS the artifacts, not to demand
        # the file.
        return

    decl = tf.read_text(encoding="utf-8", errors="replace")
    def _seg(label: str) -> str:
        m = re.search(rf"\*\*Cards {label}:\*\*(.*?)(?=\*\*Cards |\n## |\Z)", decl, re.S | re.I)
        return m.group(1) if m else ""
    seg_in, seg_out = _seg("IN"), _seg("OUT")
    if not seg_in and not seg_out:
        findings.append(Finding("R11", "resume/tailoring.md",
            "No '**Cards IN:**' / '**Cards OUT:**' declaration found, so the card rule is unenforceable here."))
        return

    artifacts = _card_artifacts(folder)
    # An OUT declaration may legitimately mean "out of the cover and form answers, but
    # retained in the résumé bullet", because the résumé is one fixed page. The gate
    # accepts that ONLY when the declaration says it in words; an unqualified OUT that
    # is contradicted by the artifacts stays a failure.
    retention_declared = bool(re.search(r"retained in the r[eé]sum", seg_out, re.I))
    for card, (copy_rx, decl_rx) in CARD_SIGNATURES.items():
        declared_in  = bool(re.search(decl_rx, seg_in, re.I))
        declared_out = bool(re.search(decl_rx, seg_out, re.I))
        if declared_in and declared_out:
            findings.append(Finding(
                "R11", "resume/tailoring.md",
                f"Card '{card}' is named in BOTH the IN and OUT declarations, so the card rule "
                f"cannot be enforced for it. Say which one it is. A silent skip here is exactly "
                f"how a contradictory declaration stays invisible."))
            continue
        if not declared_in and not declared_out:
            continue  # simply not declared for this target
        present = [rel for rel, txt in artifacts if re.search(copy_rx, txt, re.I)]
        # The résumé is a fixed one-page document whose bullets are the same for every
        # target by design; "OUT" there would mean rewriting it per application. So OUT
        # is ENFORCED on the persuasion surfaces the tailoring step actually controls
        # (the cover note and the form's free-text), and a card left standing in the
        # résumé is reported separately so the RECORD stays true either way.
        persuasion = [r for r in present if r != "resume/resume.html"]
        resume_only = present and not persuasion
        if declared_out and persuasion:
            findings.append(Finding(
                "R11", "resume/tailoring.md",
                f"Card '{card}' is declared **OUT** but still appears in: {', '.join(persuasion)}. "
                f"Either cut it from those artifacts or correct the declaration. A tailoring "
                f"record that misstates what shipped is worse than none."))
        elif declared_out and resume_only and not retention_declared:
            findings.append(Finding(
                "R11", "resume/tailoring.md",
                f"Card '{card}' is declared **OUT** but is retained in resume/resume.html. That is "
                f"legitimate (the résumé bullets are fixed), but the declaration must SAY so: write "
                f"'OUT of the cover and form answers; retained in the résumé bullet'. An unqualified "
                f"OUT is a false record."))
        if declared_in and not present:
            findings.append(Finding(
                "R11", "resume/tailoring.md",
                f"Card '{card}' is declared **IN** but appears in NO outbound artifact "
                f"({', '.join(rel for rel, _ in artifacts) or 'none found'}). Recording the "
                f"intent is not executing it."))


# Which rules actually got to run on the last check_dossier() call. The banner used to build its
# "checked:" line from the static rule registry in this module's docstring, so it would claim
# R0-R12 had run even when R0 short-circuited and only R0 had. That is a lie by omission inside the
# honesty gate: the exact "verdict without its blind spots" failure the scope line exists to
# prevent.
_RULES_SKIPPED: list[str] = []
_RULES_NA: list[str] = []

_DECK_SKIP = {"sources", "assets", "engine", "js", "css", "review", "tools", "embeds", "node_modules"}


def _is_deck_dir(p: Path) -> bool:
    return p.is_dir() and "deck" in p.name.lower()


def deck_text_files(deck: Path) -> list[Path]:
    """Slide HTML and notes Markdown of one deck folder, excluding code, captures and work logs."""
    out = []
    for f in sorted(deck.rglob("*")):
        rel = f.relative_to(deck).parts
        if (f.is_file() and f.suffix.lower() in (".md", ".html") and not (set(rel[:-1]) & _DECK_SKIP)
                and not re.fullmatch(r"(?:.*-)?log\.md", f.name, re.I)):
            out.append(f)
    return out


def prep_surfaces(folder: Path) -> list[tuple[str, str]]:
    """(where, text) for interview-prep.md, calls/**/*.md, deck slides + notes, correspondence/**/*.md.

    Call transcripts (*transcript*) stay out: they record what was said, not planned copy.
    """
    files: list[Path] = []
    for name in ("interview-prep.md",):
        if (folder / name).is_file():
            files.append(folder / name)
    for sub in ("calls", "correspondence"):
        if (folder / sub).is_dir():
            files.extend(f for f in sorted((folder / sub).rglob("*.md")) if "transcript" not in f.name.lower())
    for d in sorted(p for p in folder.iterdir() if _is_deck_dir(p)):
        files.extend(deck_text_files(d))
    out = []
    for f in files:
        try:
            out.append((f.relative_to(folder).as_posix(), f.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            pass
    return out


# Rule 16: jd-map.md
JD_MAP_REQUIRED_FROM = "2026-12-25"
_MAP_TYPES = {"must", "preferred", "hard-gate", "posting"}
_MAP_FITS = {"STRONG", "ADJACENT", "GAP"}
_KB18_ID = re.compile(r"\bKB-?18[-\s]+([CSOR]\d+)\b")
_KB12_SEC = re.compile(r"\bKB-?12\s*§\s*(\d+[a-z]?(?:-bis)?(?:\.\d+[a-z]?)?)", re.I)
_POSTING = re.compile(r"\bposting:\s*`?([^\s`,;)]+)")
_KB18_SECTIONS = {"C": "Choices", "S": "Stories", "O": "Opinions", "R": "Reasons"}


def kb18_ids(root: Path) -> set[str]:
    """IDs defined in knowledge-base/18-in-your-own-words.md (Choices C, Stories S, Opinions O, Reasons R)."""
    try:
        t = (root / "knowledge-base" / "18-in-your-own-words.md").read_text(encoding="utf-8")
    except OSError:
        return set()
    out: set[str] = set()
    for m in re.finditer(r"^##\s+(Choices|Stories|Opinions|Reasons)\b.*$", t, re.M):
        sec = t[m.end():]
        nxt = re.search(r"^##\s", sec, re.M)
        letter = {v: k for k, v in _KB18_SECTIONS.items()}[m.group(1)]
        out |= {i for i in re.findall(r"^\|\s*([CSOR]\d+)\s*\|", sec[: nxt.start() if nxt else len(sec)], re.M)
                if i.startswith(letter)}
    return out


def kb12_sections(root: Path) -> set[str]:
    """Section numbers headed in knowledge-base/12-application-answers.md."""
    try:
        t = (root / "knowledge-base" / "12-application-answers.md").read_text(encoding="utf-8")
    except OSError:
        return set()
    return {m.lower() for m in re.findall(r"^#{2,3}\s+(\d+[a-z]?(?:-bis)?(?:\.\d+[a-z]?)?)\.?\s", t, re.M)}


def _words_only(s: str) -> str:
    """Letters and digits only, one space apart: markdown, HTML and punctuation never decide a match."""
    s = norm(html.unescape(re.sub(r"<[^>]+>", " ", s)))
    return " ".join(re.findall(r"[^\W_]+", s))


def _posting_side(p: str) -> bool:
    """True for paths describing the employer (stored posting, JD copy, company research)."""
    return bool(re.search(r"(^|/)(sources/|jd-(?!map\.md)[^/]*\.md$|company-research\.md$)", p))


def facts_ids(root: Path) -> set[str]:
    """IDs defined in knowledge-base/00-facts.md (`**F-...**` entries and table first cells)."""
    try:
        t = (root / "knowledge-base" / "00-facts.md").read_text(encoding="utf-8")
    except OSError:
        return set()
    return set(re.findall(r"\*\*(F-[A-Z0-9][A-Z0-9-]*)\*\*", t)) | set(
        re.findall(r"^\|\s*(F-[A-Z0-9][A-Z0-9-]*)\s*\|", t, re.M)
    )


def _cells(line: str) -> list[str]:
    return [c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def check_jd_map(folder: Path, findings: list, root: Path | None = None) -> None:
    root = root or Path(__file__).resolve().parents[1]
    try:
        import forward_only
        if forward_only.exempt(folder, "jd-map"):
            _HISTORY_SKIPPED.append("R16 jd map: NOT RUN, this dossier was started before that rule")
            return
    except Exception:
        pass
    jm = folder / "jd-map.md"
    if not jm.is_file():
        from datetime import datetime
        for pdf in sorted((folder / "resume").glob("*.pdf")) if (folder / "resume").is_dir() else []:
            built = datetime.fromtimestamp(pdf.stat().st_mtime).strftime("%Y-%m-%d")
            if built >= JD_MAP_REQUIRED_FROM:
                findings.append(Finding(
                    "R16", "jd-map.md",
                    f"resume/{pdf.name} was rendered {built} and this dossier has no jd-map.md. "
                    "Map the JD first (/wave stage 4b).",
                ))
                break
        return
    lines = jm.read_text(encoding="utf-8").split("\n")
    head_i = next((i for i, l in enumerate(lines) if l.lstrip().startswith("|")
                   and all(k in l.lower() for k in ("requirement", "type", "evidence", "fit"))), None)
    if head_i is None:
        findings.append(Finding(
            "R16", "jd-map.md",
            "no requirements table (a | # | Requirement | Type | Evidence | Fit | ... header), "
            "so nothing maps the JD to real work.",
        ))
        return
    cols = [re.sub(r"[*_`]", "", c).strip().lower() for c in _cells(lines[head_i])]
    ix = {k: next((n for n, c in enumerate(cols) if c.startswith(k)), None)
          for k in ("#", "requirement", "type", "evidence", "fit")}
    absent = [k for k in ("requirement", "type", "evidence", "fit") if ix[k] is None]
    if absent:
        findings.append(Finding("R16", "jd-map.md", f"the requirements table has no column that starts with "
                                f"{', '.join(absent)}: copy the header from /wave step 4b."))
        return
    known = facts_ids(root)
    k18 = kb18_ids(root)
    k12 = kb12_sections(root)
    saved = stored_posting(folder)
    app = folder / "application.md"
    said = _words_only("\n".join(p.read_text(encoding="utf-8", errors="replace") for p in saved + [app] if p.is_file()))
    if not saved:
        findings.append(Finding("R16", "jd-map.md", "the posting it maps is not saved in this dossier (no jd-<slug>.md, "
                                "no posting under sources/), so no row can be checked. Save it first (/wave stage 3)."))
    gaps: list[tuple[str, str]] = []
    rows = 0
    for l in lines[head_i + 2:]:
        if not l.lstrip().startswith("|"):
            break
        c = _cells(l)
        if len(c) < len(cols):
            c += [""] * (len(cols) - len(c))
        rid = c[ix["#"]] if ix["#"] is not None else str(rows + 1)
        rows += 1
        typ = re.sub(r"[*_`]", "", c[ix["type"]]).strip().lower()
        fit = re.sub(r"[*_`]", "", c[ix["fit"]]).strip().upper()
        where = f"jd-map.md · {rid}"
        if typ not in _MAP_TYPES:
            findings.append(Finding("R16", where, f"Type is '{typ}', not one of must / preferred / hard-gate / posting."))
        if typ == "posting":
            if fit not in {"N/A", "-", "\u2014", ""}:
                findings.append(Finding(
                    "R16", where,
                    f"a posting row (a fact about the employer) has Fit '{fit}'; write n/a.",
                ))
        elif fit not in _MAP_FITS:
            findings.append(Finding("R16", where, f"Fit is '{fit}', not one of STRONG / ADJACENT / GAP."))
        req_text = c[ix["requirement"]] if ix["requirement"] is not None else ""
        for quote in re.findall(r'["\u201c]([^"\u201d]+)["\u201d]', html.unescape(req_text)) if saved else ():
            for part in re.split(r"\.\.\.|\u2026|\[[^\]]*\]", quote):
                w = _words_only(part)
                if len(w.split()) >= 3 and f" {w} " not in f" {said} ":
                    findings.append(Finding("R16", where, "the requirement is quoted, but these words are not in the "
                                            "saved posting or its form questions. Copy the posting's own line.", part.strip()[:160]))
        if fit == "GAP" and typ != "posting":
            gaps.append((rid, req_text))
            continue
        ev = c[ix["evidence"]]

        def exists(p: str) -> bool:
            p = re.sub(r":\d.*$", "", p)
            return (root / p).exists() or (folder / p).exists()

        ids = re.findall(r"\bF-(?:[A-Z0-9][A-Z0-9-]*)?[A-Z0-9]\b", ev)
        bad = [i for i in ids if i not in known]
        k18_cited = _KB18_ID.findall(ev)
        if "18-in-your-own-words" in ev:
            k18_cited += re.findall(r"\b([CSOR]\d+)\b", ev)
        bad += [f"KB18-{i}" for i in k18_cited if i not in k18]
        k12_cited = _KB12_SEC.findall(ev)
        bad += [f"KB-12 §{i}" for i in k12_cited if i.lower() not in k12]
        posting = [p.rstrip(".,;:)") for p in _POSTING.findall(ev)]
        bad += [f"posting: {p} (no such file)" for p in posting if not exists(p)]
        rest = _POSTING.sub(" ", ev)
        paths = [p.rstrip(".,;:)") for p in re.findall(r"[\w.@~-]*/[\w./@~ -]*?\.\w+|[\w.@~-]+/[\w.@~/-]+", rest)]
        user_path = any(exists(p) and not _posting_side(p) for p in paths if p)
        them_path = any(exists(p) for p in posting) or any(exists(p) and _posting_side(p) for p in paths if p)
        about_user = bool(set(ids) & known) or any(i in k18 for i in k18_cited) or user_path
        if bad:
            findings.append(Finding(
                "R16", where,
                f"cites source(s) that do not resolve: {', '.join(bad)}. Use only recorded IDs and existing paths.",
                ev[:160],
            ))
        if typ == "posting":
            if not them_path:
                findings.append(Finding(
                    "R16", where,
                    "a posting row cites no stored posting (`posting: sources/<file>` that exists).",
                    ev[:160],
                ))
        elif typ == "hard-gate":
            if not (about_user or them_path or any(i.lower() in k12 for i in k12_cited)):
                findings.append(Finding(
                    "R16", where,
                    "a hard-gate row names no real source: an F- ID, `KB-12 §N` or `posting: sources/<file>`.",
                    ev[:160],
                ))
        elif not about_user:
            kind = (" It cites only the posting or a form answer, which is about them or the form, not your work."
                    if (them_path or k12_cited) else "")
            findings.append(Finding(
                "R16", where,
                f"Fit {fit} but the Evidence cell names no real source about your work (an F- ID in 00-facts.md, "
                f"a KB18- item, or a repo path that exists). With none it is a GAP.{kind}",
                ev[:160],
            ))
    if not rows:
        findings.append(Finding("R16", "jd-map.md", "the requirements table has no rows."))
    if gaps:
        txt = "\n".join(lines)
        m = re.search(r"^##\s+Gap closers\b.*$", txt, re.M | re.I)
        closer_rows = []
        if m:
            sec = txt[m.end():]
            nxt = re.search(r"^##\s", sec, re.M)
            closer_rows = [_cells(l) for l in sec[: nxt.start() if nxt else len(sec)].split("\n")
                           if l.lstrip().startswith("|") and not re.match(r"^\|[\s:|-]+\|?$", l.strip())]
        for rid, req in gaps:
            if not m:
                findings.append(Finding(
                    "R16", f"jd-map.md · {rid}",
                    "GAP row with no `## Gap closers` section. You decide how a gap closes; it never becomes a claim.",
                ))
            elif not any(r and (r[0].strip("* ") == rid or (req and req.strip('"“” ')[:30] in r[0])) for r in closer_rows):
                findings.append(Finding(
                    "R16", f"jd-map.md · {rid}",
                    "GAP row with no row of its own under `## Gap closers`.",
                ))
            elif all(not any(c.strip() for c in r[1:]) for r in closer_rows if r and r[0].strip("* ") == rid):
                findings.append(Finding(
                    "R16", f"jd-map.md · {rid}",
                    "its row under `## Gap closers` is still empty. Say what is missing and the smallest real work that closes it.",
                ))


# Deck mode (R13-R15)
DECK_ROUND_CAPS = {"first-call": 4}
_ROUND_ALIASES = {"intro": "first-call", "intro-call": "first-call", "first-meeting": "first-call",
                  "first-round": "first-call", "screen": "first-call", "first call": "first-call"}
_RASTER = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif")
_SLIDE_RE = re.compile(r"<section\b([^>]*\bclass\s*=\s*[\"'][^\"']*\bslide\b[^\"']*[\"'][^>]*)>(.*?)</section>",
                       re.I | re.S)
_DATE_RE = re.compile(r"\b(?:19|20)\d\d(?:-\d\d(?:-\d\d)?)?\b|\b\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|"
                      r"Oct|Nov|Dec)[a-z]*\b|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2}\b",
                      re.I)
_GENERAL_RE = re.compile(r"\b(?:most|majority|nobody|no one|everyone|everybody|always|percent|half of|"
                         r"all of (?:them|our|the)|every (?:operator|customer|user|team|company|patient|student|shift))\b", re.I)


def _attr(attrs: str, name: str) -> str | None:
    m = re.search(rf"\b{name}\s*=\s*[\"']([^\"']*)[\"']", attrs, re.I)
    return m.group(1).strip() if m else None


def _visible(html_frag: str) -> str:
    t = re.sub(r"<(script|style)\b.*?</\1>", " ", html_frag, flags=re.I | re.S)
    t = re.sub(r"<[^>]+>", " ", t)
    import html as _h
    return re.sub(r"\s+", " ", _h.unescape(t)).strip()


def deck_declared(deck: Path, html: str, key: str) -> str | None:
    """`deck-round` / `deck-minutes`: the HTML meta or data attribute, else the deck notes."""
    v = (re.search(rf"<meta\s+name\s*=\s*[\"']{key}[\"']\s+content\s*=\s*[\"']([^\"']+)", html, re.I)
         or re.search(rf"\bdata-{key.split('-', 1)[1]}\s*=\s*[\"']([^\"']+)", html, re.I))
    if v:
        return v.group(1).strip().lower()
    for f in deck_text_files(deck):
        if f.suffix.lower() == ".md":
            m = re.search(rf"^\W{{0,4}}{key}\W{{0,4}}:\W{{0,2}}\s*([^\n*]+)",
                          f.read_text(encoding="utf-8", errors="replace"), re.I | re.M)
            if m:
                return m.group(1).strip().lower()
    return None


def asset_registry(root: Path) -> tuple[set[Path], dict[str, Path]]:
    """Registered real-screen assets: images under projects/*/assets/ named in a SOURCES.md beside them."""
    import hashlib
    paths: set[Path] = set()
    hashes: dict[str, Path] = {}
    for src in root.glob("projects/*/assets/**/SOURCES.md"):
        listed = src.read_text(encoding="utf-8", errors="replace")
        for img in src.parent.iterdir():
            if img.suffix.lower() in _RASTER and img.name in listed:
                paths.add(img.resolve())
                hashes[hashlib.sha256(img.read_bytes()).hexdigest()] = img
    return paths, hashes


def _image_refs(text: str) -> list[str]:
    text = re.sub(r"""<link\b[^>]*\brel\s*=\s*["'][^"']*icon[^"']*["'][^>]*>""", "", text, flags=re.I)
    refs = re.findall(r"""\b(?:src|poster|href)\s*=\s*["']([^"']+)["']""", text, re.I)
    for ss in re.findall(r"""\bsrcset\s*=\s*["']([^"']+)["']""", text, re.I):
        refs += [p.strip().split()[0] for p in ss.split(",") if p.strip()]
    refs += re.findall(r"""url\(\s*["']?([^"')]+)["']?\s*\)""", text, re.I)
    refs += re.findall(r"!\[[^\]]*\]\(\s*<?([^)\s>]+)", text)
    out = []
    for r in refs:
        r = r.split("?")[0].split("#")[0]
        if r.lower().endswith(_RASTER) and not r.startswith("data:"):
            out.append(r)
    return out


def check_deck(deck: Path, root: Path | None = None) -> list[Finding]:
    """R13 source slot, R14 slide cap and time box, R15 real screens, R9 retired claims."""
    import hashlib
    root = root or Path(__file__).resolve().parents[1]
    findings: list[Finding] = []
    files = deck_text_files(deck)
    htmls = [f for f in files if f.suffix.lower() == ".html"]
    notes = "\n".join(f.read_text(encoding="utf-8", errors="replace") for f in files if f.suffix.lower() == ".md")
    blocks = re.split(r"^(#{1,6}\s.*)$", notes, flags=re.M)
    note_src = [(blocks[i].lower(), blocks[i + 1]) for i in range(1, len(blocks) - 1, 2)]

    def notes_source(keys: list[str]) -> bool:
        for head, body in note_src:
            if any(k and re.search(rf"(?<![\w-]){re.escape(k.lower())}(?![\w-])", head) for k in keys):
                if re.search(r"^\W{0,4}sources?\W{0,4}:\s*\S", body, re.I | re.M):
                    return True
        return False

    slide_files = []
    for f in htmls:
        html = f.read_text(encoding="utf-8", errors="replace")
        slides = _SLIDE_RE.findall(html)
        if not slides:
            continue
        slide_files.append(f)
        rel = f.relative_to(deck).as_posix()
        rnd = deck_declared(deck, html, "deck-round")
        rnd = _ROUND_ALIASES.get(rnd, rnd) if rnd else None
        if not rnd:
            findings.append(Finding(
                "R14", rel, f"{len(slides)} slides and no round declared, so nothing can say whether it fits. "
                'Add <meta name="deck-round" content="first-call|panel|work-review|...">.',
            ))
        elif rnd in DECK_ROUND_CAPS and len(slides) > DECK_ROUND_CAPS[rnd]:
            findings.append(Finding(
                "R14", rel, f"{len(slides)} slides for a '{rnd}' round; cap is {DECK_ROUND_CAPS[rnd]}.",
            ))
        mins = deck_declared(deck, html, "deck-minutes")
        budgets = [int(b) for b in re.findall(r"\bdata-budget-sec\s*=\s*[\"'](\d+)", html)]
        if mins and budgets and re.match(r"\d+", mins):
            limit = int(re.match(r"\d+", mins).group()) * 60
            if sum(budgets) > limit:
                findings.append(Finding(
                    "R14", rel, f"the slides' data-budget-sec add up to {sum(budgets)} s, over the declared "
                    f"{mins} minutes ({limit} s).",
                ))
        for n, (attrs, body) in enumerate(slides, 1):
            sid = _attr(attrs, "id") or ""
            label = _attr(attrs, "aria-label") or ""
            cls = _attr(attrs, "class") or ""
            if (_attr(attrs, "data-claims") or "").lower() == "none" or re.search(r"\b(?:cover|title)\b", cls):
                continue
            text = _visible(body)
            claim = bool(_GENERAL_RE.search(text)) or bool(re.search(r"\d", _DATE_RE.sub(" ", text)))
            if not claim:
                continue
            slot = (_attr(attrs, "data-source") or re.search(r"\bdata-source\s*=\s*[\"']\s*[^\"'\s]", body)
                    or re.search(r"\bclass\s*=\s*[\"'][^\"']*\b(?:slide-)?source\b", body, re.I)
                    or notes_source([sid, label]))
            if not slot:
                findings.append(Finding(
                    "R13", f"{rel} · slide {n}{' #' + sid if sid else ''}",
                    "states a figure or a generalization with no source slot. Add "
                    'data-source="<fact id or stored source>" or a `source:` line under this slide in the notes.',
                    text[:160],
                ))
    if not slide_files:
        findings.append(Finding(
            "R14", deck.as_posix(),
            'no slide HTML found (no <section class="slide">), so R13 and R14 read nothing.',
        ))
    reg_paths, reg_hashes = asset_registry(root)
    seen: set[Path] = set()
    for f in files + [c for c in sorted(deck.rglob("*.css"))
                      if not (set(c.relative_to(deck).parts[:-1]) & {"engine", "node_modules"})]:
        for ref in _image_refs(f.read_text(encoding="utf-8", errors="replace")):
            rel = f.relative_to(deck).as_posix()
            if re.match(r"^[a-z]+://", ref, re.I):
                findings.append(Finding("R15", rel, "a remote image is not a registered real-screen asset.", ref))
                continue
            img = (f.parent / ref).resolve()
            if img in seen:
                continue
            seen.add(img)
            if not img.is_file():
                findings.append(Finding("R15", rel, "the image this deck shows is not on disk.", ref))
            elif img not in reg_paths and hashlib.sha256(img.read_bytes()).hexdigest() not in reg_hashes:
                findings.append(Finding(
                    "R15", rel,
                    "not a registered real-screen asset: no image under projects/*/assets/ listed in a "
                    "SOURCES.md has these bytes. Register it with its source first.",
                    ref,
                ))
    try:
        import canon as _canon
        for f in files:
            body = re.sub(r"<!--\s*canon:allow\b.*?-->", " ",
                          f.read_text(encoding="utf-8", errors="replace"), flags=re.I | re.S)
            for cf in _canon.scan_text(f"{deck.name}/{f.relative_to(deck).as_posix()}", body):
                findings.append(Finding(
                    "R9", f.relative_to(deck).as_posix(),
                    f"Retired claim [{cf.rule_id}]. {cf.why} Instead: {cf.instead}",
                    cf.text.strip()[:180],
                ))
    except Exception as e:
        findings.append(Finding(
            "R9", deck.as_posix(),
            f"could not load canon.py's registry ({e}); the deck was NOT checked for retired claims.",
        ))
    return findings


def check_dossier(folder: Path) -> list[Finding]:
    global _RULES_SKIPPED, _RULES_NA
    _RULES_SKIPPED = []
    _RULES_NA = []
    _SUPPRESSED.clear()
    _HISTORY_SKIPPED.clear()
    findings: list[Finding] = []
    sources = load_sources(folder)

    # R10 precondition: the manifest must exist. A missing manifest is a LOUD failure
    # on every dossier, never a silent skip: a gate that silently stops reading its
    # data file is how "logged-but-unexecuted" happens.
    if load_manifest() is None:
        findings.append(Finding(
            "R10", "projects/CLAIMS-MANIFEST.md",
            "The claims manifest is MISSING or empty, so the link-claim gate cannot run. "
            "Nothing ships until it is restored. It maps each published portfolio route "
            "to what the artifact actually shows."))

    if not sources:
        findings.append(Finding("R0", "sources/", "No stored sources. Any quotation in a message is unverifiable by construction."))

    # Outreach is built on demand by /outreach, so a dossier with no referrals.md is normal.
    # The message-only rules (R1, R2, R4, R7) are recorded as not applicable; every other rule
    # (R3/R5/R6/R8/R9/R10/R11/R12/R16) still runs on the cover, answers and resume.
    ref = folder / "referrals.md"
    sections = []
    if not ref.exists():
        globals()["_RULES_NA"] = ["R1", "R2", "R4", "R7"]
    else:
        text = ref.read_text(encoding="utf-8")
        sections = extract_referral_sections(text)
        if not sections:
            findings.append(Finding("R0", "referrals.md", "Could not locate the '## The messages' section."))

    for person, section in sections:
        has_operator_mark = OPERATOR_MARK in section
        # None = the heading is not confidently a person (a pointer, a nickname, a
        # "Ruled out" bucket). Ownership then FAILS OPEN: the flat-haystack answer is
        # the only one asked.
        ptokens = person_name_tokens(person)
        blocks = message_blocks(section)

        # FAIL CLOSED. A section carrying a bold message label
        # (**Note**/**DM**/**Connection note**/**First DM**/**Direct message**) from
        # which NO body parsed means real outreach copy exists that every rule below
        # just skipped. That is worse than no gate at all: it passes SILENTLY, UNLESS
        # the section explicitly says nothing is drafted yet (a research-stage roster
        # is legitimately empty, not a parse failure).
        if not blocks and has_message_label(section) and not _NOT_SENDABLE.search(section):
            findings.append(Finding(
                "R0", f"referrals.md · {person}",
                "A message label (Note / DM / connection note) is present, but no sendable "
                "body could be parsed under it, so R1-R7 and R12 ran on NOTHING for this "
                "person. Write the body as an indented block under the label, a > "
                "blockquote, or a ``` fence."))

        for kind, msg, exempt in blocks:
            where = f"referrals.md · {person} · {kind}"
            _record_suppression(where, annotation_exemption(msg)[0], exempt)
            nmsg = norm(msg)

            # R1: every quotation must exist in a stored source, and must belong to
            # whoever the copy says said it.
            if "R1" not in exempt:
                for q in quoted_strings(msg):
                    owners = sources.owners(q)
                    if not owners:
                        findings.append(Finding(
                            "R1", where,
                            "Quoted string is not present in any file under sources/. "
                            "Either it was invented, or the source was never stored.",
                            f'"{q}"'))
                        continue
                    # Sourced somewhere. Now: sourced to WHOM? Only asked when the copy
                    # itself claims a PERSON said it; a quotation attributed to the
                    # posting ("the JD asks for ...") or to nobody keeps the original
                    # flat-haystack verdict.
                    if quote_attribution(msg, q) != "person" or ptokens is None:
                        continue
                    owner_names = ", ".join(o.name for o in owners)
                    if all(o.is_jd for o in owners):
                        findings.append(Finding(
                            "R1", where,
                            f"RED: this quotation is attributed to {person.split(_EM_DASH)[0].strip()} "
                            f"by the copy itself, but the ONLY file carrying it is a JOB "
                            f"POSTING ({owner_names}). A posting is the COMPANY's words, never a "
                            f"person's: this is exactly how a fabricated quote gets built out of "
                            f"real, verbatim material (see THE OWNERLESS HAYSTACK in the module "
                            f"docstring). Fix by fetching and storing THEIR source, or, if you "
                            f"mean the posting, say so in the copy (\"the posting asks for ...\"), "
                            f"which this gate accepts.",
                            f'"{q}"'))
                        continue
                    if not any(source_belongs_to(o, ptokens, q) for o in owners):
                        findings.append(Finding(
                            "R1", where,
                            f"Sourced, but to a DIFFERENT file than this person's: the words are "
                            f"stored in {owner_names}, and nothing ties that file to "
                            f"{person.split(_EM_DASH)[0].strip()} (their name is not in its filename, "
                            f"not in its header, and not near the quotation inside it). The copy "
                            f"says THEY said it. Confirm the words are theirs and store the source "
                            f"under a name that says whose it is (sources/person-<name>-<what>.md), "
                            f"or cut the attribution. Sourced-somewhere is not sourced-to-them.",
                            f'"{q}"'))

            # R2: attribution to the recipient needs a sourced quote, or an operator flag.
            # A posting-only quotation is not accepted as that evidence: the company's
            # posting says nothing about what this person said or believes.
            if "R2" not in exempt:
                hit = next((t for t in ATTRIBUTION_TRIGGERS if t in nmsg), None)
                if hit:
                    sourced_quote = any(
                        (own := sources.owners(q)) and not all(o.is_jd for o in own)
                        for q in quoted_strings(msg))
                    if not sourced_quote and not has_operator_mark:
                        findings.append(Finding(
                            "R2", where,
                            f'Attributes something to the recipient ("{hit}") with no sourced quotation '
                            f"and no {OPERATOR_MARK} line in the section. "
                            "Quote them verbatim from sources/, or mark what you must confirm by hand.",
                            msg[:110] + ("…" if len(msg) > 110 else "")))

            # R4: LinkedIn's cap.
            if "R4" not in exempt and kind == "connection note" and len(msg) > 300:
                findings.append(Finding("R4", where, f"Connection note is {len(msg)} chars; LinkedIn caps at 300."))

        # R7: DEFAULT DENY, per person.
        #
        # R2's trigger list is a blocklist, and a blocklist always has a hole: a note
        # can assert unverifiable biography about the recipient with no trigger phrase
        # at all. You only cold-message someone because you know something about them.
        # So invert it: every person's section must carry EITHER a quotation traceable
        # to sources/, OR an explicit OPERATOR-VERIFY line naming what you must confirm
        # with your own eyes.
        #
        # R7 DELIBERATELY KEEPS THE FLAT-HAYSTACK EVIDENCE TEST. Tightening it the way
        # R2 is tightened ("a posting-only quotation is not evidence about a person")
        # would put an honest dossier red on a message that says only "the job
        # description can say '...' and mean it", which asserts nothing about the
        # recipient at all, so R7's premise never fires. R7 is an UNTRIGGERED
        # default-deny backstop; the ownership question belongs to R1 and R2, which are
        # trigger-gated and ask it properly. Widening a backstop until it fires on
        # honest copy is how a gate gets switched off.
        section_quotes = [q for _, m, ex in blocks if "R7" not in ex for q in quoted_strings(m)]
        has_sourced_quote = any(norm(q) in sources.haystack for q in section_quotes)
        unexempt_blocks = [b for b in blocks if "R7" not in b[2]]
        if unexempt_blocks and not has_sourced_quote and not has_operator_mark:
            findings.append(Finding(
                "R7", f"referrals.md · {person}",
                "No sourced quotation and no OPERATOR-VERIFY line. Every message to a real "
                "person asserts something about them. Prove it from sources/, or name what "
                "you must check yourself. Silence is not evidence."))

    # R8: the pre-send research gate. Fires only when the dossier actually carries
    # sendable copy: a dossier with nothing to send has nothing to research-gate.
    if sendable_blocks(folder):
        psc = folder / "pre-send-check.md"
        if not psc.exists():
            findings.append(Finding(
                "R8", str(folder),
                "pre-send-check.md is missing. Outbound copy exists, so the pre-send research "
                "audit must be completed and recorded before anything ships: "
                + ", ".join(k for k, _ in PRESEND_ITEMS) + "."))
        else:
            pt = psc.read_text(encoding="utf-8")
            if GRANDFATHER_MARK not in pt:
                for key, meaning in PRESEND_ITEMS:
                    if not re.search(r"\[x\]\s*(?:\*\*)?" + key, pt, re.I):
                        findings.append(Finding(
                            "R8", "pre-send-check.md",
                            f"Mandatory item '{key}' is not checked [x]. It means: {meaning}. "
                            "Do the check for real, then mark it. Never mark without doing."))
                if re.search(r"\[x\]\s*(?:\*\*)?FULL-TEXT", pt, re.I) and not stored_posting(folder):
                    findings.append(Finding(
                        "R8", "pre-send-check.md",
                        "FULL-TEXT is marked [x] but no stored posting was found: no jd-*.md in the "
                        "dossier and no jd/posting-named file under sources/. Store the posting's "
                        "full text as jd-<slug>.md, then mark it."))

    # The voice REGISTER does not grade a DEAD dossier's copy. Its messages are a read-only record
    # of what was sent, exactly as R9 treats a dead dossier's résumé below. The exemption reads
    # pipeline/tracker.html, which only your real outcomes update, and it is NAMED in the
    # NOT-checked line, never silent. A live dossier never reaches it.
    _dead_voice = _dossier_status_if_dead(folder)
    if _dead_voice and ref.exists():
        _HISTORY_SKIPPED.append(
            f"the voice register (R5) on {folder.name}/referrals.md: that dossier is "
            f"'{_dead_voice}' per pipeline/tracker.html, so its messages are a read-only record of "
            f"what was sent, not copy to grade")

    # R3/R5/R6/R10/R12: sweep ONLY what a real human will read. Documentation about a
    # correction is how the repo remembers; it must not trip the gate that prevents it.
    for where, block, exempt in sendable_blocks(folder):
        if "R10" not in exempt:
            check_link_claims(where, block, findings)
        nb = norm(block)
        if "R3" not in exempt:
            for entry in RETRACTED:
                if re.search(entry["pattern"], nb, re.I):
                    # A retracted claim inside a SENT LOG is the single most important
                    # thing this gate can find: it means it REACHED A REAL PERSON. Which
                    # is why SENT LOG cannot silence R3.
                    findings.append(Finding(
                        "R3", where,
                        f"Retracted claim reappeared. {entry['why']} Instead: {entry['instead']}",
                        block[:120]))
        if "R6" not in exempt:
            for n in RETRACTED_NUMBERS:
                if n.lower() in block.lower():
                    findings.append(Finding("R6", where, f"Retracted metric '{n}' is in copy a human will read."))
        if "R12" not in exempt:
            for fact in CORE_FACTS:
                for rx, label in fact["banned"]:
                    m = rx.search(block)
                    if m:
                        findings.append(Finding(
                            "R12", where,
                            f"Fabricated framing of a core fact ({label}). {fact['truth']}",
                            m.group(0)))
                        break  # one hit per fact is enough; don't stack near-duplicates
        if "R5" not in exempt:
            if "\u2014" in block:
                findings.append(Finding("R5", where, "Em-dash in sendable copy."))
            for w in BANNED_WORDS:
                if w in nb:
                    findings.append(Finding("R5", where, f"Banned phrase '{w}'."))
            # voice_check's register on every sendable block: over-confidence, an unasked
            # work-authorization mention, your never-say list. voice_check.py is the OWNER; this
            # is a call, never a copy. Dashes are checked above, so that category is skipped here.
            # Fails CLOSED: a gate that cannot run must not pass silently. Skipped, visibly, on a
            # dead dossier (its messages are a read-only record of what was sent).
            if not _dead_voice:
                try:
                    import voice_check as _vc
                    for cat, frag, _why in _vc.check(block):
                        if cat == getattr(_vc, "DASH_CAT", "em-dash"):
                            continue
                        findings.append(Finding("R5", where, f"[{cat}] '{frag[:70]}': fix the fact "
                                                             f"or cut the line (17-writing.md)."))
                except Exception as e:  # noqa: BLE001
                    findings.append(Finding("R5", where, f"voice_check register could not run ({e!r}); "
                                                         f"a gate that cannot run must not pass."))

    # R9: THE RÉSUMÉ ENTERS THE GATE.
    #
    # The résumé is the primary artifact an employer receives. A decision you locked
    # about it (drop a former employer, correct a title) that sits recorded only in a
    # knowledge base and never touches the actual résumé file is not a decision that
    # shipped. So: a small, exact blocklist of strings you have retired FROM THE
    # RÉSUMÉ. This reads resume.html (the PDF is built from it), not just the copy the
    # other rules sweep. Add a string here the moment you retire one.
    rhtml = folder / "resume" / "resume.html"

    # A MISSING SOURCE IS A FINDING, NOT SILENCE. Every résumé rule below used to hang
    # off `if rhtml.exists()`. Rename or delete that one file and R9, R9b, R10-on-the-
    # résumé and the cover-letter scan all disappear with no notice, while the report
    # still prints "checked: ... R9 resume retired". A gate that can be switched off by
    # a filename must at least say it was switched off.
    if not rhtml.exists():
        rdir = folder / "resume"
        if rdir.is_dir() and any(rdir.glob("*.pdf")):
            findings.append(Finding(
                "R9", "resume/",
                "this dossier holds a résumé PDF but has NO resume.html source, so the retired-claim "
                "and link-claim rules could not read it. Add the source (copy resume/resume.html and "
                "apply the changed lines recorded in resume/tailoring.md): a résumé nothing can read is a "
                "résumé nothing is guarding."))

    if rhtml.exists():
        rt = rhtml.read_text(encoding="utf-8")
        for bad, why in RESUME_RETIRED.items():
            if bad.lower() in rt.lower():
                findings.append(Finding(
                    "R9", "resume/resume.html",
                    f"Retired-from-resume string present. {why} "
                    "This is the resume's background-check surface; the decision to remove it is "
                    "locked, so its presence is a defect, not a choice."))

        # R9b: THE FULL RETIRED REGISTRY, applied to the DOSSIER's résumé.
        #
        # RESUME_RETIRED above is a small, hand-maintained list. `canon.py` owns the
        # fuller retired-claims registry and the assertion-vs-prohibition logic, but a
        # knowledge-base-wide scan by design excludes the applications/ folder, so
        # nothing else reads a dossier's own résumé for a claim retired there. Between
        # them: canon has the knowledge and does not look at applications/; R9 looks and
        # does not have the knowledge. This closes that gap by importing canon's
        # registry and pointing it at the one surface it does not scan on its own.
        #
        # canon.py stays the single owner of the registry; this does not restate it,
        # it imports it.
        #
        # DEAD DOSSIERS ARE EXEMPT, VISIBLY. A rejected/passed/withdrawn dossier is
        # never sent to anyone again, and it stays read-only forever as a preserved
        # record of what WAS actually sent, often built before a claim was retired.
        # Rewriting it would destroy the record; leaving it permanently red would train
        # the next agent to scroll past this gate, which is the "warning nobody reads"
        # failure this whole gate exists to avoid.
        #
        # The exemption is narrow and cannot be self-granted: it reads
        # pipeline/tracker.html, which only your real outcomes update. A live dossier
        # can never reach this branch.
        #
        # R10 on the résumé, through the same surface R9 reads. The unit is one <li>
        # (a selected-projects entry or an experience bullet): its visible text plus
        # its href URLs, tags stripped. This is exactly the surface where a career-true
        # claim next to the wrong link is most likely to ship, because a résumé bullet
        # is dense and rarely re-read line by line once it is set.
        lre = get_link_re()
        _r10_dead = _dossier_status_if_dead(folder)
        if _r10_dead:
            if lre and any(lre.search(norm(li)) for li in
                           re.findall(r"<li\b[^>]*>(.*?)</li>", rt, flags=re.S | re.I)):
                _HISTORY_SKIPPED.append(
                    f"R10 link-claims on {folder.name}/resume/resume.html: that dossier is "
                    f"'{_r10_dead}' per pipeline/tracker.html, so its résumé is a read-only record")
        for li in ([] if _r10_dead else
                   re.findall(r"<li\b[^>]*>(.*?)</li>", rt, flags=re.S | re.I)):
            entry = re.sub(r"<[^>]+>", " ", li) + " " + " ".join(re.findall(r'href="([^"]+)"', li))
            if lre and lre.search(norm(entry)):
                check_link_claims("resume/resume.html · a linked entry", entry,
                                  findings, entry_scope=True)

    dead = _dossier_status_if_dead(folder)
    if dead:
        _HISTORY_SKIPPED.append(
            f"the retired-claim registry on {folder.name}/resume/resume.html: that dossier is "
            f"'{dead}' per pipeline/tracker.html, so its résumé is a read-only record of what was "
            f"sent, not a sendable artifact")
    else:
        # The résumé AND the cover letter. Both are artifacts an employer receives, and
        # the same hole covers both; scanning only the résumé would leave exactly half
        # the outbound surface unguarded.
        targets = ([("resume/resume.html", rt)] if rhtml.exists() else [])
        for cl in sorted((folder / "cover-letter").glob("*")):
            if cl.suffix.lower() in (".md", ".html"):
                try:
                    targets.append((f"cover-letter/{cl.name}", cl.read_text(encoding="utf-8")))
                except OSError:
                    pass
        # application.md records the exact answer to every form question: the free-text
        # a recruiter reads AND the values typed into the employer's form, so a retired
        # claim here reaches a human exactly like the résumé does. correspondence/*.md
        # are drafted recruiter emails: also outbound copy. The rendered PDFs are
        # scanned below; these two are text-only.
        app_md = folder / "application.md"
        if app_md.is_file():
            try:
                targets.append(("application.md", app_md.read_text(encoding="utf-8")))
            except OSError:
                pass
        targets.extend(prep_surfaces(folder))
        # referrals.md's SENDABLE MESSAGE BLOCKS: the connection notes and DMs a real
        # person actually receives. R3 already catches a LITERAL retired string here;
        # canon adds the whole SEMANTIC family a reworded phrase can slip past R3's
        # blocklist with. Only the sendable blocks, NEVER the whole file: the why-them
        # analysis and the card IN/OUT declarations are internal planning, and a line
        # like "OUT: the old console framing" asserts nothing, and whole-file scanning
        # would false-fire on exactly that kind of note. sendable_blocks() is the
        # tested outbound-message extractor, so this scans exactly what is sent.
        for where, body, _exempt in sendable_blocks(folder):
            if where.startswith("referrals.md"):
                targets.append((where, body))
        # AND THE RENDERED PDFs: the files an employer actually receives. Scanning
        # only the HTML source assumes the PDF was rebuilt from it, which is exactly
        # the assumption that leaves a stale, already-corrected PDF unguarded.
        for sub in ("resume", "cover-letter"):
            for doc in sorted((folder / sub).glob("*.pdf")):
                try:
                    import fitz as _fitz
                    _txt = "\n".join(pg.get_text() for pg in _fitz.open(doc))
                    if len(_txt.strip()) < 40:
                        # A PDF that OPENS but yields almost no text (image-only, or a
                        # broken text layer) is UNSCANNED, not clean. A real résumé or
                        # cover letter always has hundreds of characters, so this fails
                        # loud like a read error rather than reporting a false PASS.
                        findings.append(Finding(
                            "R9", f"{sub}/{doc.name}",
                            f"the rendered PDF extracted only {len(_txt.strip())} chars: it is "
                            f"image-only or has a broken text layer, so it was NOT checked against "
                            f"the retired-claim registry. Re-render it as real text; do not trust "
                            f"this PASS."))
                    else:
                        targets.append((f"{sub}/{doc.name}", _txt))
                except Exception as _pe:
                    # NEVER silently skip a PDF that EXISTS: it is the exact file a real
                    # person would receive. A silent skip here lets a clean HTML source
                    # sit beside a stale, still-fabricated PDF while the gate reports
                    # CLEAN. Fail LOUD instead, exactly like the canon-import guard below.
                    findings.append(Finding(
                        "R9", f"{sub}/{doc.name}",
                        f"the rendered PDF a real person would RECEIVE could not be read "
                        f"({type(_pe).__name__}: {_pe}), so it was NOT checked against the "
                        f"retired-claim registry. Install PyMuPDF (fitz) or re-render the PDF "
                        f"from its clean HTML; do not trust this PASS. A stale PDF is exactly "
                        f"how a corrected claim keeps shipping."))
        try:
            import canon as _canon
            for where, body in targets:
                # An outbound artifact must not be able to silence its OWN gate.
                # canon:allow is an escape for DOCUMENTATION surfaces; a résumé, cover
                # letter, or outreach note a real person receives has no legitimate
                # reason to carry one, and honoring it here would let a dossier embed
                # `<!-- canon:allow some-rule-id -->` beside the fabrication to bypass
                # this check entirely. Strip every canon:allow before scanning.
                clean_body = re.sub(r"<!--\s*canon:allow\b.*?-->", " ", body, flags=re.I | re.S)
                for cf in _canon.scan_text(f"{folder.name}/{where}", clean_body):
                    findings.append(Finding(
                        "R9", where,
                        f"Retired claim [{cf.rule_id}] asserted on this dossier's outbound copy. "
                        f"{cf.why} Instead: {cf.instead}",
                        cf.text.strip()[:180]))
        except Exception as e:
            # A broken import must never silently soften the gate; say so loudly instead.
            findings.append(Finding(
                "R9", "resume/resume.html",
                f"could not load canon.py's retired-claim registry ({e}), so this résumé and "
                f"cover letter were NOT checked against it. Fix the import before trusting "
                f"this PASS."))


    # R11: the card rule, reconciled against the artifacts rather than trusted as prose.
    check_card_rule(folder, findings)

    # R16: the JD map shape and cited-source resolution.
    check_jd_map(folder, findings)

    return findings


# THE SELF-TEST.
#
# A test that only proves the happy path proves nothing. Each case below asserts a rule
# CATCHES the exact shape of mistake it exists to catch, using synthetic, fully
# fictional content (see applications/EXAMPLE-fixture-selftest/) so this runs clean on a
# fresh clone with no real user data.
#
# THE REGISTRIES ABOVE SHIP EMPTY (RETRACTED, CORE_FACTS, RETRACTED_NUMBERS,
# RESUME_RETIRED, CARD_SIGNATURES): that is the correct state for a fresh clone with no
# real corrections recorded yet. But an empty registry has nothing for R3/R6/R9/R11/R12
# to catch, so the selftest SEEDS them with a few invented, clearly-fictional entries
# before running its cases (see _seed_fixture_registries() below), proving the
# MECHANISM works without needing real content. This mutation is process-local and
# `selftest()` is terminal, and nothing else runs in this process afterward, so it never
# leaks into a real dossier check.

SELFTEST_CASES = [
    ("R3", "a corrected claim reappearing, verbatim",
     '> Hi Jordan, your talk stuck with me, especially since you solved onboarding overnight for that client.'),
    ("R1", "an invented quotation with no stored source",
     '> Alex, when you wrote "a clean handoff beats a heroic shift" the whole night crew noticed.'),
    ("R2", "attribution with no quote and no operator flag",
     '> Sam, you head procurement for all three plants, which is why this note is going to you.'),
    ("R5", "over-confidence (voice_check's register, called from R5)",
     '> Sam, you chart at the bedside and not at the station. Bedside charting is exactly how I ran my last unit.'),
    # Guards the hole the internal-record exemption could open: a SENT LOG in the same
    # section must NOT make the real outbound copy invisible.
    ("R1", "poison hiding BEHIND a SENT LOG block in the same section",
     '> **SENT LOG (2024-01-02):** Emailed the depot manager; their bio reads "dispatcher turned trainer".\n'
     '\n'
     '> Alex, when you wrote "a clean handoff beats a heroic shift" the whole night crew noticed.'),
    # R4 fires only on the exact label `**Connection note**` unless it is also taught
    # the alternate house format some drafts use; the poison below is 300+ chars in
    # that second format.
    ("R4", "an over-length note written in the `#N Connection note (N chars):` format",
     '**#1 Connection note (999 chars):**\n'
     '> Jordan, ' + ('our receiving dock swapped paper tallies for handheld counts last spring, and '
                     'I kept a plain list of what broke during the first month of that change. ') * 3 + 'Sam'),
    # Every claim below is worded to be individually plausible; the RED trigger is the
    # never-claim-here terms sitting in the SAME block as the link, exactly the kind of
    # proximity laundering that reads fine sentence-by-sentence.
    ("R10", "career-plausible claims on a link that carries never-claim-here terms",
     '> Closest thing I have is a stockroom recount where I was the sole owner and ran '
     'the whole warehouse alone, at example.com/example-case-study'),
    # A single work-claim noun near the link, absent from that slug's shows: list,
    # the AMBER path, distinct from the RED never-claim-here path above.
    ("R10", "a work-claim noun near the link that the manifest does not support",
     '> I have spent the last year on a staff schedule for the night crew; the case study '
     'is at example.com/example-case-study'),
    # A retired overclaim resurfacing in a different wording than the first R3 case,
    # guarding that the registry catches a phrase, not just one exact sentence.
    ("R3", "the same retired overclaim in a different wording",
     '> the count sheet is the real record, and a scanner that recounts the shelves every '
     'night so nobody has to count by hand.'),

    # ATTRIBUTION-OWNERSHIP CASES. Each one exited 0 before ownership was checked.
    #
    # HOLE 1. The quotation is real, stored, and verbatim: it is the JOB POSTING'S OWN
    # BOILERPLATE, put in the recipient's mouth in a note addressed to them. The old
    # flat haystack asked only "do these words exist somewhere in this dossier?", so it
    # said yes. A posting is the COMPANY's words, never a person's.
    ("R1", "a quote attributed to a PERSON that is really the job posting's boilerplate",
     '> Hi Jordan, you said "thinks like a builder, ships like an engineer, and treats '
     'feedback as fuel" when we spoke.'),
    # HOLE 2. The retracted claim, four characters away from invisible. Prefixing a
    # block `SENT LOG:` used to delete it from EVERY rule; now the label may excuse the
    # evidence rules and the copy rules, never the truth alarms, and a retracted claim
    # inside a SENT LOG is the worst news the gate can carry, because it means it
    # REACHED A REAL PERSON.
    ("R3", "a retracted claim hiding behind a `SENT LOG:` prefix (the block-wide kill switch, narrowed)",
     '> **SENT LOG (2024-01-02):** Hi Jordan, your talk stuck with me, especially since '
     'you solved onboarding overnight for that client.'),
    # HOLE 2, the other marker: an `OPERATOR-VERIFY:` line appended to real outbound
    # copy is an annotation about EVIDENCE. It never licensed a fabrication, and now it
    # cannot silence one.
    ("R3", "a retracted claim with an inline `OPERATOR-VERIFY:` appended",
     '> Hi Jordan, your talk stuck with me, especially since you solved onboarding '
     'overnight for that client. OPERATOR-VERIFY: check this.'),
    # HOLE 2, the metric alarm: a purged number behind the same prefix. R6 stays live
    # on a record for the same reason R3 does.
    ("R6", "a purged metric hiding behind a `SENT LOG:` prefix",
     '> **SENT LOG (2024-01-02):** Jordan, repeat orders at the corner shop climbed 300% '
     'after we reworked the delivery rota.'),
    # R6 in ordinary outbound copy.
    ("R6", "a retracted metric in an ordinary connection note",
     '> Jordan, returns at my Globex warehouse dropped by 450% once the dock schedule changed.'),
    # R12: a false framing of your OWN employer, anchored to it by name, mirroring the
    # exact shape a corrected framing takes: true individual words, false as a whole.
    ("R12", "your own past employer mischaracterized as a pet-insurance company",
     '> Globex was a pet-insurance shop when I ran its front office, so claims paperwork '
     'is familiar.'),
]


# THE HARNESS, AND WHY IT COUNTS RULES INSTEAD OF CASES.
#
# A green selftest that only counts `passed == total` proves nothing about coverage:
# neuter a rule, delete its case, and both sides of that equation shrink together. So
# the run derives its denominator from the cases it actually ran, holds a hard floor
# under that count so cases cannot be quietly deleted, and REFUSES to pass unless every
# rule id this module can emit was fired and asserted by at least one POSITIVE case.
# Negative cases prove a rule stays quiet; only a positive case proves it still has
# teeth, so only positives count toward coverage.

# Ratchet. Raise it when you add cases; never lower it to make a run pass: that is the
# denominator-shrinking this whole section exists to make impossible.
# Raised 33 -> 57: the six message-body shapes, the anti-false-label guard, the
# single-paragraph note rule, the not-sendable inline guard, DM-first, the dossier-level
# fail-closed R0 case, and the R9b hardening cases (unreadable PDF, an embedded
# canon:allow that cannot silence its own gate, application.md/correspondence/referrals.md
# entering the outbound scan, and the correction-banner negative that keeps it honest).
MIN_SELFTEST_CASES = 78


def implemented_rules() -> set[str]:
    """Every rule id this module can actually EMIT, read from the code, not a list.

    Union of (a) every `Finding("Rn", ...)` construction in this file and (b) the rule
    registry in the module docstring. Reading the source is what makes a NEW rule
    arrive already-uncovered and therefore already-failing, instead of arriving silent.
    """
    src = Path(__file__).read_text(encoding="utf-8")
    ids = set(re.findall(r'Finding\(\s*"(R\d+)"', src))
    ids |= set(re.findall(r"^\s{2}(R\d+)\s", __doc__ or "", re.M))
    return ids


class _Harness:
    """Collects every case result and the set of rules a POSITIVE case actually fired."""

    def __init__(self) -> None:
        self.rows: list[bool] = []
        self.covered: set[str] = set()

    def expect(self, rule: str, name: str, findings: list, note: str = "") -> bool:
        """POSITIVE: `rule` MUST fire. The only thing that counts toward coverage."""
        caught = any(f.rule == rule for f in findings)
        self.rows.append(caught)
        if caught:
            self.covered.add(rule)
        print(f"  {'PASS' if caught else 'FAIL'}  [{rule}] {name}")
        if not caught:
            print(f"        NOT CAUGHT. The gate is broken. {note}")
        return caught

    def refuse(self, rule: str, name: str, findings: list) -> bool:
        """NEGATIVE: `rule` must stay QUIET. A gate that cries wolf gets switched off."""
        hits = [f for f in findings if f.rule == rule]
        ok = not hits
        self.rows.append(ok)
        print(f"  {'PASS' if ok else 'FAIL'}  [{rule}-neg] {name}")
        if hits:
            print(f"        FALSE POSITIVE: {hits[0].detail[:110]}")
        return ok

    def assert_true(self, name: str, ok: bool, why: str = "") -> bool:
        self.rows.append(ok)
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        if not ok and why:
            print(f"        {why}")
        return ok

    @property
    def passed(self) -> int:
        return sum(self.rows)

    @property
    def total(self) -> int:
        return len(self.rows)


def _seed_fixture_registries() -> None:
    """Populate the empty-by-default registries with invented, clearly-fictional
    content, so the selftest can prove R3/R6/R9/R11/R12 catch what they exist to catch
    without needing any real user data. Every string here is fictional and matches
    nothing in applications/EXAMPLE-fixture-selftest/'s baseline content.
    """
    RETRACTED.extend([
        {"pattern": r"solved onboarding overnight",
         "why": "TEST FIXTURE: nobody said this; an earlier draft invented it as a compliment.",
         "instead": "Quote only what is verifiably sourced."},
        {"pattern": r"recounts the shelves every night",
         "why": "TEST FIXTURE: overclaims an automatic count that does not exist.",
         "instead": "Say the count runs when someone starts it, not that it runs by itself."},
    ])
    RETRACTED_NUMBERS.extend(["300%", "450%"])
    RESUME_RETIRED.update({
        "Ferrovia Labs": "TEST FIXTURE: never a real employer; retired from the résumé.",
        "Assistant Store Manager": "TEST FIXTURE: retired title; the real title was Store Manager.",
    })
    CORE_FACTS.extend([
        {
            "id": "example-employer-true-nature",
            "truth": "TEST FIXTURE: Globex sells veterinary scheduling software and has never "
                     "sold insurance. Mirrors the real registry's shape and anchoring "
                     "discipline; replace with your own facts once you have a framing worth "
                     "guarding.",
            "banned": [
                (re.compile(r"\bglobex\b[^.\n]{0,80}\bpet[- ]?insurance\b", re.I), "Globex called pet insurance"),
                (re.compile(r"\bglobex\b[^.\n]{0,80}\binsurer\b", re.I), "Globex called an insurer"),
            ],
        },
    ])
    CARD_SIGNATURES.update({
        "mentor-program": (r"mentored\s+\d+\s+junior\s+analysts", r"mentor"),
        "platform-migration": (r"migrated\s+the\s+platform\s+to\s+a\s+new\s+stack",
                               r"platform[-\s]migration|migrated the platform"),
    })
    import canon as _canon_seed
    _canon_seed.RETIRED.append({
        "id": "example-retired-claim",
        "pattern": r"balances the drawer by itself",
        "why": "TEST FIXTURE: overclaims a process with no human check; no tool in this "
               "fixture balances the drawer by itself.",
        "instead": "Say what actually still requires a human step.",
    })


def _poisoned(real: Path, tmp: Path, poison: str) -> Path:
    """Copy the fixture and inject `poison` as the first person's connection note."""
    import shutil
    shutil.copytree(real, tmp)
    ref = tmp / "referrals.md"
    t = ref.read_text(encoding="utf-8")
    t = t.replace("**Connection note**\n> Hi Jordan,",
                  f"**Connection note**\n{poison}\n\n**Connection note (real)**\n> Hi Jordan,", 1)
    ref.write_text(t, encoding="utf-8")
    return tmp


def _without_unread_pdfs(findings: list, have_fitz: bool) -> list:
    """Selftest only: with PyMuPDF missing, the fixture's own PDF can't be read, which says nothing
    about the gate. check_dossier itself still fails loud on any real dossier."""
    if have_fitz:
        return findings
    return [f for f in findings
            if not (f.rule == "R9" and f.where.endswith(".pdf") and "could not be read" in f.detail)]


def _rendered_pdf_case(h: _Harness, live: Path, fz, label: str = "") -> None:
    """Exactly one case either way. With PyMuPDF, a retired claim only in the PDF is caught. Without
    it the PDF cannot be read, and the gate must say so rather than pass it."""
    for p in (live / "resume").glob("*.pdf"):
        p.unlink()
    if fz is None:
        (live / "resume" / "only.pdf").write_bytes(b"%PDF-1.4 stands in for a PDF this machine cannot read")
        h.assert_true(label or "[R9b] with PyMuPDF missing, the rendered PDF is reported unread, never passed",
                      any(f.rule == "R9" and "could not be read" in f.detail for f in check_dossier(live)),
                      "The rendered PDF went unread and the gate said nothing about it.")
        return
    d = fz.open()
    pg = d.new_page(width=595, height=842)
    pg.insert_text((50, 80), "This tool balances the drawer by itself.", fontsize=10)
    d.save(str(live / "resume" / "only.pdf"))
    h.assert_true(label or "[R9b] a retired claim in the rendered PDF alone is CAUGHT",
                  any(f.rule == "R9" and "drawer by itself" in f.detail for f in check_dossier(live)),
                  "Only the HTML was read, not the rendered artifact the employer actually receives.")


def _selftest_r11(h: _Harness) -> None:
    """R11: the card-rule failure, both directions, as permanent cases."""
    import tempfile, shutil
    base = Path(__file__).resolve().parents[1] / "applications" / "EXAMPLE-fixture-selftest"
    if not base.exists():
        # No silent skip. The MIN_SELFTEST_CASES floor turns a vanished fixture into a
        # loud failure, exactly as a vanished referrals.md already is.
        print("  ⚠ R11 cases SKIPPED (fixture dossier absent): the case floor will fail this run")
        return
    cases = [
        ("a card declared OUT while the cover letter still carries it",
         "**Cards OUT:** the mentor-program card (no longer part of the pitch)\n\n",
         "mentor-program"),
        ("a card declared IN that appears in NO outbound artifact",
         None, "platform-migration"),
    ]
    for name, out_line, card in cases:
        with tempfile.TemporaryDirectory() as td:
            dst = Path(td) / "fixture"
            shutil.copytree(base, dst)
            tf = dst / "resume" / "tailoring.md"
            s = tf.read_text(encoding="utf-8")
            # Set BOTH segments, so each case tests exactly one direction unambiguously.
            if out_line is not None:
                s = re.sub(r"\*\*Cards IN:\*\*.*?(?=\n\*\*|\n## |\Z)",
                           "**Cards IN:** the internal-tooling card\n\n", s, flags=re.S)
                s = re.sub(r"\*\*Cards OUT:\*\*.*?(?=\n\*\*|\n## |\Z)", out_line, s, flags=re.S)
            else:
                s = re.sub(r"\*\*Cards IN:\*\*.*?(?=\n\*\*|\n## |\Z)",
                           "**Cards IN:** the platform-migration card\n\n", s, flags=re.S)
                s = re.sub(r"\*\*Cards OUT:\*\*.*?(?=\n\*\*|\n## |\Z)",
                           "**Cards OUT:** nothing declared out for this fixture\n\n", s, flags=re.S)
            tf.write_text(s, encoding="utf-8")
            hits = [f for f in check_dossier(dst) if f.rule == "R11" and card in f.detail]
            h.rows.append(bool(hits))
            if hits:
                h.covered.add("R11")
            print(f"  {'PASS' if hits else 'FAIL'}  [R11] {name}")


def _selftest_message_formats(h: _Harness) -> None:
    """message_blocks must read every house body shape, must fail closed on a
    labelled-but-unparseable section, and must NOT fire on bold PROSE that merely
    mentions the words. Unit-level, so it stays independent of any one dossier's
    corpus format."""
    mb = message_blocks

    # Shape 1: col-0 `>` blockquote (the original house style; must still work).
    b = mb("### P\n**Connection note**\n> Good morning, a left-edge quote sits here.\n")
    h.assert_true("[dead-dossier] a ghosted company's dossier is dead (a read-only record)", "ghosted" in _DEAD_STATUSES)
    h.assert_true("[message-formats] shape 1: col-0 blockquote body is parsed",
                  any("left-edge quote" in x[1] for x in b))

    # Shape 2: INDENTED `  > ` blockquote (a list-continuation quote; the old `^>`
    # catch-all missed it).
    b = mb("### P\n**Connection note (254 chars):**\n  > Good morning, this quote is pushed in two spaces.\n")
    h.assert_true("[message-formats] shape 2: indented (list-continuation) blockquote body is parsed",
                  any("pushed in two spaces" in x[1] for x in b))

    # Shape 3: INDENTED plain-text under a `- **DM (...):**` label.
    b = mb("### P\n- **DM (Use InMail: NO):**\n  Good morning,\n\n  Paragraph two of this message.\n\n"
           "- **Note:**\n  the short invite text.\n")
    h.assert_true("[message-formats] shape 3: indented plain-text DM body (house format) is parsed",
                  any("Paragraph two of this message" in x[1] for x in b))
    h.assert_true("[message-formats] a `- **DM (...):**` house label is classified as a DM",
                  any(x[0] == "DM" and "Paragraph two" in x[1] for x in b))
    h.assert_true("[message-formats] a `- **Note:**` house label is classified as a connection note",
                  any(x[0] == "connection note" and "short invite" in x[1] for x in b))

    # Shape 4: fenced ``` code block.
    b = mb("### P\n**Connection note (243 chars):**\n```\nGood morning, text inside a code fence.\n```\n")
    h.assert_true("[message-formats] shape 4: fenced code-block body is parsed",
                  any("inside a code fence" in x[1] for x in b))

    # Shape 5: inline body on the label line.
    b = mb("### P\n**Connection note** (223 chars): Good morning, every word here shares one line with its "
           "label, which is well over twenty characters.\n")
    h.assert_true("[message-formats] shape 5: inline body on the label line is parsed",
                  any("shares one line with its" in x[1] for x in b))

    # Shape 6: flush-left plain-text under a `**DM …:**` label.
    b = mb("### P\n**Direct message · Use InMail: NO** (send after accept):\nGood morning,\n\n"
           "No indent on this message and it has two paragraphs.\n\n## Notes\n")
    h.assert_true("[message-formats] shape 6: flush-left DM body under a label is parsed",
                  any("No indent on this message" in x[1] for x in b))

    # A connection note is ONE paragraph: a trailing annotation after it is NOT swept in.
    b = mb("### P\n**Connection note (250 chars):**\nGood morning, the invite stops at this period.\n\n"
           "Reminder to self: the longer messages come later.\n")
    note = next((x[1] for x in b if x[0] == "connection note"), "")
    h.assert_true("[message-formats] a note's trailing annotation is NOT swept into the note body",
                  "the invite stops at this period" in note and "Reminder to self" not in note)

    # A bold PROSE sentence that mentions the words is NOT a message label (no false fire).
    prose = ("### P\n**Messages: NOT-DRAFTED for this person yet. The profile · connection note · DM "
             "set gets written once the opening is confirmed.**\nProfile: https://example.com/in/x\n")
    h.assert_true("[message-formats] bold prose mentioning 'connection note · DM' is NOT read as a label",
                  not has_message_label(prose) and len(mb(prose)) == 0)

    # A not-sendable inline body ('not applicable') creates no block.
    b = mb("### P\n**Connection note:** not applicable (email channel). **Use InMail: NO**\n")
    h.assert_true("[message-formats] a 'not applicable' inline note creates no sendable block", len(b) == 0)

    # DM-first: a DM label that names the connection-note alternative is a DM, not a note.
    b = mb("### P\n**First DM (Use InMail: NO, a free connection note is available):**\n"
           "> Good morning, this one is the message.\n")
    h.assert_true("[message-formats] a DM label naming 'connection note' is classified DM (not note)",
                  any(x[0] == "DM" for x in b) and not any(x[0] == "connection note" for x in b))


# The selftest's own claims manifest. The live projects/CLAIMS-MANIFEST.md is the USER's
# file: they are told to replace its domain, nouns and placeholder route with their own, so
# the selftest must never read it. This fixture matches the fixture dossier's links and copy.
_SELFTEST_MANIFEST = """domain: example.com

claim-nouns: stockroom recount, shelf labels, stockroom layout, staff schedule, budget, audit

## example-case-study

slug: example-case-study
source-of-truth: projects/example-case-study/index.html
scope-line: "A placeholder route used only by the selftest fixture."
shows: stockroom recount, shelf labels, stockroom layout
never-claim-here: sole owner, ran the whole warehouse alone, every store in the chain
"""


def selftest() -> int:
    """Run the selftest against its own fixture manifest, then restore the live one."""
    import tempfile
    global MANIFEST_PATH, _MANIFEST_CACHE, _LINK_RE_CACHE, _LINK_RE_LOADED
    saved = (MANIFEST_PATH, _MANIFEST_CACHE, _LINK_RE_CACHE, _LINK_RE_LOADED)
    with tempfile.TemporaryDirectory() as md:
        fixture = Path(md) / "CLAIMS-MANIFEST.md"
        fixture.write_text(_SELFTEST_MANIFEST, encoding="utf-8")
        MANIFEST_PATH, _MANIFEST_CACHE, _LINK_RE_CACHE, _LINK_RE_LOADED = fixture, None, None, False
        try:
            return _selftest_body()
        finally:
            MANIFEST_PATH, _MANIFEST_CACHE, _LINK_RE_CACHE, _LINK_RE_LOADED = saved


def _selftest_body() -> int:
    import shutil, tempfile
    root = Path(__file__).resolve().parents[1]
    # The fixture must be a CLEAN, LIVE dossier: every rule below is tested by poisoning
    # it, so a baseline that is already dirty makes the whole selftest unreadable. It is
    # fully synthetic (see applications/EXAMPLE-fixture-selftest/), so this runs clean
    # on a fresh clone with no real user data.
    real = root / "applications/EXAMPLE-fixture-selftest"
    if not real.is_dir():
        # Exit 1, not 0. A vanished fixture must never read as a passing gate: any CI
        # or agent checking only the exit code would take "skipped" for "green" and ship.
        print("SELFTEST CANNOT RUN: the fixture dossier is not on disk.")
        print("The gate is UNVERIFIED. Restore applications/EXAMPLE-fixture-selftest/ before trusting it.")
        return 1

    _seed_fixture_registries()

    print("SELFTEST: the gate must CATCH each shape of mistake it exists to prevent.\n")
    h = _Harness()
    for rule, name, poison in SELFTEST_CASES:
        with tempfile.TemporaryDirectory() as td:
            found = check_dossier(_poisoned(real, Path(td) / "dossier", poison))
            h.expect(rule, name, found, f"Poison: {poison[:80]}")

    # R8: structural, so its poison is a deletion, not an injection: remove the
    # pre-send research audit and the gate must refuse to let the outbound copy ship.
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "dossier"
        shutil.copytree(real, tmp)
        (tmp / "pre-send-check.md").unlink(missing_ok=True)
        h.expect("R8", "outbound copy with no pre-send research audit",
                 check_dossier(tmp))

    # R8 FULL-TEXT (S8): the posting may live in jd-*.md OR under sources/, never needs both; with
    # neither on disk, a FULL-TEXT [x] is a claim with nothing behind it.
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "dossier"
        shutil.copytree(real, tmp)
        jds = sorted(tmp.glob("jd-*.md"))
        h.refuse("R8", "FULL-TEXT backed by the dossier's jd-*.md alone (no copy under sources/)",
                 check_dossier(tmp))
        moved = (tmp / "sources" / "acme-jd-role.md")
        moved.write_text(jds[0].read_text(encoding="utf-8") if jds else "url: x\n", encoding="utf-8")
        for j in jds:
            j.unlink()
        h.refuse("R8", "FULL-TEXT backed by a jd-named file under sources/ alone", check_dossier(tmp))
        moved.unlink()
        h.expect("R8", "FULL-TEXT marked [x] with no stored posting anywhere", check_dossier(tmp))

    # R8 marking (S8): the template writes each item in bold (`- [x] **FULL-TEXT**`); a fully
    # marked template checklist must read as marked.
    tpl_psc = root / "applications" / "TEMPLATE-company-role" / "pre-send-check.md"
    h.assert_true("[R8] the shipped TEMPLATE pre-send-check.md is on disk", tpl_psc.is_file(),
                  "Restore applications/TEMPLATE-company-role/: without it the template cases prove nothing.")
    if tpl_psc.is_file():
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td) / "dossier"
            shutil.copytree(real, tmp)
            (tmp / "pre-send-check.md").write_text(
                tpl_psc.read_text(encoding="utf-8").replace("- [ ]", "- [x]"), encoding="utf-8")
            h.refuse("R8", "the TEMPLATE checklist with every bold item marked [x] reads as marked",
                     check_dossier(tmp))

    # R11 labels (S7): the template's tailoring.md uses the exact labels R11 reads, and the bare
    # **IN:** / **OUT:** labels it once used are not mistaken for a declaration.
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "dossier"
        shutil.copytree(real, tmp)
        tf = tmp / "resume" / "tailoring.md"
        tf.write_text("## Cards played\n\n**IN:** the platform card\n**OUT:** nothing\n", encoding="utf-8")
        _bare = [f for f in check_dossier(tmp) if f.rule == "R11" and "declaration found" in f.detail]
        h.assert_true("[R11] bare **IN:**/**OUT:** labels are reported as no declaration", bool(_bare))
        tpl = root / "applications" / "TEMPLATE-company-role" / "resume" / "tailoring.md"
        h.assert_true("[R11] the shipped TEMPLATE tailoring.md is on disk", tpl.is_file(),
                      "Restore applications/TEMPLATE-company-role/: without it the template case proves nothing.")
        if tpl.is_file():
            tf.write_text(tpl.read_text(encoding="utf-8"), encoding="utf-8")
            _tpl = [f for f in check_dossier(tmp) if f.rule == "R11" and "declaration found" in f.detail]
            h.assert_true("[R11] the shipped TEMPLATE tailoring.md carries the labels R11 reads",
                          not _tpl, "Template and gate disagree on the Cards IN/OUT labels again.")

    # R9: the résumé enters the gate. Inject a retired employer string into a copy of
    # the fixture's resume.html and assert R9 fires. This is the guard that would catch
    # a retired employer name shipping logged-but-unexecuted.
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "dossier"
        shutil.copytree(real, tmp)
        rdir = tmp / "resume"; rdir.mkdir(exist_ok=True)
        (rdir / "resume.html").write_text(
            '<div class="job-title"><span class="co">Ferrovia Labs</span> · Shift Supervisor</div>',
            encoding="utf-8")
        h.expect("R9", "a retired-from-resume employer in resume.html",
                 check_dossier(tmp), "The resume is outside the gate again.")

    # Outreach is on demand, so a dossier with no referrals.md is normal: R0 stays quiet,
    # R1/R2/R4/R7 are recorded as not applicable, and cover/answer/resume rules still run.
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "dossier"
        shutil.copytree(real, tmp)
        shutil.rmtree(tmp / "sources", ignore_errors=True)
        for jd in tmp.glob("jd-*.md"):
            jd.unlink()
        h.expect("R0", "a dossier with no stored sources at all (no sources/, no jd-*.md)", check_dossier(tmp))

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "dossier"
        shutil.copytree(real, tmp)
        (tmp / "referrals.md").unlink(missing_ok=True)
        found = check_dossier(tmp)
        h.refuse("R0", "a dossier with no referrals.md is not a structure failure (outreach is on demand)", found)
        h.assert_true("[R0] the message-only rules are recorded NOT APPLICABLE, not claimed as checked",
                      set(_RULES_NA) >= {"R1", "R2", "R4", "R7"} and not _RULES_SKIPPED,
                      f"_RULES_NA was {_RULES_NA!r}, _RULES_SKIPPED {_RULES_SKIPPED!r}.")
        cf = tmp / "cover-letter" / "cover-note.md"
        cf.write_text(cf.read_text(encoding="utf-8").replace(
            "\n---\n", "\n---\nReturns dropped 450% for the warehouse.\n", 1), encoding="utf-8")
        h.expect("R6", "with no referrals.md, a retracted metric in the cover letter is STILL caught",
                 check_dossier(tmp), "The missing-referrals branch is skipping the cover again.")

    # R7: DEFAULT DENY. A person section carrying a message but no sourced quotation
    # and no OPERATOR-VERIFY line must be refused: you only cold-message someone
    # because you claim to know something about them.
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "dossier"
        shutil.copytree(real, tmp)
        ref = tmp / "referrals.md"
        t = ref.read_text(encoding="utf-8").replace(
            "## The messages",
            "## The messages\n\n### Alex Kim, Nursing Director\n\n"
            "> Alex, the Clinical Educator opening looks close to my two years at Northwind. Ten minutes this week?\n", 1)
        ref.write_text(t, encoding="utf-8")
        h.expect("R7", "a person section with a message, no sourced quote and no OPERATOR-VERIFY",
                 check_dossier(tmp))

    # A NEGATIVE case: the gate must NOT fire. A DM label routinely explains its
    # InMail verdict by naming the free alternative ("...free connection note is
    # available"), so a loose connection-note pattern would happily claim the DM's
    # body and then R4 would cap a legitimately long DM at 300 characters. A false
    # positive is not a harmless gate: it teaches the next agent that a red gate means
    # "trim the message", and real copy gets mangled to satisfy a rule that never
    # applied.
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "dossier"
        shutil.copytree(real, tmp)
        ref = tmp / "referrals.md"
        t = ref.read_text(encoding="utf-8")
        long_dm = "> Jordan, " + ("Here is one more plain line about how the inventory audit went. " * 12) + "Thanks"
        t = t.replace("**Connection note**\n> Hi Jordan,",
                      "**First DM (Use InMail: NO - a free connection note is available)**\n"
                      f"{long_dm}\n\n**Connection note**\n> Hi Jordan,", 1)
        ref.write_text(t, encoding="utf-8")
        h.refuse("R4", "a long DM whose label mentions 'connection note' is NOT capped",
                 check_dossier(tmp))

    # THE THREE NEGATIVES THAT KEEP THE OWNERSHIP HARDENING HONEST.
    # Each guards a false positive that a naive tightening would introduce. A noisy
    # gate gets disabled, and a disabled gate catches nothing at all.
    ownership_negatives = [
        # 1. Quoting the POSTING, attributed to the posting. The posting is the RIGHT
        #    source for it, so R1 must stay quiet: this is the line between the
        #    ownership check and cargo-culting it.
        ("R1", "a posting quote openly attributed to the job posting is NOT flagged",
         '> Hi Jordan, Acme\'s posting says "thinks like a builder, ships like an engineer, and '
         'treats feedback as fuel" and that is how I already work.'),
        # 2. A real quotation from the person's OWN stored source, attributed to them.
        #    This proves source_belongs_to actually resolves an owner rather than the
        #    ownership check being vacuously strict.
        ("R1", "a verbatim quote from the person's OWN stored source is NOT flagged",
         '> Hi Jordan, you said "Loved your talk on internal tooling" and that means a lot '
         'coming from you.'),
        # 3. An em-dash inside a SENT LOG record. A record is a note to you, not copy
        #    for a recipient, so the voice rules do not apply to it. Collapsing that
        #    distinction puts real dossiers red during a build for no honesty reason.
        ("R5", "an em-dash inside a SENT LOG record is NOT flagged as sendable copy",
         '> **SENT LOG (2024-01-02):** Note went to the clinic lead \u2014 no answer so far.'),
    ]
    for rule, name, good in ownership_negatives:
        with tempfile.TemporaryDirectory() as td:
            h.refuse(rule, name, check_dossier(_poisoned(real, Path(td) / "dossier", good)))

    # A MESSAGE THAT ALREADY LEFT IS HISTORY FOR THE COPY-QUALITY RULES.
    # Both sides, on the same person: an unsent over-confident note AND DM must fire the voice
    # register; with a dated, kind-scoped SENT line ("(connection note). DM: send after accept.")
    # the NOTE goes quiet and the DM, which has not gone out, is still graded.
    def _two_messages(tmp: Path, marker: str) -> list:
        ref = tmp / "referrals.md"
        t2 = ref.read_text(encoding="utf-8")
        head = "### 2. Sam Okafor, Engineering Manager at Acme Corp"
        i = t2.index(head)
        j = t2.index("\n", i) + 1
        block = ("**Connection note**\n> Sam, the resume went in today. A second reader at intake is exactly how I run a desk.\n\n"
                 "**Direct message (Use InMail: NO)**\n> Sam, appreciate the accept.\n>\n"
                 "> Intake gets a second reader on your team, which is close to how I work.\n\n")
        t2 = t2[:j] + (marker + "\n\n" if marker else "") + block + t2[j:]
        ref.write_text(t2, encoding="utf-8")
        return [f for f in check_dossier(tmp)
                if f.rule == "R5" and "Sam" in f.where and "over-confidence" in f.detail]

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "dossier"
        shutil.copytree(real, tmp)
        hits = _two_messages(tmp, "")
        h.assert_true("[R5] the voice register FIRES on an unsent over-confident note AND DM",
                      any("note" in f.where.lower() for f in hits)
                      and any("note" not in f.where.lower() for f in hits),
                      f"got: {[f.where for f in hits]}")
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "dossier"
        shutil.copytree(real, tmp)
        hits = _two_messages(tmp, "SENT 2024-01-02 (connection note, by you). DM: send after accept.")
        note_hits = [f for f in hits if "connection note" in f.where.lower()]
        dm_hits = [f for f in hits if "connection note" not in f.where.lower()]
        h.assert_true("[R5-neg] a connection note that already LEFT is not graded for voice (history)",
                      not note_hits, f"still graded: {[f.where for f in note_hits]}")
        h.assert_true("[R5] ...and the DM on the same person, which has NOT gone out, still is",
                      bool(dm_hits), "the SENT line's 'DM: send after accept' must not read as a sent DM")

    # R12 NEGATIVES: the anchor is the whole point, so it is tested from both sides.
    # A blanket ban on "pet insurance" would red every honest dossier applying to an
    # actual pet-insurance company, get switched off, and catch nothing. These prove
    # R12 fires ONLY on your own employer/domain, never on a TRUE statement about a
    # target or the corrected copy.
    core_facts_negatives = [
        # 1. A TARGET truthfully called pet insurance. The note describes THEM,
        #    mentions no Globex, and must sail through.
        ("R12", "a target company truthfully called a pet-insurance company is NOT flagged",
         '> Jordan, a pet-insurance company like Acme Corp is where I want to take my claims '
         'work.'),
        # 2. The CORRECTED framing. "Globex" is present, but next to its grounded
        #    descriptor, not "insurer" or "pet insurance": this is what the fix
        #    writes, so it must pass or the gate would block its own remedy.
        ("R12", "the corrected framing of Globex as a veterinary-scheduling vendor is NOT flagged",
         '> Globex makes veterinary scheduling software. I ran its front office and rebuilt the '
         'appointment book.'),
    ]
    for rule, name, good in core_facts_negatives:
        with tempfile.TemporaryDirectory() as td:
            h.refuse(rule, name, check_dossier(_poisoned(real, Path(td) / "dossier", good)))

    # A FOURTH ownership negative, guarding the acceptance path the baseline fixture
    # does not exercise on its own, which is exactly why it would rot unnoticed. A
    # SHARED source (a team page, a multi-quote article) is named after the COMPANY,
    # so neither the filename nor the header names the person; ownership has to
    # resolve through their name sitting beside the quotation INSIDE the file. If that
    # path ever breaks, the first symptom is a false positive on honest outbound copy,
    # and by then the gate is already being ignored. The padding is deliberate: it
    # pushes the name past the HEADER_CHARS window so this really tests the
    # neighbourhood path and not the header.
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "dossier"
        shutil.copytree(real, tmp)
        pad = "Background on the district, its schools and its bus routes. " * 60
        (tmp / "sources").mkdir(exist_ok=True)
        (tmp / "sources" / "company-team-page.md").write_text(
            "---\nurl: https://example.com/team\nfetched: 2024-01-02\n---\n\n" + pad +
            "\n\nSam Lee, Head of Teaching, on how the team works: "
            '"we plan every unit together and grade against one rubric".\n',
            encoding="utf-8")
        ref = tmp / "referrals.md"
        t = ref.read_text(encoding="utf-8").replace(
            "## The messages",
            "## The messages\n\n### Sam Lee, Head of Teaching\n\n"
            '> Hi Sam, you said "we plan every unit together and grade against one rubric" '
            "and our department could use that.\n", 1)
        ref.write_text(t, encoding="utf-8")
        h.refuse("R1", "a quote from a SHARED source resolves by the person's name beside "
                       "it IN the file (not the filename, not the header)",
                 check_dossier(tmp))

    # HOLE 2, second half: a gate that turns itself off must SAY SO. Assert the
    # annotation-silenced blocks are named and counted on the NOT-checked line, not
    # merely handled internally; an unreported suppression is the same failure in a
    # quieter coat, because the PASS is what gets trusted.
    with tempfile.TemporaryDirectory() as td:
        tmp = _poisoned(real, Path(td) / "dossier",
                        '> **SENT LOG (2024-01-02):** Mailed the note; the staff page lists her as '
                        '"charge nurse at somewhere".')
        import io, contextlib
        buf, argv = io.StringIO(), sys.argv
        sys.argv = ["verify_claims.py", str(tmp)]
        try:
            with contextlib.redirect_stdout(buf):
                main()
        finally:
            sys.argv = argv
        out = buf.getvalue()
        reported = "NOT checked:" in out and "🔇" in out and "SENT LOG" in out and "silences" in out
        h.assert_true("[report] every annotation-silenced block is named + counted in NOT-checked",
                      reported, "The gate silenced a block without saying so. That is the worse failure: "
                                "an unreported suppression makes the PASS a lie.\n"
                                f"        NOT-checked line was: {out[out.find('NOT checked:'):][:200]!r}")

    # R9b: the retired-claim registry on a DOSSIER's résumé
    # Three properties, because the exemption for dead dossiers is a suppression vector and must
    # be proven not to leak.
    with tempfile.TemporaryDirectory() as td:
        import shutil
        live = Path(td) / "live-dossier"
        shutil.copytree(real, live)
        rh = live / "resume" / "resume.html"
        if rh.exists():
            base = rh.read_text(encoding="utf-8")
            # (a) a retired claim on a LIVE dossier's résumé must FAIL
            rh.write_text(base.replace("</body>", "<p>This tool balances the drawer by itself.</p></body>", 1)
                          if "</body>" in base else base + "\n<p>This tool balances the drawer by itself.</p>",
                          encoding="utf-8")
            hits = [f for f in check_dossier(live) if f.rule == "R9" and "drawer by itself" in f.detail]
            h.assert_true("[R9b] a retired claim on a LIVE dossier's résumé is CAUGHT",
                          bool(hits),
                          "canon.py's registry is not reaching dossier résumés. This is exactly the "
                          "hole that would let a corrected overclaim sit on a SUBMITTED résumé at exit 0.")
            # (b) a dossier the tracker calls dead is exempt AND the exemption is NAMED. The selftest
            #     runs in a temporary copy with no tracker, so it writes its own one-row tracker.
            tracker = root / "pipeline" / "tracker.html"
            tracker.write_text('{co:"Acme", status:"rejected", folder:"applications/' + real.name + '"}\n',
                               encoding="utf-8")
            try:
                dead_status = _dossier_status_if_dead(real)
                check_dossier(real)              # populates _HISTORY_SKIPPED for THAT dossier
                h.assert_true("[R9b] the dead-dossier exemption is NAMED, never silent",
                              dead_status == "rejected" and any("retired-claim registry" in s for s in _HISTORY_SKIPPED),
                              f"{real.name} was exempted without the note. An unreported "
                              "suppression makes the PASS unsizeable.")
            finally:
                tracker.unlink()
            # (c) the exemption must NOT be self-grantable: a temp copy has no tracker row,
            #     so it is treated as LIVE. If this ever flips, any dossier could dodge R9b.
            h.assert_true("[R9b] a dossier with no tracker row is treated as LIVE, not dead",
                          _dossier_status_if_dead(live) is None,
                          "An unknown dossier was treated as dead. The exemption must fail CLOSED.")
            # (d) DELETING resume.html must not silently disable the résumé + cover-letter rules.
            #     Renaming one file must not turn R9, R9b, R10-on-the-résumé and the cover-letter
            #     scan off while the report still claims to have checked them.
            rh.write_text(base, encoding="utf-8")
            (live / "resume" / "resume.html").unlink()
            h.assert_true("[R9b] a résumé PDF with NO resume.html source is a FINDING, not silence",
                          any(f.rule == "R9" and "NO resume.html" in f.detail
                              for f in check_dossier(live)),
                          "The gate went quiet when its input file vanished. A rule that can be "
                          "switched off by a filename must say it was switched off.")
            # (e) the RENDERED PDF is scanned, not just the HTML. The PDF is the uploaded file.
            #     PyMuPDF is optional, so this is one case with or without it: the case count never
            #     depends on what the machine has installed.
            try:
                import fitz as _fz
            except ImportError:
                _fz = None
            _rendered_pdf_case(h, live, _fz)
            _rendered_pdf_case(h, live, None, label="[R9b] the rendered-PDF case still runs when PyMuPDF is absent")
            # (f) an EXISTING but UNREADABLE PDF fails LOUD, never a silent skip: a clean HTML
            #     source beside a stale/corrupt PDF (or a missing PyMuPDF) must not report CLEAN
            #     while the fabrication ships in the file a real person would actually receive.
            for _p in (live / "resume").glob("*.pdf"):
                _p.unlink()
            (live / "resume" / "corrupt.pdf").write_bytes(b"%PDF-1.4 not a real pdf, unreadable bytes")
            h.assert_true("[R9b] an EXISTING but unreadable PDF fails LOUD, never a silent skip",
                          any(f.rule == "R9" and "could not be read" in f.detail
                              for f in check_dossier(live)),
                          "A PDF a real person would receive could not be read and the gate stayed "
                          "silent, the exact way a stale fabrication-carrying PDF ships.")
            # (g) a dossier CANNOT silence its own outbound gate with an embedded canon:allow;
            #     that escape is for documentation surfaces only.
            for _p in (live / "resume").glob("*"):
                _p.unlink()
            (live / "resume" / "resume.html").write_text(
                "This tool balances the drawer by itself. "
                "<!-- canon:allow example-retired-claim - bypass attempt -->", encoding="utf-8")
            h.assert_true("[R9b] an embedded canon:allow in outbound copy does NOT silence the gate",
                          any(f.rule == "R9" and "drawer by itself" in f.detail
                              for f in check_dossier(live)),
                          "A dossier silenced its OWN outbound gate with a canon:allow comment.")
            # (h) application.md's free-text form answer is OUTBOUND copy: a retired claim there
            #     reaches a real person exactly like the résumé does.
            (live / "application.md").write_text(
                '## Optional free-text ("Why us")\n'
                "> This tool balances the drawer by itself, which is why I want to join.\n",
                encoding="utf-8")
            h.assert_true("[R9b] a retired claim in application.md's free-text answer is CAUGHT",
                          any(f.rule == "R9" and f.where == "application.md"
                              for f in check_dossier(live)),
                          "application.md is outbound copy a real person reads; a fabrication "
                          "there must fail the gate, not slip through.")
            # (i) a genuine correction banner (a correction verb plus the quoted OLD value, on
            #     ONE line) is a DOCUMENTATION record, not outbound copy: it must NOT false-fire,
            #     or a clean dossier goes red and the gate gets scrolled past out of habit.
            (live / "application.md").write_text(
                "## Exact form answers\n"
                '> Corrected (ADR-0001): the free-text answer was rewritten. **What was originally '
                'submitted said "this tool balances the drawer by itself."** Recover the '
                "original from source control.\n", encoding="utf-8")
            h.assert_true("[R9b] a correction banner (correction + quoted old value on ONE line) "
                          "in application.md does NOT false-fire",
                          not any(f.rule == "R9" and f.where == "application.md"
                                  and "drawer by itself" in f.detail.lower()
                                  for f in check_dossier(live)),
                          "A documentation banner recording a CORRECTION was flagged as an "
                          "assertion. That false-red is how a real gate gets ignored.")
            # (j) correspondence/*.md are drafted recruiter emails: outbound copy, also scanned.
            (live / "correspondence").mkdir(exist_ok=True)
            (live / "correspondence" / "draft-email.md").write_text(
                "Hi, the tool I'm proudest of balances the drawer by itself, end to end.\n",
                encoding="utf-8")
            h.assert_true("[R9b] a retired claim in correspondence/*.md is CAUGHT",
                          any(f.rule == "R9" and f.where.startswith("correspondence/")
                              for f in check_dossier(live)),
                          "A drafted recruiter email carrying a retired claim slipped the "
                          "outbound gate.")
            # (k) referrals.md's sendable DM/notes are outbound too, and this must reach them
            #     through the SAME canon registry as the résumé, not just verify_claims' own R3
            #     literal-string list.
            ref = live / "referrals.md"
            t = ref.read_text(encoding="utf-8").replace(
                "## The messages",
                "## The messages\n\n### Retired-Claim Person, Payroll Lead at Acme Corp\n\n"
                "**Connection note**\n> Hi, would love to connect about the Payroll Lead role.\n\n"
                "**Direct message (Use InMail: NO)**\n> This tool balances the drawer "
                "by itself, and that is exactly the craft I want to bring to the team.\n", 1)
            ref.write_text(t, encoding="utf-8")
            h.assert_true("[R9b] a retired claim (canon registry) in a referrals.md DM is CAUGHT",
                          any(f.rule == "R9" and f.where.startswith("referrals.md")
                              for f in check_dossier(live)),
                          "An outreach DM carrying a retired claim slipped the outbound gate that "
                          "reaches the résumé.")

    _selftest_prep_and_deck(h, real)

    # TWO R10 NEGATIVE cases: the gate must NOT fire on the true claim+link pairs.
    # A false positive here teaches the next agent that a red R10 means "strip the
    # claim", and honest copy gets mangled to satisfy a rule that never applied.
    r10_negatives = [
        # The claim matches the manifest's own shows: list, so R10 must stay quiet.
        ("a claim matching the manifest's shows: list is NOT flagged",
         '> Hi Jordan, closest thing I have is a stockroom recount with new shelf labels '
         'behind it, at example.com/example-case-study'),
        # A second true claim+link pair, phrased differently, to prove the negative
        # is not an accident of one specific sentence shape.
        ("a second true claim+link pair, differently phrased, is NOT flagged",
         '> Hi Sam, my closest work is a stockroom layout I redid, shelf labels and all, with '
         'the case study at example.com/example-case-study'),
    ]
    for name, good in r10_negatives:
        with tempfile.TemporaryDirectory() as td:
            h.refuse("R10", name, check_dossier(_poisoned(real, Path(td) / "dossier", good)))

    # R10's work-claim nouns are the USER's, read from the manifest's `claim-nouns:` lines;
    # the built-in default is empty, so no one person's nouns ride along in the script.
    h.assert_true("[R10] the selftest reads its own fixture manifest, never the user's live file",
                  MANIFEST_PATH != root / "projects" / "CLAIMS-MANIFEST.md",
                  f"MANIFEST_PATH is {MANIFEST_PATH}")
    h.assert_true("[R10] the built-in work-claim noun list ships empty",
                  WORK_CLAIM_NOUNS == [])
    h.assert_true("[R10] work-claim nouns are read from the manifest's claim-nouns: line",
                  "staff schedule" in work_claim_nouns(),
                  f"work_claim_nouns() returned {work_claim_nouns()!r}")
    _m = load_manifest()
    if _m is not None:
        _saved_nouns = _m.get("claim_nouns")
        _m["claim_nouns"] = []
        try:
            _amber = '> I spent the last year on a staff schedule for the night crew; the case study is at example.com/example-case-study'
            with tempfile.TemporaryDirectory() as td:
                h.refuse("R10", "with no claim-nouns: line, a noun near the link is not compared",
                         check_dossier(_poisoned(real, Path(td) / "dossier", _amber)))
        finally:
            _m["claim_nouns"] = _saved_nouns

    # And the real dossier, unpoisoned, must be clean.
    try:
        import fitz as _fitz_probe  # noqa: F401
        _have_fitz = True
    except ImportError:
        _have_fitz = False
        print("  SKIPPED  [live] the fixture's rendered PDF was not read: PyMuPDF (fitz) is not installed")
    live = _without_unread_pdfs(check_dossier(real), _have_fitz)
    _pdf_miss = Finding("R9", "resume/x.pdf", "the rendered PDF could not be read")
    _other = Finding("R9", "resume/resume.html", "a retired claim")
    h.assert_true("[live] with PyMuPDF missing only the unread-PDF finding is set aside",
                  _without_unread_pdfs([_pdf_miss, _other], False) == [_other]
                  and len(_without_unread_pdfs([_pdf_miss, _other], True)) == 2)
    clean = len(live) == 0
    h.assert_true("[live] the real dossier is clean", clean)
    if not clean:
        for f in live:
            print(f); print()
    _selftest_r11(h)

    # The six message-body shapes + the anti-false-label guard (unit-level).
    _selftest_message_formats(h)

    # FAIL CLOSED, at the dossier level: a section carrying a message LABEL from which
    # no body parses must be a LOUD R0 finding, never a silent pass. This turns the
    # parsing-hole class into a permanent case, so a future regression that stops
    # parsing a body goes red instead of quiet.
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "dossier"
        shutil.copytree(real, tmp)
        ref = tmp / "referrals.md"
        t = ref.read_text(encoding="utf-8").replace(
            "## The messages",
            "## The messages\n\n### Dana Reyes, Head of Finance\n"
            "**Profile: https://example.com/in/dana**\n"
            "- **DM (Use InMail: NO):**\n\n### Next placeholder\n", 1)
        ref.write_text(t, encoding="utf-8")
        h.assert_true("[R0] a message label with no parseable body is a fail-closed finding",
                      any(f.rule == "R0" and "no sendable" in f.detail for f in check_dossier(tmp)))

    # THE TWO ASSERTIONS THAT MAKE A GREEN RUN MEAN SOMETHING.
    # A count alone proves nothing: neuter a rule, delete its case, and `passed ==
    # total` still holds. So the run is also refused when a rule this module can EMIT
    # was never fired by a positive case, and when the case count drops below its
    # ratchet. Both name what is missing, loudly, rather than printing OK.
    uncovered = sorted(implemented_rules() - h.covered,
                       key=lambda r: int(r[1:]))
    covered_ok = not uncovered
    if not covered_ok:
        print("\n  🔴 RULE COVERAGE FAILURE: these rules are IMPLEMENTED but NO positive")
        print("     selftest case fires them, so nothing here proves they still work:")
        for r in uncovered:
            print(f"       · {r}: add a case to SELFTEST_CASES (or a structural case) that MUST trip {r}")
        print("     A rule with no case is a rule that can be neutered silently.")
    floor_ok = h.total >= MIN_SELFTEST_CASES
    if not floor_ok:
        print(f"\n  🔴 CASE FLOOR FAILURE: {h.total} cases ran, but MIN_SELFTEST_CASES is "
              f"{MIN_SELFTEST_CASES}.")
        print("     Cases were deleted, or a fixture dossier vanished. Never lower the floor")
        print("     to make a run pass: shrinking the denominator is the exact failure this")
        print("     assertion exists to prevent. Restore the case or the fixture.")

    ok = h.passed == h.total and clean and covered_ok and floor_ok
    print(f"\n{'SELFTEST OK' if ok else 'SELFTEST FAILED'}: {h.passed}/{h.total} cases, "
          f"{len(h.covered)}/{len(implemented_rules())} rules exercised by a positive case, "
          f"live dossier {'clean' if clean else 'DIRTY'}")
    return 0 if ok else 1


def _selftest_prep_and_deck(h: _Harness, real: Path) -> None:
    """Selftest cases for R10 extensions, prep surfaces (R9b), deck mode (R13-R15), and R16 JD map."""
    import os
    import shutil
    import tempfile
    from unittest.mock import patch

    # R10: thousands comma split, multi-segment path/fragment, route alias, check: no-page, dead resume R10 skip
    global MANIFEST_PATH, _MANIFEST_CACHE, _LINK_RE_CACHE, _LINK_RE_LOADED
    saved_m = (MANIFEST_PATH, _MANIFEST_CACHE, _LINK_RE_CACHE, _LINK_RE_LOADED)
    with tempfile.TemporaryDirectory() as td:
        t = Path(td)
        mf = t / "CLAIMS-MANIFEST.md"
        mf.write_text(
            "domain: example.com\n\n"
            "## audit\n"
            "route: work/audit, old/audit\n"
            "shows: month-end close, reconciliation\n"
            "never-claim-here: 1,250, old metric\n\n"
            "## removed\n"
            "route: work/removed\n"
            "check: no-page\n\n"
            "## resume\n"
            "route: resume/sample.pdf\n"
            "check: link-only\n",
            encoding="utf-8",
        )
        MANIFEST_PATH, _MANIFEST_CACHE, _LINK_RE_CACHE, _LINK_RE_LOADED = mf, None, None, False
        try:
            loaded = load_manifest()
            never_terms = [x[0] for x in loaded["sections"]["audit"]["never"]]
            h.assert_true("[R10] load_manifest splits '1,250, old metric' without creating bare '1'",
                          never_terms == ["1,250", "old metric"], f"got {never_terms!r}")
            h.assert_true("[R10] resolve_link_path handles nested path, fragment, route alias, and PDF",
                          resolve_link_path("work/audit/#sec", loaded["aliases"]) == "audit"
                          and resolve_link_path("old/audit/", loaded["aliases"]) == "audit"
                          and resolve_link_path("resume/sample.pdf", loaded["aliases"]) == "resume")
            f_nopage: list = []
            check_link_claims("test", "See example.com/work/removed/ for details.", f_nopage)
            h.expect("R10", "check: no-page link is RED", f_nopage)
            f_digit: list = []
            check_link_claims("test", "The fall audit covered 31 storage rooms: example.com/work/audit/#sec", f_digit)
            h.refuse("R10", "digit '1' beside a link carrying '1,250' in never-claim-here is quiet", f_digit)
            # Dead dossier skips R10 on resume/resume.html and logs it in _HISTORY_SKIPPED
            dead_d = t / "dead-clinic"
            shutil.copytree(real, dead_d)
            (dead_d / "resume" / "resume.html").write_text(
                '<ul><li>Old metric audit at <a href="https://example.com/work/audit/">audit</a></li></ul>',
                encoding="utf-8",
            )
            tracker = Path(__file__).resolve().parents[1] / "pipeline" / "tracker.html"
            tracker.write_text('{co:"Clinic", status:"rejected", folder:"applications/dead-clinic"}\n',
                               encoding="utf-8")
            try:
                found_dead = check_dossier(dead_d)
                h.refuse("R10", "dead dossier skips R10 on resume/resume.html",
                         [f for f in found_dead if f.where.startswith("resume/")])
                h.assert_true("[R10] dead dossier resume skip is logged in _HISTORY_SKIPPED",
                              any("R10 link-claims" in s for s in _HISTORY_SKIPPED))
            finally:
                tracker.unlink(missing_ok=True)
        finally:
            MANIFEST_PATH, _MANIFEST_CACHE, _LINK_RE_CACHE, _LINK_RE_LOADED = saved_m

    # Prep surfaces (R9b): interview-prep, calls/, deck/notes, correspondence/ caught; transcript skipped
    with tempfile.TemporaryDirectory() as td:
        live = Path(td) / "live-dossier"
        shutil.copytree(real, live)
        for sub in ("calls", "deck", "correspondence/drafts"):
            (live / sub).mkdir(parents=True, exist_ok=True)
        prep_cases = [
            ("interview-prep.md", "This tool balances the drawer by itself.\n"),
            ("calls/prep.md", "The system balances the drawer by itself every Friday.\n"),
            ("deck/notes.md", "## s1\nOur checkout balances the drawer by itself.\n"),
            ("correspondence/drafts/reply.md", "It balances the drawer by itself for night staff.\n"),
        ]
        for rel, body in prep_cases:
            (live / rel).write_text(body, encoding="utf-8")
        (live / "calls" / "screen-transcript.md").write_text(
            "speaker: balances the drawer by itself\n", encoding="utf-8")
        found = check_dossier(live)
        for rel, _ in prep_cases:
            h.assert_true(f"[R9] prep surface {rel} catches retired claim",
                          any(f.rule == "R9" and f.where == rel for f in found))
        h.assert_true("[R9] call transcript is skipped",
                      not any(f.where.endswith("screen-transcript.md") for f in found))

    # Deck mode (R13-R15, R9)
    def make_deck(td: Path, html: str, notes: str = "", imgs: dict | None = None) -> Path:
        d = td / "dossier" / "deck"
        (d / "assets").mkdir(parents=True)
        (d / "index.html").write_text(html, encoding="utf-8")
        if notes:
            (d / "notes.md").write_text(notes, encoding="utf-8")
        for name, data in (imgs or {}).items():
            (d / "assets" / name).write_bytes(data)
        return d

    def reg_root(td: Path, data: bytes) -> Path:
        a = td / "root" / "projects" / "clinic" / "assets"
        a.mkdir(parents=True)
        (a / "shot.png").write_bytes(data)
        (a / "SOURCES.md").write_text("| shot.png | captured from clinic scheduling board |\n", encoding="utf-8")
        return td / "root"

    real_png = b"\x89PNG real-clinic-capture"
    slide_gen = '<section class="slide" id="handoff"><p>Most nurses check the board before shift start.</p></section>'
    with tempfile.TemporaryDirectory() as td:
        t = Path(td)
        h.expect("R13", "unsourced generalization on a slide fails R13",
                 check_deck(make_deck(t / "a", f'<html><head><meta name="deck-round" content="panel"></head><body>{slide_gen}</body></html>'),
                            reg_root(t / "a", real_png)))
        slide_gen_src = slide_gen.replace('id="handoff"', 'id="handoff" data-source="F-NURSING-1"')
        h.refuse("R13", "data-source attribute silences R13",
                 check_deck(make_deck(t / "b", f'<html><head><meta name="deck-round" content="panel"></head><body>{slide_gen_src}</body></html>'),
                            reg_root(t / "b", real_png)))
        h.refuse("R13", "notes source: line silences R13",
                 check_deck(make_deck(t / "c", f'<html><head><meta name="deck-round" content="panel"></head><body>{slide_gen}</body></html>',
                                      "## handoff\n- source: unit observation log\n"),
                            reg_root(t / "c", real_png)))
        five = "".join(f'<section class="slide" id="s{i}"><p>Step</p></section>' for i in range(5))
        h.expect("R14", "5 slides in first-call round fails R14 cap (4)",
                 check_deck(make_deck(t / "d", f'<html><head><meta name="deck-round" content="first-call"></head><body>{five}</body></html>'),
                            reg_root(t / "d", real_png)))
        h.expect("R14", "deck without deck-round fails R14",
                 check_deck(make_deck(t / "e", f'<html><body>{five}</body></html>'),
                            reg_root(t / "e", real_png)))
        h.expect("R15", "unregistered image fails R15",
                 check_deck(make_deck(t / "f", '<html><head><meta name="deck-round" content="panel"></head><body><section class="slide" data-claims="none"><img src="assets/unreg.png"></section></body></html>',
                                      imgs={"unreg.png": b"pixels"}),
                            reg_root(t / "f", real_png)))
        h.refuse("R15", "byte-identical registered image passes R15",
                 check_deck(make_deck(t / "g", '<html><head><meta name="deck-round" content="panel"></head><body><section class="slide" data-claims="none"><img src="assets/copy.png"></section></body></html>',
                                      imgs={"copy.png": real_png}),
                            reg_root(t / "g", real_png)))
        f_r9 = check_deck(make_deck(t / "h", '<html><head><meta name="deck-round" content="panel"></head><body><section class="slide" data-source="log"><p>It balances the drawer by itself.</p></section></body></html>'),
                          reg_root(t / "h", real_png))
        h.assert_true("[R9] retired claim on deck slide is caught",
                      any(x.rule == "R9" and "example-retired-claim" in x.detail for x in f_r9))

    # R16: JD map with a sample 00-facts.md, 18-in-your-own-words.md, 12-application-answers.md
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "repo"
        (root / "knowledge-base").mkdir(parents=True)
        (root / "knowledge-base" / "00-facts.md").write_text(
            "- **F-EMP-1** Night charge nurse role.\n| F-N-CHARTS | 24 beds | unit | log | none |\n",
            encoding="utf-8",
        )
        (root / "knowledge-base" / "18-in-your-own-words.md").write_text(
            "## Choices\n| # | Setup | Choice | Not | Words | Source |\n|---|---|---|---|---|---|\n| C1 | a | b | c | d | e |\n",
            encoding="utf-8",
        )
        (root / "knowledge-base" / "12-application-answers.md").write_text(
            "## 1. Identity\n## 3. Work authorization\n",
            encoding="utf-8",
        )
        hdr = ("# JD map\n\n| # | Requirement | Type | Evidence | Fit | Their word | Surface |\n"
               "|---|---|---|---|---|---|---|\n")
        good_map = (
            hdr
            + "| R1 | Run night-shift triage | must | F-EMP-1, F-N-CHARTS | STRONG | triage | resume |\n"
            + "| R2 | Mentor junior nurses | preferred | KB18-C1 | ADJACENT | mentor | cover |\n"
            + "| R3 | Work authorization | hard-gate | KB-12 §3 | STRONG | authorized | form |\n"
            + "| R4 | Posting sponsors relocation | posting | posting: sources/jd.md | n/a | relocation | note |\n"
            + "| R5 | ICU ECMO certification | preferred | none | GAP | ECMO | none |\n\n"
            + "## Gap closers\n| Req | Missing | Work | Effort | Days | After |\n|---|---|---|---|---|---|\n"
            + "| R5 | ECMO | course | high | 90 | certified |\n"
        )

        def run_map(text: str | None, pdf_date: str | None = None, with_source: bool = True) -> list:
            d = Path(tempfile.mkdtemp(dir=td))
            if with_source:
                (d / "sources").mkdir()
                (d / "sources" / "jd.md").write_text("url: https://example.com/job\n\n- Run night-shift triage, 3 nights a "
                                                       "week, on a 24-bed unit\n", encoding="utf-8")
            if text is not None:
                (d / "jd-map.md").write_text(text, encoding="utf-8")
            if pdf_date:
                (d / "resume").mkdir()
                pdf = d / "resume" / "sample-resume.pdf"
                pdf.write_bytes(b"%PDF-1.4")
                from datetime import datetime
                ts = datetime.strptime(pdf_date + " 12:00", "%Y-%m-%d %H:%M").timestamp()
                os.utime(pdf, (ts, ts))
            out: list = []
            import forward_only
            with patch.object(forward_only, "built_on", lambda _d: "2026-12-25"):
                check_jd_map(d, out, root=root)
            return out

        h.refuse("R16", "valid jd-map with F-, KB18-C1, KB-12 §3, posting source and Gap closers passes",
                 run_map(good_map))
        h.expect("R16", "a gap row still empty after scaffold.py --gaps", run_map(
            good_map.replace("| R5 | ECMO | course | high | 90 | certified |", "| R5 |  |  |  |  |  |")))
        import forward_only as _fo
        with patch.object(_fo, "exempt", lambda _d, _g: True):
            _HISTORY_SKIPPED.clear()
            check_jd_map(Path(td), [], root=root)
            h.assert_true("[R16] a dossier older than the rule is named as not run", any(s.startswith("R16 ") for s in _HISTORY_SKIPPED))
            _HISTORY_SKIPPED.clear()
        bold = good_map.replace("# | Requirement | Type | Evidence | Fit", "# | **Requirement** | **Type** | `Evidence` | **Fit**")
        h.refuse("R16", "bold column names read the same as plain ones", run_map(bold))
        quoted = good_map.replace("| R1 | Run night-shift triage |", '| R1 | "Run **night-shift** triage, 3 nights ... on a 24-bed unit" |')
        h.refuse("R16", "a requirement quoted from the posting passes, markdown and an ellipsis aside", run_map(quoted))
        h.expect("R16", "a quoted requirement the posting never says", run_map(quoted.replace("24-bed", "40-bed")))
        h.expect("R16", "a map with no saved posting", run_map(good_map.replace("posting: sources/jd.md", "posting: jd-map.md"), with_source=False))
        h.expect("R16", "a header with a required column missing is named, never a crash",
                 run_map(good_map.replace("| Type |", "| Requirement type evidence |")))
        ad = Path(tempfile.mkdtemp(dir=td))
        (ad / "application.md").write_text(
            '# A\n\n## Draft answers\n\n1. "Why us?" \u2192 First answer here.\n   Its second line.\n'
            '2. "Notice period?" \u2192 [ask]\n3. "A story?" -> Third answer.\n\n### Sentence sources\n1. x \u2192 F-EMP-1\n',
            encoding="utf-8")
        got = [(w, m) for w, m, _ in sendable_blocks(ad)]
        h.assert_true("numbered draft answers in the template's shape are read as sendable text",
                      [m for _, m in got] == ["First answer here.\n   Its second line.", "Third answer."], f"got {got!r}")
        h.expect("R16", "unknown F- ID fails R16", run_map(good_map.replace("F-N-CHARTS", "F-MISSING")))
        h.expect("R16", "missing Gap closers row fails R16",
                 run_map(good_map.replace("| R5 | ECMO |", "| R9 | ECMO |")))
        h.expect("R16", "posting-only evidence on a must row fails R16",
                 run_map(good_map.replace("F-EMP-1, F-N-CHARTS", "posting: sources/jd.md")))
        h.expect("R16", "posting row with Fit != n/a fails R16",
                 run_map(good_map.replace("posting: sources/jd.md | n/a", "posting: sources/jd.md | STRONG")))
        h.expect("R16", "post-cutoff PDF without jd-map.md fails R16", run_map(None, pdf_date="2026-12-27"))
        h.refuse("R16", "pre-cutoff PDF without jd-map.md passes", run_map(None, pdf_date="2026-12-20"))


def main() -> int:
    if "--selftest" in sys.argv:
        return selftest()
    if "--deck" in sys.argv:
        i = sys.argv.index("--deck")
        deck = Path(sys.argv[i + 1]) if len(sys.argv) > i + 1 else None
        if not deck or not deck.is_dir():
            print("usage: verify_claims.py --deck <deck folder>")
            return 2
        found = check_deck(deck)
        print(f"verify_claims --deck: {deck}")
        print("  checked: R13 source slot, R14 slide cap and time box, R15 real screens, R9 retired claims")
        print("  NOT checked: videos and SVG, UI drawn in HTML/CSS, whether a sourced claim is true")
        if not found:
            print("PASS.")
            return 0
        print(f"FAIL: {len(found)} finding(s).\n")
        for f in found:
            print(f)
            print()
        return 1
    if len(sys.argv) < 2:
        print(__doc__); return 2

    folder = Path(sys.argv[1])
    if not folder.is_dir():
        print(f"Not a directory: {folder}"); return 2

    findings = check_dossier(folder)
    suppressed = list(_SUPPRESSED)          # snapshot: check_dossier clears it on entry
    srcs = load_sources(folder).names

    print(f"verify_claims: {folder.name}")
    print(f"  sources on disk: {len(srcs)} ({', '.join(srcs) if srcs else 'NONE'})\n")

    # The verdict travels with its scope. "Gate-green" must never be read as
    # "send-ready" on its own: the gate's blind spots must ride on the same line as its
    # verdict, derived from the rule registry in this file's own docstring so the list
    # cannot silently rot apart from the rules.
    rules = re.findall(r"^\s{2}(R\d+)\s+([A-Z-]+(?: [A-Z-]+)*?)(?=\s{2}|\s[^A-Z])", __doc__ or "", re.M)
    # Subtract the rules that were structurally PREVENTED from running. Listing a rule as
    # "checked" when R0 short-circuited before it is the gate lying about its own coverage:
    # the same defect the NOT-checked line exists to prevent, committed by the NOT-checked line.
    skipped = set(_RULES_SKIPPED)
    na = set(_RULES_NA)
    not_run = {m.group(1) for m in (re.match(r"(R\d+) .*: NOT RUN", s) for s in _HISTORY_SKIPPED) if m}
    checked = ", ".join(f"{rid} {label.strip().lower()}" for rid, label in rules
                        if rid not in skipped and rid not in na and rid not in not_run)
    # A dead dossier's résumé is exempted from the retired-claim registry. That exemption is
    # NAMED here rather than being silent, for the same reason the annotation suppressions
    # below are: a gate that turns part of itself off without saying so produces a PASS
    # nobody can size.
    hist = ("📕 " + " · ".join(_HISTORY_SKIPPED) + " · ") if _HISTORY_SKIPPED else ""
    not_checked = (hist + "unlinked semantic drift (one honesty review only) · quotations "
                   "inside cover-note.md vs sources (a documented R1/R2 hole) · live-site drift "
                   "(the manifest reads the in-repo deployed sources) · anything edited or "
                   "sent after this run")
    # Every block an annotation silenced, NAMED and COUNTED. A gate that turns itself
    # off without saying so is worse than no gate, because the PASS is trusted.
    if suppressed:
        def _short(w: str) -> str:
            """`referrals.md · <person> · <kind>`, trimmed to stay readable.

            The person heading contains ` · ` itself, so the file is the FIRST field and
            the kind is the LAST; everything between is the person. Naming the wrong
            field here would defeat the whole point: a NOT-checked line nobody can act on
            protects nobody.
            """
            parts = [p.strip() for p in w.split(" · ")]
            if len(parts) < 3:
                return w[:70]
            who = " · ".join(parts[1:-1])
            who = re.sub(r"^\s*\d+\s*[.)·\-\u2013\u2014]\s*", "", who)     # drop the ordinal
            who = re.split(r"[\u2014\u2013(;\"]", who)[0].strip()[:34]      # drop the title tail
            return f"{parts[0]} · {who or parts[1]} · {parts[-1]}"
        detail = " ; ".join(f"{_short(w)} [{m} silences {'+'.join(r)}]"
                            for w, m, r in suppressed[:6])
        if len(suppressed) > 6:
            detail += f" ; …and {len(suppressed) - 6} more"
        not_checked = (f"🔇 {len(suppressed)} block(s) partially silenced by an annotation: "
                       f"{detail}. Every OTHER rule still ran on them, including R3/R6/R10, "
                       f"the truth alarms. Read those blocks yourself for what their "
                       f"annotation covers. · " + not_checked)
    if na:
        na_labels = ", ".join(f"{rid} {label.strip().lower()}" for rid, label in rules if rid in na)
        not_checked = (f"{na_labels}: not applicable, this dossier has no referrals.md (outreach is "
                       f"built on demand by /outreach), so there is no message to read · " + not_checked)
    if skipped:
        skipped_labels = ", ".join(f"{rid} {label.strip().lower()}" for rid, label in rules
                                   if rid in skipped)
        not_checked = (f"🔴 {skipped_labels}: these NEVER RAN: R0 failed on structure and every "
                       f"rule below it reads the file that is missing. A green line above does not "
                       f"cover them. · " + not_checked)
    scope_line = f"  checked: {checked}\n  NOT checked: {not_checked}\n"

    if not findings:
        print("PASS. Every quotation traces to a stored source. Nothing unsourced is addressed to a real person.")
        print(scope_line)
        print("PASS is not send-ready by itself: the NOT-checked surfaces above are yours.")
        return 0

    print(f"FAIL: {len(findings)} finding(s). Nothing ships until these are zero.\n")
    print(scope_line)
    for f in findings:
        print(f); print()
    print("Fix by: quoting the person verbatim from a stored source, storing the source you")
    print("used, adding an `OPERATOR-VERIFY: <what you must confirm>` line to the section,")
    print("or deleting the sentence. Never by editing a source file.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
