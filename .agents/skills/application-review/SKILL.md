---
name: application-review
description: Review a tailored application at stage 6 of /wave or check a changed master résumé. Use for a full master review when the user requests one.
---

# Application review

Read `.claude/workflows/application-review.js` and `.claude/rules/application-protocol.md` §13.1 and §13.2. Use the workflow's briefs, finding schema and summary requirements. In Codex or Claude Code without the Workflow tool, carry out the following steps in order.

## Master résumé

1. Resolve the repository root, `resume/resume.html` and the master PDF. Use the supplied `resumePdf` or the single PDF in `resume/`. Ask which file to use if several fit.
2. For `mode: "master"`, compare the HTML with the version at the last commit of `resume/master-review.md`. Check changed lines against their sources. If there is no prior review, check the whole file as the first baseline. Run `python3 scripts/resume_gate.py <resumePdf>`.
3. For `mode: "master", full: true`, use the `common` brief and each of the three `MLENSES` briefs separately. Check the first impression, hiring-system readability and the evidence for every line. Use `python3 scripts/canon.py --list` for the current registry.
4. Write the dated result in `resume/master-review.md`, using `## Changed-lines check` for the default mode. Record `master sha256:` for the HTML actually reviewed. Bring required fixes to the user and keep optional observations in the record.

## Dossier

1. Resolve `repoRoot`, `company`, `role`, `dossier`, the posting, résumé HTML and PDF, and the cover files and `meta` where applicable. Check the recorded cover slot. A blank `knowledge-base/18-in-your-own-words.md` or missing reference letter in `knowledge-base/17-writing.md` is fine. Identify missing required material before starting.
2. Give one read-only reviewer `COMMON` and `HONESTY.brief`. Use `.claude/agents/dossier-reviewer.md` for the role. Run `python3 scripts/writer_packet.py applications/<slug> --mode review` and read all parts together. Check the master diff, tailoring trace, source files and rendered text. Run `python3 scripts/fill_ready.py resume-current applications/<slug>`, `python3 scripts/verify_claims.py applications/<slug>` and `python3 scripts/resume_gate.py applications/<slug>`.
3. Return `FINDING_SCHEMA` JSON once. Give each finding and reach item a `surface` of `prose`, `resume` or `structure` and an exact location. Preserve the evidence and proposed wording. If collaboration agents are unavailable, perform the read-only review yourself and finish the findings before editing.
4. Apply §13.1 using `.claude/agents/writer.md` for the combined prose corrections and `.claude/agents/dossier-writer.md` for résumé and structure corrections. In a single-agent session, carry out those roles in that order. Update the sources, render changed files and run `python3 scripts/fill_ready.py gates applications/<slug> --writing` during the work.
5. Put the dated `## §13.1 review` entry at the top of `resume/review-passes.md` in the dossier. Use the configured local time, include `Open for you` and record `résumé sha256:` for the reviewed HTML. Check the actual fixes in the rendered files and require exit 0 from `python3 scripts/fill_ready.py gates applications/<slug>`. Return the findings, corrections, open decisions and gate output to the caller.
