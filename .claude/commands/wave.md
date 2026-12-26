---
description: "Find jobs, build application files and fill forms with /wave [N]. Run one stage with crawl, map, letter or fill. Use prep for an interview and master-review for the master résumé."
---

# /wave

The agent finds jobs, prepares a folder for each application and fills the forms. You review and submit. The main chat coordinates the work and talks to you. Give feed scans, diagnosis and screenshot triage to one `dossier-worker` with a reply of at most 20 lines.

## Modes

- `/wave` or `/wave N` runs the full pipeline for up to five jobs by default, or the number you give.
- `/wave crawl` runs stage 1.
- `/wave map <dossier>` runs stage 4b.
- `/wave letter <dossier>` runs stage 5b.
- `/wave fill <url> [dossier]` runs stage 7. Match the URL to an existing dossier first. If none exists, build the files it needs through stages 3 to 6.
- `/wave prep <dossier>` prepares for a booked interview.
- `/wave master-review` checks changes to the master résumé. Use `/wave master-review full` only on an explicit request for a full review.

A dossier is the job's folder under `applications/`. In commands, replace `<dossier>` with `applications/<slug>` and `<slug>` with the folder name alone. Run scripts from the repo root.

A wave leaves people research, `referrals.md` and messages to `/outreach`. Interview prep runs on demand.

## The pipeline

### 0. Resume point

**0a. Check setup first.** Run `python3 scripts/doctor.py` and read the knowledge-base results. Check `knowledge-base/00-facts.md`, `knowledge-base/02-work-authorization.md` and `knowledge-base/12-application-answers.md` for missing files or template blanks. Ignore examples and comments. Look for the user's actual identity and contact details, work history and the entries under `## 9. Machine block` in the facts sheet, current work status and the standing answers in sections 1 and 3 of the answer bank.

If a required file is missing or still a blank template, stop before discovery. Name the missing information and offer to start `/setup` now. If the doctor finds earlier records, offer to move the facts into the current sheet. Leave optional questions for the relevant stage.

**0b. Resume.** Claude Code loads `.claude/rules/application-protocol.md` on application paths. Codex reads it in full before starting and reads `.claude/rules/records-format.md` before writing records. Follow `CLAUDE.md` sections 0.1 and 0.2 in every brief.

Read `ops/HANDOFF.md` and `ops/STATE.md` where present. Reconcile `pipeline/sent-ledger.md` with `pipeline/tracker.html` and tally current statuses. On a first run, say which records are absent and continue. Use the handoff for context. Run `python3 scripts/records_check.py` and `python3 scripts/adr_debt.py`. Report findings and put maintenance work in `ops/DEBT.md`.

### 1. CRAWL

Run discovery and the crawl once per full wave and on `/wave crawl`. Search for jobs anywhere the user wants to work. The crawler reads supported public boards and enabled feeds. The agent finds postings on other sites and brings them into the same shortlist.

Use the titles and locations in `pipeline/job-crawler/filters.yaml`. The board list in `pipeline/job-crawler/boards.yaml` grows with discovery. `pipeline/job-crawler/sources.yaml` controls the public feeds. Use free public sources by default.

1. **Sweep for boards.** Tell the user the first sweep can take several runs because it reads the Common Crawl index. Start it in the background if possible and use the time for web search.

   ```sh
   python3 pipeline/job-crawler/discover.py --sweep
   ```

   The sweep checks boards for live matches and adds verified boards. Its default three-minute budget includes the index harvest. Later sweeps resume where it stopped. If the index is slow or unavailable, report what the sweep found and continue.

2. **Search the web every time.** Find employers hiring for the user's titles in their preferred locations or remotely. Run the queries printed here and search each employer's careers page.

   ```sh
   python3 pipeline/job-crawler/discover.py --queries
   ```

   Include local employers, public agencies, trade associations and specialist job boards where relevant. Collect job and careers URLs. Feed them in one per line, including links the user supplied.

   ```sh
   printf '%s\n' '<url>' '<url>' | python3 pipeline/job-crawler/discover.py --urls -
   ```

   Discovery checks and deduplicates supported boards. Workday, Eightfold, Oracle Recruiting Cloud and Phenom need the URL route. For a site the crawler cannot read, check the live posting yourself.

3. **Check companies by name.** Include employers from the search and any the user named.

   ```sh
   python3 pipeline/job-crawler/discover.py --company "<company>" "<another company>"
   ```

   A missed board name calls for a search of the employer's own site. Keep the live jobs you find there.

4. **Crawl after discovery.**

   ```sh
   python3 pipeline/job-crawler/crawl.py --write
   ```

   The default lookback is 72 hours. For a wider search use `--hours 168` for a week or `--hours 2160` for 90 days. Use `--company "<company>"` for one employer or `--max-minutes N` to limit the run. Read the actual results and any warnings about incomplete boards.

5. **Add web leads.** Compare the live search results with the crawl, tracker and sent records. For each new posting the crawler missed, add an APPLICATIONS row in the shape in `.claude/rules/records-format.md` section 1. Use `status:"lead"`, `source:"web search"` and the actual `jd:` and `apply:` URLs. Keep stated pay, location and dates. Use the record format's unknown markers where needed. A school district, hospital, contractor or other employer with its own form gets the same fill in stage 7.

Report the strongest matches in score order with company, role, location, posting date and link. Read the source names, counts, skipped sources, errors, feed update and tracker additions from this run's JSON. Give the discovery additions and web leads separately. Name failed boards and offer to correct their identifiers. If the results are thin, check the title filters, the search window and the employers' own pages. Distinguish a failed fetch from a successful search with zero matches.

Tell the user they can name any company or board and the agent will look for its postings. Follow `CLAUDE.md` §10 for the feed and tracker.

### 2. Rank and pick N

Use the tracker and feed together. Apply `.claude/rules/application-protocol.md` §13.4 in order. Look for a credible route to the hiring team, fit to the job description, freshness, live availability, work eligibility and location, then pay. Use the user's recorded constraints. Check for duplicates across the tracker, dossiers and sent ledger.

Check each shortlisted posting, including older leads missing from the latest crawl.

```sh
python3 pipeline/job-crawler/liveness.py --url "<url>"
```

Use one `dossier-worker` for ranking and all uncertain verdicts. Check the employer's page directly when the script is uncertain. Replace a confirmed dead listing with the next live one.

Save the candidate job descriptions as text files and check them together.

```sh
python3 scripts/seniority_gate.py --jds <file1> <file2>
```

Read each result. A `DROP` pauses that target for the decision in 7.0b. A `REVIEW` needs the user's call there too. For `NOT CHECKED`, name the cause and check the requirement against the record. Keep the other targets moving.

Name the selected jobs and give one reason for each. `/wave` authorizes the work through filling. Pause only the target that needs a decision under the protocol.

### Steps 3-6 run as ONE workflow

With the Workflow tool, run `dossier-build` from `.claude/workflows/dossier-build.js`. Pass the actual repo root as `repoRoot` and a `targets` list. For each target supply `company`, `role`, `slug`, `url`, `apply`, `ats`, `location`, `meta` and relevant `notes`. The required `meta` is the posting's `Company · Role · Location` for the cover header. Use the stated location or remote designation. Resolve missing details from the live posting before starting.

The workflow runs the build, map and résumé, story choice, prose and `application-review` in order. Use at most five builds and three writing jobs at once. Keep each helper's writes inside its dossier. A `DROP` returned by the workflow goes to 7.0b before work resumes on that job.

**Codex or Claude Code without Workflow:** carry out stages 3, 4, 4b, 5a, story choice, 5b and 6 by hand in that order. Use the named agent instructions for each role. If agents are unavailable, perform each role in turn, keeping the reviewer read-only and routing corrections to the appropriate writer. Use the same checks and records. For a standalone stage, start at its named step and check its inputs first.

After each completed review, run the final gates in stage 6 and sync that dossier. Retry a failed stage only for the affected target. Follow `CLAUDE.md` §10 for each milestone, then start stage 7.

### 3. Verify and save the posting

The `dossier-worker` runs `python3 scripts/fill_ready.py master` and reports any optional master-review note. Use `applications/TEMPLATE-company-role/` for the folder structure. Start the status and single next action in the dossier's `README.md`.

Fetch the live public posting. Save its full text in `jd-<slug>.md` and keep the source under `sources/` with `url:`, `fetched:` and `method:` headers. Use the user's configured local time. Save the raw public response, including JSON where available. Check every attached image for requirements and instructions.

For HTML, fetch the page with `curl` and extract the posting text with `textutil` where available. On other systems use Python's HTML parser or `pandoc`. For a page built from JSON, extract the posting field and record its name. Compare the result with the rendered page, including lists and image text. Keep the wording as published. A search summary is insufficient.

Check the application link, job ID and current opening. If the job closed or changed materially, record what changed and move to the next ranked target. For an existing dossier, run `python3 scripts/throughput.py` and check any stale résumé or outbound text it names.

Capture the live form where accessible. In `application.md` use `## Form fields (captured <date>)` with numbered fields, exact labels, help text, options, required status and limits. Record the applicable value in this format.

```text
Cover slot: <upload | attachment | text | none | unknown> (field <N>)
```

Use the field number where there is a slot. Check the actual purpose of an attachment field. A work sample or a file answering a specific question has its own purpose. Record an inaccessible step as unknown and revisit it in stage 7.

Run the seniority check in 7.0b and the scan in 7.2b. Then run:

```sh
python3 scripts/tracker_sync.py --dossier <slug> --write
```

### 4. Research

One `dossier-worker` per target checks what the employer does, what the team needs and any eligibility question relevant to the user's recorded constraints. Give the worker `CLAUDE.md` sections 0.1 and 0.2 and the dossier path.

Save the public evidence in `sources/`. Open `company-research.md` with this line, using the employer's own words about its service, work or offering.

```text
What they make: "<quote>" (sources/<file>)
```

Complete the research items in `pre-send-check.md` from the evidence actually checked. Revisit the items that depend on finished copy after drafting. Run `python3 scripts/scaffold.py <dossier>` to create missing map and tailoring files. Update `README.md` with the next action.

### 4b. MAP

The `dossier-writer` runs `python3 scripts/writer_packet.py <dossier> --mode write` and reads every part together. Read the full posting, `company-research.md`, the relevant entries in `knowledge-base/00-facts.md`, `knowledge-base/15-interview-story-bank.md`, `knowledge-base/18-in-your-own-words.md` and any relevant work records. Use `knowledge-base/12-application-answers.md` section 1 for location and relocation.

Write `jd-map.md` in this shape. Replace the sample rows with the actual requirements and follow the truth dial in `.claude/rules/application-protocol.md` §13.2.

```markdown
# JD map - <Company> · <Role> (from jd-<slug>.md, YYYY-MM-DD)
Product lens: <what they make and the surface this role touches, one line> (company-research.md)

| # | Requirement (verbatim JD line) | Type | Evidence (00-facts ID, KB18- item, work sample path, repo artifact) | Fit | Their word (only where true) | How each surface uses it |
|---|---|---|---|---|---|---|
| R1 | "<exact line>" | must / preferred / hard-gate | <F- ID, KB18- item or path> | STRONG / ADJACENT / GAP | <the posting's noun for it> | résumé: <leading bullet>, form: <field>, sample: <if relevant>, short message: <if the route needs one> |
| R2 | "<location requirement>" | hard-gate | KB-12 §1 | <fit from the recorded answer> | <if true> | form: <field> |
| R3 | "<fact about the opening>" | posting | posting: sources/<file> | n/a | none | form: <field if asked> |

Route: <how this application goes in (form at <url> / email to <address> / portal note, and whether the cover note is the email body or an attachment)>.

## Lead work, in order, for this company
1. <work> - why it fits this team (a card per §13.2)

## Dial (application-protocol.md §13.2)
- GREEN reframes used: <one line each>
- AMBER for you: | line it would say | what is true | who could check | what happens when they do |

## Gap closers - you decide (never a claim until done)
| Req | What is missing | Smallest real work that makes it true | Effort | Days | What you could truthfully say after |
|---|---|---|---|---|---|
```

Give each distinct requirement a stable row ID. Quote the posting exactly. Use `posting` for facts about the employer or opening, such as team size or pay. For an applicant requirement, cite the closest real evidence and distinguish direct experience, adjacent work and a gap. Use the actual standing answer for a hard gate. Leave a gap out of outbound claims.

Choose the lead work for the résumé and form here. Pick the cover story in stage 5b. Run `python3 scripts/scaffold.py <dossier> --gaps` and complete the missing rows with realistic work the user could choose to do. Run `python3 scripts/verify_claims.py <dossier>`. At this point it may still name the template résumé and unchecked pre-send items; those clear in stages 5 and 6. Fix every finding in `jd-map.md` now.

When a map changes, check each affected file against it. Update the file or add a dated `re-checked against jd-map.md` line where the content still fits. Report any stale items from `python3 scripts/throughput.py`.

### 5. Tailor

#### 5a. Résumé

The `dossier-writer` copies `resume/resume.html` and its fonts into the dossier's `resume/`. Follow `resume/README.md` for the permitted changes. Use the map to order bullets, choose relevant skills and bring forward real work. Use the posting's terms where they accurately describe the work.

Record the choices in `resume/tailoring.md` under `**Cards IN:**`, `**Cards OUT:**` and `## Changed lines`.

```markdown
| # | Section | Master line (or "new") | Dossier line (exact text as on the résumé) | JD row (R#) | Source (F- IDs or a repo path) |
|---|---|---|---|---|---|
```

Render the PDF with WeasyPrint using the master PDF's basename. Check the page and run:

```sh
python3 scripts/resume_gate.py <dossier>
python3 scripts/verify_claims.py <dossier>
```

Resolve failures and carry any page-length decision to the user.

#### 5b. Prose

**Choose the story first.** For each target, finish the line `To call you, this team has to believe you can ___`. Use the posting's must rows and the strongest relevant evidence. Before choosing, run:

```sh
python3 scripts/writer_packet.py --told <dossier>
```

Open the letters and answers in every other dossier it names for the employer or agency. Check the current dossier and other targets in this batch too. Resolve any `NOT CHECKED` result before treating the history as complete. Give the writer a short list of the moments, choices and opinions already used, without the old wording. Pick a different story for the same employer or agency. Record the selected `F-` or `KB18-` ID, or `none` if there is no supported story. For a standalone letter, do this step before drafting.

The `writer` runs `python3 scripts/writer_packet.py <dossier> --mode prose` and reads every part together. Use the packet's role facts, the chosen evidence and `knowledge-base/17-writing.md`. The user's own typed answers in `knowledge-base/18-in-your-own-words.md` guide the writing. Give the writer the exact live question and any limits.

- In `application.md`, keep the exact questions and their answers under `## Draft answers`. Number each item to match the form and put the answer after `→`. Add `### Sentence sources` with the evidence for each sentence.
- Write a route-required message in `cover-letter/short-message.md`.
- Use the cover slot and the route to decide whether the application can carry a cover. For `none`, skip the cover. Otherwise write it, for `unknown` too, and check the live form again in stage 7. Put the body between the first two `---` lines in `cover-letter/cover-note.md` and add `# Sentence sources` after the closing line.
- For an additional-notes box, use the short note in `knowledge-base/12-application-answers.md` section 5.6. For a why-us file field, write the answer to that field and render it separately.

Use the posting's actual header and the numbered answer where applicable.

```sh
python3 scripts/render_cover.py <dossier> --meta "<Company> · <Role> · <Location>"
python3 scripts/render_cover.py <dossier> --meta "<Company> · <Role> · <Location>" --answer <N>
```

Inspect each rendered page and use the output filename the script prints. The writer runs `python3 scripts/fill_ready.py gates <dossier> --writing` once and addresses named findings. The full check in stage 6 includes the cover PDF.

### 6. Review and gates

Use `application-review` with `repoRoot`, `company`, `role`, `dossier`, `meta` and `apply`. The build workflow already invokes it. For a standalone review use `.claude/workflows/application-review.js`. Follow `.claude/rules/application-protocol.md` §13.1.

Without Workflow, do the following in order.

1. The `dossier-reviewer` runs `python3 scripts/writer_packet.py <dossier> --mode review` and reads every part. Check the claims, the limits on what the user can say, the changed résumé lines against the master and the tailoring record, and the dossier structure. Run `python3 scripts/fill_ready.py resume-current <dossier>`, `python3 scripts/resume_gate.py <dossier>` and `python3 scripts/verify_claims.py <dossier>`. Return findings by location and surface, including any claim that stretches the evidence.
2. Give the `writer` all prose findings and stretches together for one correction pass. Fix or cut the named text, keep any unapproved stretch out, update `Sentence sources` and render changed PDFs. Preserve the exact cuts for the user's decision.
3. The `dossier-writer` applies résumé, map and structure findings. Render any changed résumé. At the top of `resume/review-passes.md` record `## §13.1 review (<local stamp>, honesty review)`, the `résumé sha256:` value and `Open for you` with unresolved items and cuts. Use the local stamp from `scripts/config.py`. Run the writing gates after the fixes.

For a later résumé edit, render it and run `python3 scripts/fill_ready.py restamp <dossier>`. The script checks the résumé and claims before replacing the stamp.

Complete `pre-send-check.md` from the checks actually performed. Run:

```sh
python3 scripts/fill_ready.py gates <dossier>
python3 scripts/tracker_sync.py --dossier <slug> --write
```

Require a clean gate result before release. Read the individual results, including `REVIEW` and `NOT CHECKED`. Carry the exact `verify_claims` `NOT checked:` line to handover. Explain any refusal and offer to fix the cause. Record script defects in `ops/DEBT.md`.

### 7. FILL THE FORMS

Before the first fill, send **one message** grouped by job. Include the items under `Open for you`, questions in `README.md`, fields awaiting the user and the exact sentences cut pending approval. Give the full path or link of each item to review. Check the standing answers and recorded decisions first. Resolve covered items from their source and ask only about unresolved ones.

Continue with everything the user has authorized. When the user answers, record the decision in the dossier and update the relevant standing answer or preference in the same turn. Route approved prose changes to the `writer`.

Give each form to a `form-filler` with its dossier path, items 0 through 6 below and `.claude/rules/application-protocol.md` §14. Fill one form at a time, including all forms that require sign-in. The helper returns the live read-back, remaining fields and exact cause of any block. The main chat independently checks work authorization before handover. A direct fill follows the same procedure.

#### 7.0. Browser check

First run `python3 scripts/doctor.py --fill` to check the configuration. Then inspect the session's actual tool list and use the browser to inspect its open pages before asking the user about it. A working browser tool takes precedence over a missing configuration entry.

Use the first available tool in this order. Start with the separate Chrome profile from `chrome-devtools-mcp`, then Playwright MCP, Claude in Chrome in a window the user chose, the app's browser or another available browser tool. Follow `CLAUDE.md` §0.2.

If the session has no browser tool, give the user the steps under `If your tool list has no browser tool` in the doctor's output.

1. Install Node.js 20.19+ or 22.12+ and Google Chrome. Open a new terminal.
2. In Claude Code, start in the repo folder and approve `chrome-devtools`. Use `/mcp` to enable it if disabled. If approval was declined earlier, quit, run `claude mcp reset-project-choices`, start Claude Code again and approve the server.
3. In Codex, trust the project folder so `.codex/config.toml` loads, or add the server with `codex mcp add chrome-devtools -- npx -y chrome-devtools-mcp@1.10.1 --no-usage-statistics`.
4. Restart the session and check again. The first download needs internet access.

Pause at the browser step until the tool is available. Resume the agent's fill after restart.

#### 7.0b. Seniority decision

Run `python3 scripts/seniority_gate.py <dossier>` against the live posting. Use `YOUR_YEARS_OF_EXPERIENCE` from `scripts/config.py`.

- **DROP** means pause this job. Show the exact requirement and the user's years on one line and ask whether to skip it. Only a yes authorizes `passed` in the tracker. Record the reason and offer the next ranked job. On no, write `Seniority: KEPT YYYY-MM-DD (you said fill it)` in the dossier's `README.md` using the local date and proceed with the fill. If the decision came before the dossier existed, carry it into the README when creating the folder.
- **REVIEW** means show the wording and the user's years and proceed on the user's confirmation.
- **NOT CHECKED** means report the cause. Check for missing experience settings, an unreadable config or a missing or empty posting. Offer to fix the issue and run the check again. If the setting is intentionally unset, read the posting against the recorded experience and surface any unresolved requirement.

#### 7.0c. Check for an earlier submission

Read the tracker, dossier and open tabs before opening a form. A submitted record, including `## SUBMITTED` in `application.md`, ends the fill for that job. Reuse the existing tab for a correction. If a previously filled tab disappeared, ask whether the user submitted before reopening or refilling it.

For a repeat-application limit, use the printed rule and recorded dates to calculate the next eligible date. Put `BLOCKED until <date>` or `LIMIT CLEARED <date>` in the tracker row's `next` field. If the site gives no duration, record the refusal and date and say the duration is unknown.

#### 7.1. Pre-fill check

Save the current `list_pages` output from the automation browser as a text file. Use its path in:

```sh
python3 scripts/fill_ready.py pre <dossier> --tabs-file <tabs.txt>
```

For an existing form, include `--dom <readback.json>` with the current read-back. Without a tab list the script reports that it skipped that check. If the browser has no open pages, record that observation.

Read the findings before proceeding. Resolve missing or stale files, a pending blocking decision, duplicate submissions or a wrong job. Offer to fix each recoverable cause and rerun the check. A missing or stale master review is an optional note.

#### 7.2. Check claims

Run `python3 scripts/verify_claims.py <dossier>` and resolve findings before typing.

#### 7.2b. Scan the posting and live page

Run `python3 scripts/injection_scan.py "applications/<slug>/jd-*.md"` and pass each live accessibility snapshot to `python3 scripts/injection_scan.py` on standard input. Follow §14 for page text. Show any flagged line to the user and use only verified answers and dossier text.

#### 7.3. Open the actual form

Use `scripts/ats_routing.json` for known field behavior. Try every public form through the automation browser. Inspect the page and its terms before acting. For a permitted sign-in, let the user handle account creation, credentials and login in the isolated window. Resume the fill when the form is available.

A paste kit requires a specific live obstacle under §14, such as a CAPTCHA wall, a login the user declines, terms barring automation or an actual verification failure. Fill and verify everything accessible first. For a prohibited route, use only permitted sources. A system name alone gives no reason to skip a fill.

Have the `writer` put the kit in `application.md` under `## Paste kit` or the system-specific heading in the routing file. Include the direct form URL on its own line, labels and exact values in order, full text and absolute paths to the files. Identify any unresolved fields. Give the user the link, kit and exact reason.

#### 7.4. Fill every reachable step

Take a fresh snapshot after each navigation or re-render. Map the printed fields to the answer bank and current dossier. Check every step of an account-prefilled form, including saved contact details, dates, choices, work history and uploads. Correct stale values and verify the changes.

Fill every field you can through the last reachable step. Leave unknown and user-only fields blank and list them by label. If a required blank prevents advancing, finish every other accessible field and name the step that stopped you. Stop before submission. Never click Submit or press Enter to advance.

- Use `knowledge-base/12-application-answers.md` sections 1, 1b and 2 for identity, education, location, work history and links. Match each work entry to the résumé. Run `python3 scripts/fill_ready.py bullets <dossier>` and use the corresponding role's bullets verbatim.
- Apply sections 3 and 4 to the exact work-authorization and compensation questions. Use sections 5a through 5d for consents, self-identification, screening, follow-ups and agreements. Check whether the preceding answer makes each follow-up applicable. Use section 6 for fields reserved for the user.
- Show the user any printed statement about AI use verbatim, with its field and choices. Check it against the actual work done. Make an attestation only if it is true and authorized. Leave a personal declaration or unresolved statement blank and list it.
- For a question about trying the employer's offering, inspect its public pages while logged out. Save the observed facts in `sources/` and give the writer the reference. Distinguish what the agent observed from what the user personally did.
- Use section 5.6 for additional notes. For a new or materially changed free-text question or missed cover slot, record the exact label, help text, options and limit in `.claude/tmp/new-questions.md` under the dossier and tab. Continue with the other fields. Send the new items to the stage 5b `writer`, update the dossier and transcribe the approved text word for word. Recheck the cover slot and render any newly required file.
- Clear and click text fields, then type with `type_text` or the browser's keyboard action. For a combobox, click, type and select the matching option. Check dates for appended digits. Verify the selected state of radios, checkboxes and buttons. Recheck values after edits elsewhere on the page.

#### 7.5. Attach files

Upload the current tailored résumé to its field. Use the cover PDF for a confirmed cover upload or attachment, or the exact body for a cover text box. For a work-sample upload use the relevant file recorded in `knowledge-base/12-application-answers.md` section 2. For a why-us file use the PDF rendered with `--answer <N>` for that field.

Use `upload_file` on the control that opens the chooser. Verify the selected filename and byte size. Replace an earlier upload after any rebuild.

#### 7.6. Read back the form

Read `scripts/form_blanks.js` and pass its whole text as the `function` argument to `evaluate_script` on each open application tab. Save the returned JSON in `.claude/tmp/forms/<tab>.json`. Keep the tab identity and add the matching `dossier` path to the JSON object for the batch report.

Inspect the browser's current field values, blanks, files and `mismatched` entries. Fix values that reverted and read the changed fields again. When the form sits inside a frame, open the frame's own address (`frameUrls` in the read-back) in its own tab, fill it there and read it there. Where a field comes back `unlabelled`, read its question on the page and write the exact words into its `label` in the saved JSON. Do the same when `handover` says an answer was read under a heading or a note. When a contact field belongs to someone else (a reference, an employer, an emergency contact), write whose it is into its `label` ("Reference phone") and leave the page alone. If a frame has no address of its own, inspect the accessibility tree and state exactly what could be checked. On a multi-step form, verify each step while it is visible and compare the final review page with the earlier steps.

The main chat reads each work-authorization question and selected value itself. Compare the exact wording with `knowledge-base/12-application-answers.md` section 3. Leave an unresolved value blank and name it for the user.

#### 7.7. Hand over

Get a fresh `list_pages` result. Run:

```sh
python3 scripts/fill_ready.py tabs --file <tabs.txt>
```

The script labels tabs. Use the browser's `close_page` action for confirmed `SUBMITTED` and `CLOSED` tabs. Mention any different role already submitted at the same employer. Check a missing tab under 7.0c.

Clear the previous read-back files from `.claude/tmp/forms/` before the final pass so closed tabs cannot enter the count. Preserve any unresolved questions in the dossier. Repeat item 6 across the open forms immediately before handover. Give the time of that pass in the user's configured zone.

Compare every answer with the question and help text the form actually prints. Route a wrong answer to the writer for correction. Run the handover check separately for each tab with its own dossier.

```sh
python3 scripts/fill_ready.py handover .claude/tmp/forms/<tab>.json --dossier <dossier>
python3 scripts/fill_ready.py report --requested N .claude/tmp/forms
```

Use the requested form count for `N` and include only this batch's read-backs. With none it prints `NOT CHECKED` and counts 0. Quote its count exactly. Require a successful handover check for each form described as ready. Explain any block or unchecked item, including a user-only blank. Keep incomplete forms available for review.

Send one message with the links, the remaining fields and reasons per form, any AI-use statement, any paste kit and the exact `NOT checked` lines from the gates. Leave the browser open for the user to review and submit.

#### 7.8. Record the user's submission

On confirmation, update the tracker to `applied` with the supported date. Update the status and next action in the dossier's `README.md`. In `application.md` record `## SUBMITTED <when>`, the exact answers as filled and any change of route using §14.0 and `.claude/rules/records-format.md` section 6. Add the sent-ledger row and activity entry in the same turn. Check the open tabs again as in 7.7.

### PREP

Run `/wave prep <dossier>` for a booked screen or interview. Start with the posting and what the interviewer asked for in the invitation, thread or call notes. Identify the topics, format, time available and any requested material. If the interviewer sent instructions, save them word for word as one file in `calls/`, name it at the top of `interview-prep.md` and read it before anything else. Flag missing details separately from likely questions.

Have one `dossier-worker` check current public employer information and any relevant public work by the interviewers. Store the evidence in `sources/` and `company-research.md`. Then have the `dossier-writer` read the map, sent application, review notes, call details, `knowledge-base/15-interview-story-bank.md` and `knowledge-base/18-in-your-own-words.md`.

Write `interview-prep.md` with `## Per requirement` and the relevant sections from the interview template. For each priority requirement, give the closest real story and source ID, the user's part, the team's part, the result, a trade-off and what the user would do differently. Add two or three practice questions and how the user would approach that work here. For a gap, give the nearest experience and a concrete learning plan. Keep ideas about their product at the level an outsider can see: a direction and why, never a feature specification. Include likely questions, a walkthrough order if requested and questions for the interviewer.

Run `python3 scripts/verify_claims.py <dossier>` and give the user the prep file and open questions.

### MASTER-REVIEW

Use `/wave master-review` after a change to `resume/resume.html`. Run `application-review` with `mode: "master"` and `repoRoot`. Supply `resumePdf` if the master PDF is ambiguous.

By default, check the lines changed since the last recorded master review for factual support, restricted claims and parsing problems. Without Workflow, have the `dossier-reviewer` inspect that diff, read the applicable rules and run `python3 scripts/resume_gate.py` on the master PDF. If there is no earlier baseline, identify the current file as the first baseline and check its lines.

Record a dated `## Changed-lines check` at the top of `resume/master-review.md` with `master sha256:` followed by the current HTML file's SHA-256 digest. Bring the user only the `mustFix` items. Keep the master locked between user requests.

For `/wave master-review full`, pass `full: true`. Without Workflow, carry out the recruiter first read, applicant-system format check and honesty check in that order. Record optional ideas in the review file and give the user the required fixes.

### 8. After the user submits

Apply 7.8 to each confirmed submission. Keep filled forms awaiting review separate from submitted applications. Run `python3 scripts/outreach_queue.py` and give the current counts. The user can choose companies for `/outreach` separately.

### 9. Close

Overwrite `ops/HANDOFF.md` with the block below and update the top of `ops/STATE.md`. Add one entry to `ops/log/activity.md` using the clock and the zone from `scripts/config.py`. Run `python3 scripts/records_check.py`. Follow the user's recorded commit and push choices in `CLAUDE.md` §10.

## The walls

Follow `.claude/rules/application-protocol.md` §13.8. Keep the wave moving with these three operating limits.

1. Check each artifact once, with a fresh browser read-back at 7.7 and a new check for any changed item.
2. Batch questions into the pre-fill message and the handover. Interrupt only for a decision or access problem that stops a target.
3. Use the available time for live applications and the honesty review. Record unfinished work and the next action for each affected target.

## ops/HANDOFF.md template

Keep the handoff to 40 lines or fewer.

```markdown
# HANDOFF, written by session NNN at <date time, your local time zone>
## Where things stand (counts verified at write time)
- Applications: <total on record>, this wave: <list and status of each>
- Forms awaiting the user: <list and remaining fields per form>
- Outreach queue at close (derived): <current counts>
- Open user items: <decisions still needed>
## Next session starts by
- <the single next action>
## Wave debt
- <one line per item for a maintenance session>
```
