# Job Search Engine

![How the engine works: a one-time setup feeds a knowledge base, which feeds a discovery track and a build track; both converge on a grounding gate that checks this dossier's own content and, in a second row, the repo itself every session; a passing draft reaches one of two points where you, not the agent, click Submit or Send; and ops/ carries session memory across the whole thing.](docs/architecture.svg)

Use Claude Code or Codex to find jobs, tailor your résumé, prepare for interviews and draft messages to people who can help. The agent fills application forms in a browser and leaves them open for your review. You click Submit or Send.

The search works across roles and industries anywhere in the US. You choose the titles, locations and working arrangements that suit you.

## Get started

1. Use the green Code button on this repo's GitHub page to clone it to your computer. Keep your working copy private. It will hold your résumé, contact details, work-authorization answers and job search records.
2. Follow [SETUP.md](SETUP.md) to install Python 3.9 or later, PyYAML, WeasyPrint and PyMuPDF. For browser filling, install Google Chrome and Node.js 20.19 or later in the 20 series, or 22.12 or later.
3. Open the repo folder in Claude Code or Codex. In Codex, trust the project so it can load the browser configuration.
4. Type **`/setup`** in Claude Code or **`$setup`** in Codex. Have your résumé handy. The agent asks about your search, experience and work authorization, then prepares your files and checks the setup.
5. Type **`/wave`** or **`$wave`** to start an application session. Use **`/outreach`** or **`$outreach`** for referrals, introductions and follow-ups.

For the manual setup steps and help with installation, see [SETUP.md](SETUP.md). From the repo folder, `python3 scripts/doctor.py` checks your local setup and explains what to fix.

**Already cloned an earlier version?** The facts from files 01, 05, 06 and 07 now live in [00-facts.md](knowledge-base/00-facts.md). Ask the agent to move your existing entries there.

## How it works

The [knowledge base](knowledge-base/INDEX.md) starts with three files for you to fill. [00-facts.md](knowledge-base/00-facts.md) holds your personal facts, each on its own line with an ID. [02-work-authorization.md](knowledge-base/02-work-authorization.md) records your situation, and [12-application-answers.md](knowledge-base/12-application-answers.md) holds your answers to form questions. `/setup` helps you complete all three.

The agent keeps a folder for each job under `applications/`. This folder, called a dossier, holds the posting, research, tailored documents, answers and review notes. Its `README.md` shows the current status. Open [pipeline/tracker.html](pipeline/tracker.html) in a browser to see your jobs and next actions together.

### Where jobs come from

The agent searches the web and employers' own careers pages alongside the crawler. You can name any employer, supply a posting or ask the agent to look for jobs in a particular field or area.

The crawler finds public company boards through the Common Crawl index, company names and links. It also reads free job feeds and the monthly Hacker News hiring threads. The optional federal jobs feed needs a free USAJOBS key. The [crawler guide](pipeline/job-crawler/README.md) lists the supported systems and explains how to widen a search.

For employers whose boards the crawler cannot read directly, the agent finds postings through web search and adds them to the tracker as leads. Those jobs can go through the same application process. This matters especially when local employers, schools, hospitals or public agencies publish openings on their own sites.

### Who fills the forms

**The agent fills the form.** It uses the browser tool configured in `.mcp.json` for Claude Code or `.codex/config.toml` for Codex. It enters your answers, attaches the résumé and any cover document the application can accept, then reads the fields and uploads back from the page.

If the session lacks a browser tool, run `python3 scripts/doctor.py --fill`. Follow the printed steps, restart the session and have the agent check its tool list. The agent can then continue the fill.

Before filling, the agent gives you one list of open questions and review items. It continues with the fields it can complete. If a sign-in, CAPTCHA or site restriction prevents a step, the agent identifies the exact obstacle and finishes the available work first. You review the open form and click Submit.

[CLAUDE.md](CLAUDE.md) §0.2 covers account safety. The agent stays out of LinkedIn and your logged-in major accounts. For outreach, you receive drafts to review and send yourself.

### From a posting to a form

The [wave command](.claude/commands/wave.md) gives the full sequence. The [application protocol](.claude/rules/application-protocol.md) covers the review, documents and form handover. Claude Code can run the dossier build and honesty review workflows. In Codex or Claude Code without the Workflow tool, the agent carries out the same steps in order by hand.

1. Check the setup and current records. Search, rank the openings and confirm the posting is still live.
2. Start the dossier from `applications/TEMPLATE-company-role/`. Save the posting and source material, inspect the form, record its questions and identify any cover slot.
3. Check the experience requirement and scan the source material for instructions aimed at the agent. Research the employer, record the pre-send checks and prepare the job map and résumé change record.
4. Match the job requirements to evidence, tailor the résumé, render the PDF and check the claims. Check what the employer has already received before choosing a story for this role.
5. Prepare the written answers and any cover material the form can carry. Record the sources and run the document checks.
6. Run one honesty review. Apply the factual corrections in one pass, record open items, rebuild changed documents and run the checks again. After a later résumé edit, check and update its review stamp.
7. Give the user the open items, check the browser and prepare the form. Fill, read back and verify the fields and files. Report the verified count and leave the form open for review.
8. Update the dossier and tracker. Record the outcome when the user reports it.

## The checks

Run these commands from the repo folder. Replace `<company>-<role>` with the actual dossier folder name.

```sh
python3 scripts/doctor.py
python3 scripts/verify_claims.py "applications/<company>-<role>"
python3 scripts/canon.py
python3 scripts/visa_gate.py
python3 scripts/seniority_gate.py --all --unsubmitted
python3 scripts/check_law.py
python3 scripts/throughput.py
```

- `doctor.py` checks setup. `verify_claims.py` checks the dossier's claims against the available evidence. `canon.py` looks for claims you've retired.
- `check_law.py` checks instruction ownership and references. `throughput.py` looks for work that needs attention, including finished drafts still waiting to go out.
- `voice_check.py` checks sendable text against the writing file. `resume_gate.py` checks the résumé. `render_cover.py` builds the cover PDF when needed.
- `comp_parse.py` reads pay and posting dates from saved job descriptions. `tracker_sync.py` previews corrections to tracker links, pay, dates and duplicate rows. Use `python3 scripts/tracker_sync.py --write` to apply them. The `--fetch` option is for manual use only.

Two gates read the posting and the form in plain English, so they are strict by design: anything
they can't read with confidence goes to you instead of passing. `visa_gate.py` accepts a
work-authorization answer only as a bare Yes or No, one marked option, or wording you recorded in
`knowledge-base/12-application-answers.md`; anything else is UNVERIFIED. `seniority_gate.py` compares
the years a posting asks for with yours (`YOUR_YEARS_OF_EXPERIENCE`): a plain bar above your years is
a DROP, which `/wave` shows you and skips only on your yes, and every other count of years is flagged
for you to read.

### Form checks

`fill_ready.py` brings the checks together. The agent uses the following commands at the relevant stages.

| Command | What it checks |
|---|---|
| `python3 scripts/fill_ready.py gates "applications/<company>-<role>"` | Claims, résumé, sendable text, applicable outreach, readiness and experience requirements |
| `python3 scripts/fill_ready.py pre "applications/<company>-<role>"` | Documents, review stamp, unresolved blockers and duplicate submissions before filling |
| `python3 scripts/fill_ready.py handover ".claude/tmp/forms/<tab>.json" --dossier "applications/<company>-<role>"` | Answers, blanks, uploads and values that may revert after typing |
| `python3 scripts/fill_ready.py report --requested N ".claude/tmp/forms/<tab>.json"` | The verified count against the number requested |
| `python3 scripts/fill_ready.py restamp "applications/<company>-<role>"` | The updated résumé stamp after the résumé and claims checks pass |

`form_blanks.js` reads the live page once per tab. The agent saves the result under `.claude/tmp/forms/` and passes it to `handover` and `report`. Replace `<tab>` with the saved file's name before `.json` and `N` with the number of forms requested. For a batch, pass the directory or the individual files to `report`.

For an open-tab check, the agent supplies the browser's tab list to `pre` with `--tabs-file`. Without that list, the script reports that it skipped the tab check. A missing or stale master résumé review produces a note. The tailored résumé has its own review stamp.

### Session and commit checks

The hooks in `.claude/settings.json` and `.codex/hooks.json` report the current search state at session start and check changes as the agent works. At Stop, findings about files, claims and fill counts appear as warnings. Commit-time checks also warn. The account guard, automatic submission block and protections against exposing secrets or force-pushing still block those actions.

At session start, `ghost.py` can mark a silent application `ghosted` once the chase date is at least `GHOST_DAYS` past, provided the record shows no newer activity or action owed by you. The default is 14 days. A reply can reopen the row. See [scripts/config.py](scripts/config.py) for this setting, your time zone and other preferences.

You decide whether to commit or push. See [CLAUDE.md](CLAUDE.md) §10.

## Layout

| Path | What you'll find |
|---|---|
| [SETUP.md](SETUP.md) | Installation, manual setup and troubleshooting |
| [CLAUDE.md](CLAUDE.md) | The operating manual |
| [STRUCTURE.md](STRUCTURE.md) | Folder layout and naming |
| [knowledge-base/](knowledge-base/INDEX.md) | Your facts, answers, preferences and optional interview material |
| [resume/](resume/README.md) | Résumé source, fonts and PDF build instructions |
| [applications/](applications/) | One dossier per job and the starting template |
| [projects/CLAIMS-MANIFEST.md](projects/CLAIMS-MANIFEST.md) | Optional work samples and what each one supports |
| [pipeline/](pipeline/) | The crawler, tracker and send ledgers |
| [scripts/](scripts/) | Checks, document tools, browser helpers and settings |
| [.claude/commands/](.claude/commands/) | Setup, application and outreach instructions |
| [.claude/rules/](.claude/rules/) | Application protocol and record formats |
| [.claude/agents/](.claude/agents/) | Research, writing, review and form-filling roles |
| [.claude/workflows/](.claude/workflows/) | Dossier build and honesty review workflows |
| [.agents/skills/](.agents/skills/) and [.codex/](.codex/) | Codex skills, configuration and hooks |
| [ops/](ops/INDEX.md) | Session history, decisions, notes and handoffs |
| [docs/](docs/) | The architecture picture and [tracker design guide](docs/DESIGN.md) |

## Typical asks

- “Find teaching jobs within commuting distance and show me the strongest matches.”
- “Here’s an electrician opening. Check the requirements and prepare my application.”
- “I have a nursing interview. Help me practice with examples from my experience.”
- “Compare the pay and hours in these accounting jobs.”
- “Draft a message asking this person about a referral.”

Use `/wave` for applications and `/outreach` when you want to contact someone. The agent can also work from a single posting you bring it. You choose which applications and messages to send.
