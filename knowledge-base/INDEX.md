# Knowledge Base: Index

Start with the three files marked ★. `/setup` in Claude Code or `$setup` in Codex helps you fill them from your résumé and answers. [SETUP.md](../SETUP.md) gives the manual steps.

[00-facts.md](00-facts.md) is the fact sheet. Each fact has its own line and ID, such as `F-NAME`, `F-CONTACT` or `F-EMP-1`. The other files help the agent use that record for a particular task.

## Read order

- **Every session:** read this index, the decisions under [Read first](#read-first) and [11-preferences-and-conventions.md](11-preferences-and-conventions.md).
- **Before preparing an application:** read [00-facts.md](00-facts.md), [02-work-authorization.md](02-work-authorization.md) and [12-application-answers.md](12-application-answers.md) in that order. Check [Open questions](#open-questions) for anything still unresolved.
- **For a résumé or cover letter:** continue with [08-application-playbook.md](08-application-playbook.md), [17-writing.md](17-writing.md) and any relevant entries in [18-in-your-own-words.md](18-in-your-own-words.md). Use the [résumé guide](../resume/README.md) for the build.
- **For a form:** return to the exact question in [12-application-answers.md](12-application-answers.md). Follow the [application protocol](../.claude/rules/application-protocol.md) for the browser steps.
- **For outreach:** read [14-positioning-and-visibility.md](14-positioning-and-visibility.md), [17-writing.md](17-writing.md) and the relevant entries in [18-in-your-own-words.md](18-in-your-own-words.md).
- **For interview prep:** read [03-career-narrative.md](03-career-narrative.md), [04-experience-detail.md](04-experience-detail.md) and [15-interview-story-bank.md](15-interview-story-bank.md).
- **For a search or a decision about level:** check [09-current-search.md](09-current-search.md), [13-strengths-and-market-position.md](13-strengths-and-market-position.md) and [16-the-senior-gap.md](16-the-senior-gap.md). The [tooling guide](10-tooling-stack.md) explains the search tools.

## Files (the true minimum is marked ★)

| Priority | File | What it holds |
|---|---|---|
| ★ 1 of 3 | [00-facts.md](00-facts.md) | Contact details, education, credentials, employment, projects, verified numbers, skills and tools. Section 9 holds the `resume-employment` and `canonical-facts` blocks used by the résumé checks. |
| ★ 2 of 3 | [02-work-authorization.md](02-work-authorization.md) | Your current work-authorization situation and what it means for your search. |
| Optional | [03-career-narrative.md](03-career-narrative.md) | How your career developed and why you chose your next direction. |
| Optional | [04-experience-detail.md](04-experience-detail.md) | Context for individual roles and stories, with references to the fact sheet. |
| Ready to read | [08-application-playbook.md](08-application-playbook.md) | How to read a posting, tailor documents and prepare for interviews. |
| Optional | [09-current-search.md](09-current-search.md) | Current priorities, targets and search constraints. |
| Ready to read | [10-tooling-stack.md](10-tooling-stack.md) | Crawler, research, browser and PDF tools, plus space to record optional installations. |
| Strongly recommended | [11-preferences-and-conventions.md](11-preferences-and-conventions.md) | Your preferences and decisions about how the agent works with you. |
| ★ 3 of 3 | [12-application-answers.md](12-application-answers.md) | Standing answers for application forms, including the exact work-authorization questions in §3. |
| Optional | [13-strengths-and-market-position.md](13-strengths-and-market-position.md) | Evidence for the strengths that set you apart in your field. |
| Optional | [14-positioning-and-visibility.md](14-positioning-and-visibility.md) | Ways employers and referral contacts can find you. |
| Optional | [15-interview-story-bank.md](15-interview-story-bank.md) | Examples to practice for interviews, with the situation, task, action and result. |
| Optional | [16-the-senior-gap.md](16-the-senior-gap.md) | How to assess a role's level and set `YOUR_YEARS_OF_EXPERIENCE` in [scripts/config.py](../scripts/config.py). |
| Strongly recommended | [17-writing.md](17-writing.md) | The writing instructions and your own samples. |
| Optional | [18-in-your-own-words.md](18-in-your-own-words.md) | Your choices, stories, opinions and reasons in your own words. |

## Read first

Record decisions here when they change how the agent should use the knowledge base. Give the date, the decision and the file or fact ID it affects. For a lasting repo decision, see [ops/decisions/](../ops/decisions/).

No decisions recorded yet.

## Open questions

List unresolved questions here with the relevant file or fact ID. If you need to confirm a number, for example, note where to look for the evidence. Leave the value blank until you can confirm it.

No open questions recorded yet.

## Maintenance rule

When a fact changes, edit its line in [00-facts.md](00-facts.md) and update the affected entries in `## 9. Machine block` in the same file. Keep the ID stable. Add the retired value or wording to `RETIRED` in [scripts/canon.py](../scripts/canon.py) in the same change. Elsewhere, cite the `F-` ID instead of repeating the fact.

For a change in work authorization, update [02-work-authorization.md](02-work-authorization.md) and the affected answers in [12-application-answers.md](12-application-answers.md) §3. Close the corresponding open question once the change is recorded.
