# Résumé: source of truth and how to rebuild it

**Source:** `resume.html` (this folder). Content comes from `knowledge-base/00-facts.md`.

**Every locked fact (the employment list, the banned strings, the canonical numbers, and optional
locked lines) lives in ONE place: `## 9. Machine block` (`resume-employment` and `canonical-facts`
blocks) in `knowledge-base/00-facts.md`.** `scripts/resume_gate.py` parses both blocks and grades
every résumé against them, so changing a fact there re-checks every résumé automatically. Never
restate those values anywhere else; point here.

## Rebuild

```
python3 -m pip install weasyprint
weasyprint resume.html your_name_resume.pdf
```

Fonts: Inter (this folder's `fonts/`), referenced by a **relative** path in the HTML. This is
what makes the same file render correctly on any machine, unlike an absolute path. A4, 1 page,
ATS-safe single column.

## 🔴 ONE PAGE, AND THE WHOLE PAGE

**The bar, and it is mechanical:** `python3 scripts/resume_gate.py` exits 0. Its exit codes:
0 passes, 1 is a hard failure, 2 means no résumé was found, and 3 is an OPEN ITEM (rule 2 below)
that waits on your decision.

1. **Exactly one page.** Two is a hard fail.
2. **Fill ≥ 88% of the page height.** Empty space on a one-page résumé isn't restraint, it's
   unused evidence. **A near-miss is an ADVISORY, not a fail:** a fill within a few points of the
   floor (`FILL_ADVISORY_MARGIN` in the script) on an otherwise complete, one-page résumé that
   carries every employer is reported without failing. Closing that last line (one more real
   bullet, or a layout tweak) is your content call, not the gate's. Without this, an honest master
   résumé that runs one line short reads red, and every batch stops to ask about a cosmetic gap.
   **Further below the floor is an OPEN ITEM (exit 3), not a failure.** A real résumé can be short
   because the history behind it is short, and padding it with anything untrue is never the fix.
   The gate names three honest options: add real material you left out, adjust the layout within
   readable limits, or record your decision in the ```canonical-facts``` block of
   `knowledge-base/00-facts.md` §9 as `accept: short-page | <lowest fill % you accept> | <why>`.
   With that line, a page at or above your number passes with an advisory; a copy that falls below
   it (a tailored variant that lost content) is an open item again. Large emptiness that comes from
   a cut job is still a hard fail, through rule 3.
3. **Every employment entry and exact title is on the page**: every employer in the
   ```resume-employment``` block of `knowledge-base/00-facts.md` §9, each beside its own start date
   with its exact printed title (no added seniority prefix), and the current one beside a still-open
   date range rather than demoted to a project credit. The required set is read from `00-facts.md`
   at run time, so a job change updates the gate with no code edit. **Several titles at one
   employer** are one entry: one heading, one `.role` row per title (the shape is in a comment
   inside `resume.html`). The gate reads the rows under that heading, so the earliest title's start
   date must be on the page, and for a current employer so must the open date range.

**Why rule 3 is in a page-fill gate.** The two defects travel together. The classic shape: a
tailored variant fills about two thirds of the page AND has dropped the current employer (or kept it
only as a line under Selected Projects), so its Experience section ends years ago and the reader
sees someone who has not worked since. The blank third of the page is the visible symptom; the cut
employer is the defect. Rule 3 catches the omission directly, whatever the fill.

**When tailoring, cut nothing structural.** Tailoring is emphasis and ordering. If a variant ends
up shorter than the canonical page, that's not tailoring, it's loss.

## A tailored résumé is derived, never written fresh

**Copy `resume/resume.html`, apply the tailoring delta recorded in `tailoring.md`, and render.**

```
cp resume/resume.html applications/<dossier>/resume/resume.html
mkdir -p applications/<dossier>/resume/fonts && cp resume/fonts/* applications/<dossier>/resume/fonts/
#   apply ONLY the changes recorded in that dossier's resume/tailoring.md
weasyprint applications/<dossier>/resume/resume.html applications/<dossier>/resume/<name>.pdf
python3 scripts/resume_gate.py applications/<dossier>      # exit 0, or 3 for an open item you decide
```

**What may change in a tailored copy (traced by `scripts/resume_gate.py`):**
- Bullet order within each role.
- Bullet or project wording, using the posting's own nouns for work you genuinely did.
- Swapping a bullet or project for another real fact from `knowledge-base/00-facts.md` (or
  `04-experience-detail.md`).
- Choosing and ordering skills from `00-facts.md` `F-SKILLS` / `F-TOOLS` (items not on the master
  Skills lines only when the dossier's `jd-*.md` names them).

**What never changes:** header, title line, contact line, employer headings, role titles and dates,
Education, Certifications, section order, page count (1), and any line you freeze with
`locked-line: <label> | <exact string>` in `knowledge-base/00-facts.md` §9. No role may lose all
of its bullets; dropping a bullet requires a card-rule record in `tailoring.md`.

**Record every changed line** in `<dossier>/resume/tailoring.md` under `## Changed lines`:

| # | Section | Master line (or "new") | Dossier line | JD row | Source (F- IDs or repo path) |
|---|---|---|---|---|---|

`scripts/resume_gate.py` verifies every `F-` ID exists in `00-facts.md`, every path lives under
`knowledge-base/` or `projects/`, and every number in a changed line appears in a cited `F-` row.
A résumé edit after the review does not need a new review: once `resume_gate.py` and
`verify_claims.py` pass, re-stamp with `python3 scripts/fill_ready.py restamp <dossier>`.

**Optional style switches** in `scripts/config.py`: `RESUME_ALLOW_FIRST_PERSON` (default `True`;
set `False` to require verb-first bullets with no "I", "we", or "my") and `RESUME_ALLOW_TAGLINE`
(default `True`; set `False` to forbid a tagline line between your title and contact line).

Copying the whole file (and its fonts) and applying only recorded changes is what keeps every
résumé variant honest and complete. An agent that opens a blank file and authors a résumé fresh for
each target loses content that copying never would. Run `python3 scripts/resume_gate.py` across
every résumé PDF in the repo after a batch, not just the one you touched.

## A line ruled not yours never comes back

When a résumé line is corrected because the work, the number or the authorship was not yours, it
goes into the `never:` list of the ```canonical-facts``` block in `knowledge-base/00-facts.md` §9
(and, if it can show up in other copy, the retired-claim registry in `scripts/canon.py`) in the same
change. It is never offered back "for a tailoring where it would help". A note here that says
"add it back for X" is a stale rule waiting to ship the claim again.
