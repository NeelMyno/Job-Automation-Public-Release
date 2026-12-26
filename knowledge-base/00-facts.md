<!--
This is file ★1 of 3 required files (with 02-work-authorization.md and 12-application-answers.md).
It is the SINGLE source of truth for every fact an agent may write about you: who you are, where
you worked and when, your education, projects, verified numbers, skills, and tools.

HOW IT WORKS
- This file outranks every other file on any fact about you. If another file disagrees with this
  one, this file is right and the other file should be fixed to point here.
- Never restate a value elsewhere. Cite its ID instead (for example: "see 00-facts.md F-EMP-1").
- To change a fact: edit it here, and add any retired wording to scripts/canon.py in the same
  change so old values cannot quietly return.
- Work authorization is NOT stated here. Status facts live in knowledge-base/02-work-authorization.md;
  form answers live in knowledge-base/12-application-answers.md §3.
- This file ships empty. Delete each HTML comment block as you fill in its section (or keep it:
  scripts/doctor.py ignores text inside HTML comments).
- Machine block: §9 at the bottom holds two fenced blocks read directly by scripts/resume_gate.py
  and scripts/doctor.py. Keep the exact heading `## 9. Machine block` and the exact fence names
  `resume-employment` and `canonical-facts`.
-->

# Facts Sheet: the single source of truth

## Open questions

<!-- List any genuinely unresolved fact here (a date you need to confirm, a number you haven't
checked) instead of letting an agent guess at it. -->

Nothing yet.

## 1. Identity and contact

<!-- One line per fact: scripts/render_cover.py builds your cover-letter header from F-NAME,
F-CONTACT, F-LINKS, F-TITLE and F-LOCATION, and scripts/doctor.py checks that they are filled.
Keep the words `Email`, `Phone`, `LinkedIn` and `Portfolio` in front of their values. -->

- **F-NAME** [Full name as it should print]; legal name: [only if different, else delete this part]
- **F-CONTACT** Email [your email]; Phone [your phone]
- **F-LINKS** LinkedIn [your profile address, or none]; Portfolio [your website or work samples address, or none]; Other [any other public link, or none]
- **F-TITLE** [Your public title / target headline, word for word]
- **F-LOCATION** [City, State]; relocation and work mode: [e.g. open to remote anywhere in the US; on-site or hybrid in <metro>; willing to relocate to <places>]
- **F-YEARS** [Your total years of relevant professional experience, counted honestly, and how you count them. Also set YOUR_YEARS_OF_EXPERIENCE in scripts/config.py to match.]
- **F-POSITIONING** [One or two plain sentences on who you are professionally. Leave blank if you prefer not to write one yet.]

## 2. Work authorization (pointer)

- **F-VISA-POINTER** Status facts live in `knowledge-base/02-work-authorization.md`. Form answers live in `knowledge-base/12-application-answers.md` §3. Do not restate either here. Default on outbound prose (résumé, cover letter, messages): silence unless a question asks.
- **F-START** [Earliest start date, e.g. "I can start immediately" or notice period]

## 3. Education and credentials

<!-- Copy F-EDU-1 for each degree or training program, newest first. Mark any GPA, license number,
or detail you want kept off outbound documents as internal only. -->

- **F-EDU-1** [Institution] | [Degree / Diploma / Certificate, Field] | [Mon YYYY - Mon YYYY] | [Optional notes or honors]
- **F-CERTS** [Licenses, certifications, registrations, with issue and renewal dates if relevant; or "none"]
- **F-AWARDS** [Awards, honors, leadership roles; or "none"]

## 4. Work history

<!-- One `- **F-EMP-N**` bullet per role (or per employer, if you group promotions under one
heading), newest first. Record only what is true and what you can back up in an interview.
If a role ended, note any past-tense rule here; keep internal exit reasons out of outbound copy.
Add the matching résumé entry in §9's `resume-employment` block. -->

- **F-EMP-1** [Employer Name] | [Exact Title] | [Mon YYYY - Present or Mon YYYY] | [Location] | [Scope, team, key outcomes, what was genuinely yours]
- **F-EMP-2** [Previous Employer] | [Exact Title] | [Mon YYYY - Mon YYYY] | [Location] | [Scope, team, key outcomes, what was genuinely yours]
- **F-NOT-MY-WORK** [Optional credit boundaries: things teammates, vendors, or predecessors owned that should never be claimed as yours; or "none"]

## 5. Projects and portfolio

<!-- Optional. Useful in any field: a clinic rollout, a curriculum unit, a store launch, an audit
process, a software project, a research study. Copy F-PROJ-1 for each real project. -->

- **F-PROJ-1** [Project name] | [Your role] | [Year / dates] | [What it was, real scope, honest status, and link if public]
- **F-PORTFOLIO** [Where work samples live, if any; or "none"]

## 6. Verified numbers

<!-- Every number an agent may cite in a résumé, cover letter, or form answer belongs here with
what it counts and where it came from. If a number is not verified, do not list it as a fact. -->

| ID | Say it as | What it counts | Source | Never say |
|---|---|---|---|---|
| [F-N-EXAMPLE] | [e.g. "12 sites"] | [What is counted] | [Where you verified it] | [Any misstated version] |

## 7. Skills and tools

<!-- scripts/resume_gate.py reads `Printed:`, `Extra:`, and `*never:*` in F-SKILLS, plus
`Daily:`, `Stack:`, and `Tools line:` in F-TOOLS, to check that tailored résumés only list real
skills and add extra ones only when a posting names them. Separate items with commas. -->

- **F-SKILLS** Printed: [skills shown on your master résumé, comma-separated]. Extra: [additional true skills you may swap in when a posting names them, comma-separated]. *never:* [skills to never claim on your résumé, comma-separated]
- **F-TOOLS** Daily: [tools, equipment, or software you use daily, comma-separated]. Stack: [other tools you can defend in an interview, comma-separated]. Tools line: [exact tools line if you keep one fixed, or blank]
- **F-INTERESTS** [Optional domain interests, languages, or topics]

## 8. Internal only

<!-- Never printed on a résumé, cover letter, or outbound message. Street address lives in
knowledge-base/12-application-answers.md §1 for forms that require one. -->

- **F-INTERNAL** [Anything private you want tracked locally (e.g. current pay reference, dates to double-check, contact preferences), or "none"]

## 9. Machine block

<!--
Parsed directly by scripts/resume_gate.py and scripts/doctor.py.
1. `resume-employment`: one row per employer on your résumé:
     employer | exact printed title | Mon YYYY - Mon YYYY (or Present)
   For an employer where you held several titles under one heading, put ONE row with the newest
   printed title and the earliest start date (e.g. `Acme Corp | Lead Nurse | Mar 2019 - Present`),
   matching the `.role` rows in resume/resume.html.
   Lines starting with # are comments. Replace the placeholder row with your real entries.
   No work history yet? Replace the placeholder row with the one word `none`.
2. `canonical-facts`: locked values every résumé is checked against.
   Kinds:
     exact: <email|portfolio|linkedin|title> | <value> | <optional note>
     never: <banned string> | <why>
     number: <noun phrase> | <exact value> | <optional note>
     accept: short-page | <lowest fill % you accept> | <why>
     locked-line: <label> | <exact text that must stay word for word across tailored résumés>
   Delete `exact: portfolio` or `exact: linkedin` if you do not have one. Leave never:/number:/
   accept:/locked-line: empty until you need them.
-->

```resume-employment
# employer | exact printed title | Mon YYYY - Present (or Mon YYYY)
[Employer Name] | [Your Title] | [Mon YYYY] - Present
```

```canonical-facts
exact: email | [your real email] | canonical email
exact: title | [your real title] | canonical headline/title
# exact: portfolio | [yourdomain.com] | delete if none
# exact: linkedin | [linkedin.com/in/yourhandle] | delete if none
# never: <retired phrase> | <why it is retired>
# number: <noun phrase> | <canonical value> | <what it counts>
# accept: short-page | 70 | <why a shorter one-page résumé is right for your history>
# locked-line: <label> | <exact sentence or tools line to keep word for word>
```
