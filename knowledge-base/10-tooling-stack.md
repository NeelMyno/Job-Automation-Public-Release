# Tooling Stack: what powers the crawl and the research

This file describes the tools shipped with the repo. Use the installation table below for tools you add yourself. For prerequisites and first-run setup, see [SETUP.md](../SETUP.md).

## The one rule that governs everything (account safety)

[CLAUDE.md](../CLAUDE.md) §0.2 covers account safety. Use logged-out public search and public job feeds. Keep LinkedIn and logged-in major accounts outside the agent's tools. For public application forms, see the [application protocol](../.claude/rules/application-protocol.md) §14.

## What this repo already uses, no setup required

Once the Python dependency is installed and you have entered at least one title in `filters.yaml`, the [job crawler](../pipeline/job-crawler/README.md) can search with an empty `boards.yaml`. The agent also searches the web for openings. Check the latest crawl's `sources` list to see which sources actually ran, which used cached results and which failed or were skipped.

### Company job boards

`discover.py` finds and checks public boards before adding them to `boards.yaml`. An applicant tracking system, or ATS, is the service an employer uses to list jobs and collect applications.

- `--sweep` searches the Common Crawl URL index for boards on Greenhouse, Lever US and EU, Ashby, SmartRecruiters, Workable, BambooHR, Rippling, Gem, Recruitee, Breezy, Pinpoint and Polymer. It checks for open jobs matching your titles and location settings.
- `--company "Name"` checks likely board names for an employer you choose.
- `--urls -` reads pasted job or careers links. It also handles Workday, Eightfold, Oracle Recruiting Cloud and Phenom, which need a link to identify the employer's site.
- `--queries` prints searches for your titles. The agent can run them and pass the resulting links to `--urls -`.

### Public job feeds

The settings live in [sources.yaml](../pipeline/job-crawler/sources.yaml).

| Source | When it runs |
|---|---|
| Himalayas, Jobicy, Remotive and Remote OK | On by default for remote jobs |
| USAJOBS | When `USAJOBS_API_KEY` and `USAJOBS_EMAIL` are set in the environment |
| The Muse | Off by default. See the registration notes in `sources.yaml`. |
| We Work Remotely | Off by default. Check its terms against the crawler's local cache before enabling it. |
| HN Jobs | Off by default. Uses the official Hacker News API for job stories. |

The crawler also reads the monthly Hacker News “Who is hiring?” threads through the Algolia search API. It looks across threads for comments within your search window. The default is 72 hours. Set `lookback_hours: 2160` in [filters.yaml](../pipeline/job-crawler/filters.yaml) for 90 days.

### Web search

The agent searches employers' own pages and other public sources for every field. This is especially useful for local openings and employers using systems such as iCIMS, Taleo or SuccessFactors. The agent can add a posting from any of these sources as a `lead` in [pipeline/tracker.html](../pipeline/tracker.html). See [records-format.md](../.claude/rules/records-format.md) §1 for the row format.

The [crawler guide](../pipeline/job-crawler/README.md) covers source settings, discovery, pay, filters and checks for whether a posting is still open.

## What fills the forms and builds the PDFs, also shipped

The browser tool is `chrome-devtools-mcp`, configured in [.mcp.json](../.mcp.json) for Claude Code and [.codex/config.toml](../.codex/config.toml) for Codex. It uses Node.js and Google Chrome in a separate browser profile. It needs no API key.

If the agent's tool list has no browser tool, run `python3 scripts/doctor.py --fill` from the repo folder. Follow the steps it prints and restart the session. The agent checks the tool list again and continues with the form.

[scripts/form_blanks.js](../scripts/form_blanks.js) reads the fields and attached files from the page. [scripts/fill_ready.py](../scripts/fill_ready.py) checks the saved read-back at handover.

WeasyPrint renders the résumé and cover letter to PDF. See the [résumé build instructions](../resume/README.md) and [scripts/render_cover.py](../scripts/render_cover.py).

## Optional: deepens research if you add it

The crawler and document tools work without the following additions. Check the account rules before choosing a research service.

| Task | Optional tool | What it can help with | Access |
|---|---|---|---|
| Employer research | A web-search MCP server | Recent news, public reports and changes at an employer | Often an API key |
| Referral research | A people-search service | Public names and roles to verify before drafting outreach | Often an API key or paid access |

## Considered & deferred

Record the tool, the date and the reason you passed on it. This gives the next session a place to check before repeating the research.

- [ ]

## Install scope

Record a tool here once you have installed it and confirmed that the agent can use it. Give the location of the configuration file, leaving credentials out of this table.

| Tool | Actually installed? | Config lives at |
|---|---|---|
| [ ] | [ ] | [ ] |

## Related

- [00-facts.md](00-facts.md) holds the fact IDs used in application material.
- [12-application-answers.md](12-application-answers.md) holds standing answers for forms.
- [09-current-search.md](09-current-search.md) describes the active search.
- [pipeline/job-crawler/README.md](../pipeline/job-crawler/README.md) explains the search commands and results.
- [resume/README.md](../resume/README.md) gives the PDF build command.
