---
description: Set up a fresh copy or resume setup. Read the user's résumé, fill the three required knowledge-base files, prepare the résumé and search, check readiness and offer /wave.
---

# /setup

The user supplies a résumé and a few answers. You write the files, find openings and check what works. `SETUP.md` gives the manual route. For a conversational setup, do the file work yourself.

Use `CLAUDE.md` §0.1, §0.2, §5 and §10 throughout. Read `.claude/rules/application-protocol.md` and use `.claude/rules/records-format.md` for shared records. Without the Workflow tool, follow these steps in order by hand.

Use the user's résumé and their own words. Preserve exact titles, dates, numbers and the scope of their work. Leave uncertain fields open. Ask only for missing information, in short batches. Keep existing decisions and resume from the last completed step.

The files contain personal information. If the remote is public, explain once that pushing would publish those details and suggest a private copy. Keep setup local.

## 0. Check what is already there

Run `python3 scripts/doctor.py`. Read `knowledge-base/INDEX.md` and the three required files.

- `knowledge-base/00-facts.md`
- `knowledge-base/02-work-authorization.md`
- `knowledge-base/12-application-answers.md`

Read their comments and preserve headings, fact IDs, fenced blocks and key names. Check the existing résumé, preferences, search filters and configuration before changing anything. If the health check reports older résumé material to move, offer to transfer the user's recorded facts into `00-facts.md`.

Tell the user briefly what you will prepare. Skip completed steps and questions already answered.

## 1. Ask for the résumé and search preferences

Ask for the missing details together.

- Please share your current résumé as a PDF, Word or text file, or paste the text here.
- Which job titles do you want to search for? Two to six is plenty.
- Where are you based? Would you work remotely, on site or in a hybrid role? Which places work for you, including any places you would move to?
- How many years of relevant professional experience do you count?
- Are there any employers you want to include? This is optional.

Read the supplied file. If the text is unreadable, ask for a pasted copy. Keep links as text and follow the account rules in `CLAUDE.md` §0.2.

## 2. Prepare the facts and master résumé

Write the user's information into `knowledge-base/00-facts.md`. Keep one fact per line and use the template's IDs.

- Fill identity, contact details, links, title, location, work preferences and years from the record. Keep the labels on `F-CONTACT` and `F-LINKS`. Use `none` for a link the user confirms they lack.
- Record education, credentials and work history. Use a separate `F-EMP-1`, `F-EMP-2` and so on for each role or grouped employer. Keep the newest first. Preserve the user's own account of responsibilities and results.
- Add projects, skills, tools and verified numbers where supplied. For a number, record what it counts and its source. Keep private details in the appropriate internal section.
- Under `## 9. Machine block`, fill `resume-employment` with one row per printed employer, exact title and date range. For grouped promotions use the newest printed title and earliest start date. Match the rows in `resume/resume.html`. If the user confirms they have no work history yet, write the one word `none` there.
- In `canonical-facts`, fill supported `exact:` entries for email, title and any applicable links. Remove unused optional link rows. Preserve existing restrictions and decisions. Add new restrictions only when the user supplies them.

Fill `knowledge-base/12-application-answers.md` §§1 and 2 from the same identity and link records. Use §1b for the work-history entries. Keep optional fields open where information is missing.

Show a short list of what you extracted, including contact details, location, current role, years and proposed time zone. Ask for corrections and missing details in the same message. Confirm the time zone by its IANA name. If home and work use different zones, ask which one to use.

Update `scripts/config.py` with the confirmed `TIMEZONE` and `YOUR_YEARS_OF_EXPERIENCE`. Use the user's count. Leave years at `None` if they skipped it and explain that the seniority check needs that number. Preserve other settings.

Replace template content in `resume/resume.html` with the user's résumé. Keep its structure, classes and date format. Follow `resume/README.md`. Render the master PDF using the existing filename or a filename based on the user's name.

```sh
weasyprint resume/resume.html resume/<first>_<last>_resume.pdf
python3 scripts/resume_gate.py resume/<first>_<last>_resume.pdf
```

Substitute the actual filename in both commands. Check the PDF against the résumé text. For a short page, ask whether the user has another relevant example or fuller description. If the record is complete, show the result and let the user decide whether to accept the shorter page. Record any acceptance using the fact sheet's instructions. If rendering is unavailable, include it in step 7.

## 3. Set up the search and find openings

Edit `pipeline/job-crawler/filters.yaml` using the user's preferences.

- Put the target titles in `include_titles` in lowercase. The crawler needs at least one title. Use `include_keywords` only for keywords the user supplied.
- Set `remote_ok` to `true` or `false`. For `onsite_ok`, use `anywhere`, `home_metros` or `none`. Put the accepted places, including relocation destinations, in `home_metros`.
- Keep existing exclusions and flags unless the user changes them. Leave unspecified settings at their defaults and mention any that affect the search.

Tell the user the first discovery sweep can take several minutes. Run both discovery routes. If possible, search the web while the sweep runs.

1. Run `python3 pipeline/job-crawler/discover.py --sweep`. It checks public boards for matching openings. The default three-minute limit saves progress for the next sweep. Report a timeout or unavailable index and continue with web search.
2. Search for employers hiring for the requested roles and places. Include every employer the user named. Pass the names to `python3 pipeline/job-crawler/discover.py --company "Name" ...`, replacing the example with actual names.
3. Run `python3 pipeline/job-crawler/discover.py --queries`. Perform the searches and feed the result URLs and any supplied career-page URLs, one per line on standard input, to `python3 pipeline/job-crawler/discover.py --urls -`.
4. Search directly for each title and place and check employer career pages. For a live opening the crawler cannot read, add an APPLICATIONS `lead` row to `pipeline/tracker.html` with the posting and apply URLs and `source:"web search"`. Follow `.claude/rules/records-format.md` §1 and check for duplicates.
5. Run `python3 pipeline/job-crawler/crawl.py --hours 720` for a 30-day preview. Read the JSON for the actual sources, matches and skipped sources. Keep the user's normal search window in the filters.

Report the number of boards, matching postings, employers and extra web-search leads. If the search is thin, check alternative job titles, local employers and their own career pages. Report what the expanded search found. Any employer or board can be added.

## 4. Confirm work authorization

Ask this separately from the other questions.

> In your own words, what is your situation for working in the US? Are there any restrictions or deadlines? Would you need an employer to sponsor you now or in the future?

Use the user's words in `knowledge-base/02-work-authorization.md` under `## Current status`. Record only the constraints they gave in the hard filters.

Prepare the four entries in `knowledge-base/12-application-answers.md` §3 using the section's comments. Keep the `work-authorization` block and its keys `authorized-now`, `sponsorship-to-begin`, `sponsorship-now-or-future` and `restricted-authorization`. Give each the user's answer and a short reason in their words.

Ask about any distinction the user has yet to settle. For citizenship or permanent-residence questions, ask for the user's own answers to the exact questions. Add confirmed `wording:` entries and matching rows under `### Other wordings you have met` using the section's format.

Read back the four questions as printed in the section's comments and any additional wording, each with the proposed answer. Ask whether every answer is correct. Save the mapping as final only after a clear yes. Keep uncertain entries open and explain that form filling waits for confirmation. For a complex situation, the user can check with an immigration professional.

Run `python3 scripts/visa_gate.py`. On a fresh setup with no application answers yet, exit 3 means the script read no answers to check. Report its actual reason. Exit 1 identifies a problem to fix. Exit 0 requires recorded answers that were checked.

## 5. Ask about preferences and optional samples

Ask in one short message whether the user has any additional hard stops beyond `CLAUDE.md` §5 and whether they want to share a few examples of their own writing. Both are optional.

Record any additional decisions in `knowledge-base/11-preferences-and-conventions.md` using `.claude/rules/records-format.md` §10. Put supplied samples under `## Your own voice samples (YOU FILL THIS IN)` in `knowledge-base/17-writing.md`. Redact details only at the user's request.

The user can add standing answers later in `knowledge-base/12-application-answers.md`, including communication consent, travel and languages. Use the recorded answers when a matching question comes up.

## 6. Ask about local commits

Follow `CLAUDE.md` §10. Ask whether the user wants local commits as work progresses or prefers no commits. Record the choice and date on the `Commits:` line under `## Workflow` in `knowledge-base/11-preferences-and-conventions.md` and append the decision to its log. If they skip the question, record the existing default as a default rather than a choice. Keep the push preference separate.

## 7. Check readiness and fix what you can

Run these checks and read each result.

```sh
python3 scripts/doctor.py
python3 scripts/doctor.py --fill
python3 scripts/canon.py
```

Fix missing or inconsistent entries from the information already supplied. For an unresolved fact, ask the user or list it as open. Rerun affected checks after each fix.

If Python packages are missing, name the packages and ask once before installing. On approval, run only the commands needed.

```sh
python3 -m pip install -r pipeline/job-crawler/requirements.txt
python3 -m pip install weasyprint
python3 -m pip install pymupdf
```

A working `weasyprint` command is enough for rendering. If `pdftotext` or `pdfinfo` is missing, report the health check's instructions and install only on request. Retry rendering and the résumé check if they were waiting on a package.

Check the actual browser tool list even when `doctor.py --fill` reports success. If Node.js, Chrome or the browser tool is missing, give the user the printed steps under “If your tool list has no browser tool”. The user handles software installation and the browser approval prompt. After restart, confirm the tool appears and rerun the fill check.

## 8. Hand over

Use at most six short lines. Include the three required files, the rendered PDF if verified, the search counts, the `doctor.py --fill` exit code and whether the browser tool is available. Name every open item with the reason and what clears it. Distinguish a skipped check from a pass.

Append a short `setup` entry to `ops/log/activity.md` with the configured local time, completed work and open items. Follow `.claude/rules/records-format.md` §12. Commit locally only if the recorded choice authorizes it. Keep the work local.

End by offering `/wave` to rank the openings, tailor the application and fill the forms for the user's review and submission.

## Optional personal tools

The shared `.mcp.json` holds the project browser configuration. Keep personal servers in the user's own configuration. In Claude Code, use `claude mcp add <name> -- <command>` for local project settings or load a gitignored `.mcp.local.json` with `claude --mcp-config .mcp.local.json`. In Codex, use `codex mcp add <name> -- <command>`. Keep credentials out of repository files and messages.

## Done means

The three required files reflect the user's confirmed information. The health check and `python3 scripts/canon.py` have run, the résumé and search results have been checked, and every unresolved item is visible. For a fully configured fresh copy, expect exit 0 from `python3 scripts/doctor.py --fill` and `python3 scripts/canon.py`, with the browser tool present. The initial authorization check can still report exit 3 because no application answers exist yet. Report only what the current run verified.
