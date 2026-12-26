# STRUCTURE: how this repo stays organized

**Read this before creating or moving a file or folder.** This file owns the folder map, naming and placement for people and agents. If a file has no clear home, find the closest match below or ask before creating a new location.

## Top-level map

| Location | What belongs there | When it changes |
|---|---|---|
| `.codex/` | Codex project configuration, hooks and command rules. `CLAUDE.md` owns the repository instructions. | When the Codex setup changes |
| `.agents/skills/` | Codex instructions for using the workflows in `.claude/`. Each skill points to its owner. | When a workflow or tool mapping changes |
| `.claude/` | `commands/` holds `/setup`, `/wave` and `/outreach`. `rules/` holds the application protocol and record formats. `workflows/` holds the dossier build and honesty review. `agents/` holds the project briefs. `settings.json` connects the hooks. `outreach-handover-format.md` owns the outreach layout. | When an instruction, workflow or hook changes |
| `knowledge-base/` | The user's facts, answers, preferences and supporting material. Start with `INDEX.md`. The personal entries ship empty. | When the user supplies or changes information |
| `ops/` | `INDEX.md` explains the session record. `STATE.md` is the local working state. `HANDOFF.md` is the resume point. `log/activity.md` is the short chronological log. `decisions/`, `briefs/`, `reports/` and `notes/` hold numbered records. `DEBT.md` tracks open work. | Each working session |
| `applications/` | One dossier per job. `TEMPLATE-company-role/` is the starting copy. `EXAMPLE-fixture-selftest/` is sample data for checks. | When preparing or updating a job |
| `resume/` | The master `resume.html`, its rendered PDF, `fonts/`, the build guide in `README.md` and `master-review.md` when a master review is recorded. | When the master changes |
| `projects/` | `CLAIMS-MANIFEST.md` indexes the evidence behind claims about work. Use the fact IDs from the knowledge base. | When evidence changes |
| `pipeline/` | `tracker.html` holds the search and contacts. `sent-ledger.md` and `inmail-ledger.md` hold send history and credit records. `job-crawler/` holds discovery, search, filters and source settings. | During search, follow-up and submission |
| `scripts/` | The tools for setup, checking, writing, rendering, filling forms and keeping records. See the guide below. | When the tools change or the user adjusts settings |
| `docs/` | `architecture.svg` shows how the parts fit together. `DESIGN.md` describes the tracker and other rendered output. | When the diagram or visual system changes |
| Root files | `README.md` introduces the repo. `SETUP.md` explains installation and setup. `CLAUDE.md` is the operating manual. `STRUCTURE.md` is this map. `.mcp.json` configures the shared browser tool. `.gitignore` lists local and generated files. | When the repo instructions or shared setup change |

**Local and generated files.** Git ignores `.claude/tmp/`, `ops/STATE.md`, `pipeline/job-crawler/cache/`, `pipeline/job-feed.md` and `pipeline/outreach-bundle-*.md`. A fresh copy may lack these until the first run. Keep personal browser servers and credentials out of the shared `.mcp.json`.

### Which tool handles what?

All the paths in this table are under `scripts/`. Run Python commands from the repo root. The opening comment in each file gives its usage.

| Work | Files |
|---|---|
| Check setup and set preferences | `doctor.py` reports what needs attention. `config.py` holds optional settings, including the time zone. |
| Build a dossier | `scaffold.py` creates the JD map and tailoring record. `writer_packet.py` gathers the reading for a writer or reviewer and reports story history. |
| Check the source material | `verify_claims.py` checks claims and evidence. `canon.py` tracks retired claims. `injection_scan.py` flags instructions aimed at the agent inside material it reads. |
| Check the résumé and letter | `resume_gate.py` checks the rendered résumé. `render_cover.py` builds a cover or a numbered answer PDF. `voice_check.py` checks hard facts and prohibited phrases. `rewrite_check.py` measures changes against an earlier commit. |
| Check the application | `fill_ready.py` owns `pre`, `gates`, `handover`, `report` and `restamp`. It uses `ats_routing.json` for form routing and `form_blanks.js` for the live read-back. `visa_gate.py` checks work-authorization answers. `seniority_gate.py` checks experience requirements. `forward_only.py` identifies which newer structural checks apply to a dossier. |
| Keep the tracker accurate | `records.py` reads the records. `records_check.py` checks their shape. `tracker_check.py` checks the tracker script. `tracker_sync.py` reconciles postings and dossiers. `comp_parse.py` reads pay and posting dates. |
| Find work that needs attention | `commitments.py` checks next steps. `cold.py` lists aging items. `ghost.py` handles silent companies. `throughput.py` looks for stalled applications. `adr_debt.py` finds unresolved work from decisions. |
| Prepare outreach | `outreach_queue.py` derives the queue. `outreach_format.py` checks each handover. `outreach_bundle.py` builds the copy files. `batch_voice_check.py` supplies the message reader used by other scripts. |
| Handle files outside the repo | `file_inbox.py` lists likely files or files a named item on request. See `CLAUDE.md` §7 before moving anything. |
| Run the safeguards | `hooks.py` handles session checks. `codex_hook_adapter.py` translates Codex calls. `account_guard.py` protects accounts. `commit_guard.py` checks commits and guards against autostash. `check_law.py` checks instruction ownership and references. |

### Project agents and workflows

The briefs in `.claude/agents/` are `dossier-worker.md` for research and diagnosis, `dossier-writer.md` for the map and résumé, `writer.md` for sendable text, `dossier-reviewer.md` for honesty review and `form-filler.md` for the browser.

`.claude/workflows/dossier-build.js` coordinates the build. `.claude/workflows/application-review.js` coordinates review. The command files in `.claude/commands/` own the sequence. For Codex or Claude Code without the Workflow tool, follow the same steps by hand in `CLAUDE.md` §13 and §14.

## The naming rule

Use short, descriptive, lowercase names with hyphens for new folders and files. For example, `company-research.md` tells the next reader what to expect. Avoid spaces, title case, emoji, vague names and number prefixes. Keep the exact names required by tools and templates, including established script names.

Two folders have their own numbering.

1. **`knowledge-base/`** uses `NN-name.md` for reading order. Start with `00-facts.md` and follow `INDEX.md`. Keep the existing numbers, including gaps. Scripts read numbered sections of `12-application-answers.md` by their exact identifiers. Check its header before changing any heading.
2. **`ops/`** uses `NNNN-slug.md` for chronological records. Each of `decisions/`, `briefs/`, `reports/` and `notes/` has its own sequence. A brief and its completion report share a number. Fixed files such as `INDEX.md`, `HANDOFF.md` and `log/activity.md` keep their names.

## Where does X go?

| What you have | Where it goes |
|---|---|
| A durable personal fact, including work history, a credential, a skill or a result | `knowledge-base/00-facts.md`. Cite the fact ID in supporting notes. Keep the exact `## 9. Machine block` heading and its `resume-employment` and `canonical-facts` fences. |
| Work-authorization status or a standing form answer | `knowledge-base/02-work-authorization.md` for status and `knowledge-base/12-application-answers.md` for form answers. |
| The master résumé wording | `resume/resume.html`. See `resume/README.md` for the build. |
| Evidence for a claim about work | `projects/CLAIMS-MANIFEST.md` for the evidence index. Use the relevant fact ID. |
| A preference, convention or settled choice about how to work | `knowledge-base/11-preferences-and-conventions.md` |
| A writing sample or a phrase the user avoids | `knowledge-base/17-writing.md` |
| A story, opinion or reason in the user's own words | `knowledge-base/18-in-your-own-words.md` |
| A locked decision | A new numbered file in `ops/decisions/` and a line in `ops/decisions/INDEX.md` |
| A research note, investigation or plan across jobs | `ops/notes/NNNN-slug.md` |
| A work order and its completion report | Matching numbered files in `ops/briefs/` and `ops/reports/` |
| A session update | Current state in `ops/STATE.md`, a short entry in `ops/log/activity.md` and the resume point in `ops/HANDOFF.md` for a wave or outreach session |
| Material about one job | `applications/<company>-<role>/` |
| Search results, tracker entries or send records | `pipeline/` |
| A board, job source or search filter | `pipeline/job-crawler/boards.yaml`, `sources.yaml` or `filters.yaml`. The agent uses `discover.py` to find and check boards. |
| Temporary work | The session scratchpad or `.claude/tmp/` if it needs to be inside the repo |
| A Codex project setting, hook or command rule | `.codex/` |
| A Codex adapter for a workflow | `.agents/skills/<skill-name>/SKILL.md`, pointing to the workflow owner |

For event routing, use `CLAUDE.md` §7. For the exact record shapes, use `.claude/rules/records-format.md`. Update `knowledge-base/INDEX.md` when its description of a file changes.

## The per-job dossier

Start from `applications/TEMPLATE-company-role/`. Give the copy a descriptive folder name under `applications/`, using the employer and role. Check the tracker and the posting ID before making a folder. For distinct openings with the same employer and title, distinguish the folders by posting ID.

The job description is called the JD. The dossier holds the posting, the evidence for your fit and the materials for that opening. See `.claude/rules/application-protocol.md` §13.3 for the full build rules.

| Location inside the dossier | Contents |
|---|---|
| `README.md` | Index, apply link, next action and the dossier's single status line |
| `jd-<slug>.md` | The employer's posting and its header, including the posting URL and recorded date |
| `jd-map.md` | Each JD requirement linked to evidence or a `GAP` decision. Proposed work belongs under `## Gap closers - you decide`. |
| `application.md` | Form fields, answers, `Cover slot:` and the record of what was filled and submitted. See the README for status. |
| `company-research.md` | Research specific to this employer and opening |
| `pre-send-check.md` | The required six-item research checklist read by `verify_claims.py` |
| `resume/` | Tailored `resume.html`, the rendered PDF, `tailoring.md` explaining the choices, `review-passes.md` and any local fonts |
| `cover-letter/` | `cover-note.md`, `cover-letter.html`, the rendered PDF and any local fonts when the application can carry a cover. Use the `Cover slot:` line and `.claude/rules/application-protocol.md` §13.3 to decide. |
| `answers/` | A rendered answer PDF when the form requests a response as a file. See §13.3 of the application protocol for the distinction between a cover, a work sample, a why-us answer and a short additional note. |
| `sources/` | Verbatim source snapshots with the URL and fetch date, including evidence for quotations |
| `correspondence/` | Submission receipts, screenshots, saved email and short records of external events. Use `YYYY-MM-DD-<description>.<ext>`. |
| `calls/` | Dated call notes and transcripts |

**At the root, on demand only:** `/outreach` builds `referrals.md` and `/wave prep` builds `interview-prep.md`. The template may contain starter files for these tasks. Their presence alone tells you nothing about completion.

**When the work calls for it:** put `## Paste kit` inside `application.md` for a named reason under `.claude/rules/application-protocol.md` §14. Keep deeper research in `research-report.md` and per-referrer material in `referral-<name>.md` and `referral-resumes/`.

File emails, screenshots and call notes under `correspondence/`, `sources/` or `calls/` according to their purpose. Keep the dossier root for the working documents above.

### Temporary files during a build or fill

- Writer packets live in `.claude/tmp/writer-packet/<slug>/<mode>-part-N.md`. Read all parts for the requested mode.
- A form read-back lives in `.claude/tmp/forms/<tab>.json`. Keep the tab and dossier paired for handover. The durable answer record belongs in `application.md`.
- The crawler rebuilds `pipeline/job-feed.md`. The tracker holds the live search state.
- Outreach bundles in `pipeline/` are generated from the dossiers and ledgers. The message record stays with the relevant dossier.

## Keep-it-tidy rules

1. **Give every file a home.** Keep folder roots clear of loose drafts, screenshots and backups.
2. **Handle a superseded document in the same change.** With permission, remove it or archive it in its established home. Otherwise mark it `OUTDATED: superseded by <X>`. Preserve the historical record.
3. **Keep private and bulky working files out of Git.** Check `.gitignore` for `.env`, `.mcp.local.json`, `.claude/settings.local.json`, `ops/STATE.md`, `.DS_Store`, scratch files and crawler cache. Check the staged paths before a commit. Never stage everything blindly.
4. **Leave each folder tidier than you found it.** Keep the current version easy to identify and retain the evidence supporting it.
5. **Move or rename tracked files with `git mv`.** Search for the old path and update live references in the same change, including `CLAUDE.md`, `STRUCTURE.md`, `scripts/`, `pipeline/tracker.html`, `.claude/`, `.codex/`, `.agents/`, `.gitignore` and the knowledge base. Preserve historical references in `ops/notes/`, `ops/log/` and `ops/decisions/`.

## For agents specifically

- Read `CLAUDE.md` §6 and this file before changing the tree.
- Use the existing home for each file. Record the reason here before adding a top-level folder.
- Fix references together when moving a file. Run `python3 scripts/check_law.py` and check the affected workflow against its new path.
- When a genuinely new kind of record appears, add its home to the decision table here. Link to the instruction owner for the rule itself.
- Follow `CLAUDE.md` §10 for the user's commit and push choice.
