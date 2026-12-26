# Outreach handover format (LOCKED)

Use this layout for every outreach handover. `scripts/outreach_bundle.py` generates the two files. Change its `render()` and `render_dms()` layouts together with this file.

## Delivery

Run `python3 scripts/outreach_bundle.py` after the checks in `/outreach` stage 6. Give the user the full paths printed by the generator. Use the files written for the current batch.

- `pipeline/outreach-bundle-<date>.md` holds connection notes for people who have yet to receive one. An existing first-degree contact gets a direct message here.
- `pipeline/outreach-bundle-dms-on-accept.md` holds direct messages for after acceptance. Its optional third part holds messages for people without a LinkedIn profile on record.

Each message has its own fenced code block. Copy the text inside the block to preserve the blank lines between paragraphs. The files are disposable copies of `referrals.md`. Record sends in the shared records through `/outreach` stage 8.

## Structure

### Send file

Start with `# Connection notes (<date>)`, the company and person counts, and short instructions for copying a note, reporting acceptances and logging sends. Include the InMail default and pacing. Give any credit balance or link caveat in the handover message.

Use a company heading and a line with the job ID where available and the company's pacing. Number the people within each company. Put the profile, reason for contact and any `InMail: YES` marker above the message.

````markdown
---

# <Company>: <Role>
**<Req or job ID>** · <basket and pacing>

## 1. <Full name>
**Profile:** <recorded profile>
**Why:** <specific reason for contact>

**Connection note:**
```
<verbatim note>
```
````

For a first-degree contact, put the first-degree instruction above `**Message:**` and use the direct message in the block. Give the reason for any InMail recommendation from the person's record.

### Direct message file

Start with `# DMs for after people accept (<date>)`, the counts for Parts 1 and 2 and the path to the send file. Use a divider before each part and these headings in order.

1. `# Part 1: note already sent, waiting on accept`
2. `# Part 2: not contacted yet (send the note first)`
3. `# Part 3: no LinkedIn on record (send by email or phone, no connection step)` when applicable.

Within each part, use `## <Company>: <Role>` and `### <Full name>`. Include the profile, reason for contact and any applicable InMail marker. For Parts 1 and 2, show the note's send state above the direct message.

````markdown
## <Company>: <Role>

### <Full name>
**Profile:** <recorded profile>
**Why:** <specific reason for contact>

*Your note already went out.*

**DM:**
```
<verbatim message with paragraph breaks>
```
````

For Part 2, use `*Note not sent yet (it is in the send file).*` For Part 3, use `**Message:**` and the available contact route. Give the user the matching direct message when they report acceptance. Read it word for word from the current file or `referrals.md`.

## Two markers in referrals.md

- `Req: none on posting` records an opening without a requisition or job ID.
- `Profile: <other profile or staff-page URL>` or `Profile: none found (where you looked)` records a person with no LinkedIn on record. The handover names the gap and the available route. The person's block carries the message alone.

## Checks at delivery

Follow `.claude/rules/application-protocol.md` §13.6 for the message requirements and `/outreach` stages 6 and 7 for checks and delivery. Include the exact `NOT checked:` line, any unresolved user checks and the reasons for exclusions. Close with a request to report each send so the agent can log it.
