---
description: "Review pending outreach, research people, draft messages and prepare files for you to send. Give one or more dossier paths to choose companies, or a person's name and a dossier to work on one thread."
---

# /outreach

Use this command for referrals, follow-ups and replies. You choose whom to contact and send the messages yourself. Use `/wave` for applications and forms.

- `/outreach` checks all pending work, brings live replies forward and asks which companies to research.
- `/outreach applications/<slug> ...` researches and drafts for the named dossiers only, then prepares their handover.
- `/outreach "<person>" applications/<slug>` runs stages 4 through 6 for that person only.

A dossier is a job's folder under `applications/`. Run scripts from the repo root. Replace `<dossier>` with the full repo-relative folder path.

Follow `.claude/rules/application-protocol.md` §13.6 for outreach and §13.7 for pacing. Claude Code loads the protocol on application paths. Codex reads it in full before starting and reads `.claude/rules/records-format.md` before writing records.

## Where outreach stands

The queue is calculated from these shared records each time.

| Record | What to look up |
|---|---|
| `applications/<slug>/referrals.md` | People, evidence and message text for the opening |
| `pipeline/sent-ledger.md` | Messages the user actually sent |
| `pipeline/tracker.html` | Application status and NETWORK relationships, replies and next actions |
| `pipeline/inmail-ledger.md` | Credits, if the user tracks them |

Use `scripts/outreach_queue.py` for the current queue. Keep working notes in the session scratchpad. The generated handover files are disposable copies. Record changes in the shared records as they happen.

## The pipeline

### 0. Resume point

Check setup as in `/wave` stage 0a. If the required files are empty, offer `/setup` before drafting. Read `ops/HANDOFF.md` and `ops/STATE.md` where present. Run `python3 scripts/records_check.py` and `python3 scripts/outreach_queue.py`.

Compare the last handover with the sent ledger. Ask once about any messages handed over whose send status is unclear. Hold those people out of a new send until the user confirms. Use the shared records for the current state.

### 1. Derive the queue

Run `python3 scripts/outreach_queue.py` again after any reconciliation. Work in this order.

1. `REPLIED` threads needing a decision or reply.
2. `FOLLOW-UP-DUE` threads.
3. `READY-TO-SEND` messages.
4. `NEEDS-DRAFT` people.
5. `NO-ROSTER` applications.
6. `FIRE-ON-ACCEPT` messages waiting for the user to confirm acceptance.

Show the user the live threads first. Give them the names awaiting acceptance so they can report any changes. Use their confirmation or a screenshot they provide for connection and reply state.

### 2. Holds and scope

Apply the requested scope to the live queue. Quote any hold the script reports and ask the user once whether to lift it. Keep the affected work on hold until the user lifts it or the recorded condition clears. Check the tracker for closed roles and live hiring processes before drafting cold outreach.

For a named person, resolve the person and opening against the dossier. If there is no verified record for that person, ask for the missing source or identifying detail before drafting.

### 3. Research the chosen companies

For bare `/outreach`, show `NO-ROSTER` ranked by live interviews first, then the most recent applications. Give the company, role and dossier path. Ask once which companies the user wants researched. Continue the other eligible work while waiting. For explicit dossier paths, use those choices directly.

Give one `dossier-worker` each selected dossier. Include `CLAUDE.md` §0.1 in the brief and point to §0.2. Limit writes to that dossier's research files. If agents are unavailable, carry out the research yourself before drafting.

Identify the person responsible for the hire and look for five to eight relevant people where the evidence supports that many. Check public staff pages, professional publications, talks and other work the person can be identified with. Save the exact public source material under `sources/`. Use web search results or user-provided records for profile links. Follow the account rule in `CLAUDE.md` §0.2.

Return the roster with each person's role, reason for contact, profile record and paths to the stored evidence. Mark an unsupported attribution `UNVERIFIED` and leave the slot open. Pass the roster to the writer. For an active interview, use the existing thread and the user's direction on contact.

### 4. Draft

Use one `writer` per dossier, up to three at a time. Without agents, do the same work in order. The main chat keeps the scope, holds, gates and handover.

The writer runs:

```sh
python3 scripts/writer_packet.py <dossier> --mode prose
```

Read every packet part together. Check the current facts in `knowledge-base/00-facts.md`, the user's recorded preferences in `knowledge-base/11-preferences-and-conventions.md` and the relevant material in `knowledge-base/18-in-your-own-words.md`. Follow `knowledge-base/17-writing.md` for voice. Add the recipient's stored work and the exact thread where applicable. Use the packet's role facts for the opening.

Write the roster and copy in `referrals.md` under `## The messages`. Use one `###` block per person. Put a specific reason for contacting them in the heading so it travels with the handover. Use the opening's exact title and job ID in the file heading where available. Check the current map and refresh drafts that predate it.

Use the message structure in `.claude/rules/application-protocol.md` §13.6. For each recipient, identify the evidence about their own work, the user's relevant work or useful contribution and the one action requested. If the recipient decides this hire, flag the request for consideration for the user's review. Where the user has a relevant public work page, check the link against the current record. Where there is no page, use a specific contribution the user can offer.

Record the sentence sources and the evidence for the recipient under `## Grounding`. For an attribution that needs the user's eyes, use `OPERATOR-VERIFY:` with the exact point to check. Leave incomplete research marked `NOT DRAFTED` until it supports a message.

Use this person block for a new contact with a profile on record.

````markdown
### 1 · <Full name>: <specific reason for contact>

Profile: <recorded profile URL>
Req: <exact ID or none on posting>

**Connection note (<count> chars):**
```
<note under 300 characters>
```

**Direct message · Use InMail: <YES/NO>** (<one-line reason>)
```
<message with blank lines between paragraphs>
```
````

For an existing first-degree contact, mark `1st-degree` in the heading and use the direct message only. For a person without a LinkedIn profile on record, use their other profile or staff page, or `Profile: none found (where you looked)`. Use `**Message:**` and the available contact route. Omit the connection note and InMail verdict. For a posting with no job ID, use `Req: none on posting`.

Keep the exact copy in the dossier. Return the names drafted, source references, unresolved checks and gate results.

### 5. Follow-ups and replies

Give the `writer` the stored thread and the stage 4 packet. Use the latest reply, the user's intended next step and any date or commitment already agreed. A reply email has **one ask**. If the thread needs a decision from the user, bring it forward with the draft.

For silence, check `FOLLOWUP_DAYS` in `scripts/config.py` and the thread's history. The default is one nudge after at least four days. Respect any recorded thread-specific override. Keep the nudge tied to the original request. A pending connection request waits for acceptance. A replied thread gets a reply or a recorded next action.

Store the draft with the thread in the dossier's `correspondence/` using `.claude/rules/records-format.md` section 8. Keep the original sent copy intact. Run stage 6 before offering the draft.

### 6. Gates

For every touched dossier, run the checks below. Use the exact text of each message, including each follow-up and reply, for the last check.

```sh
python3 scripts/outreach_format.py "<dossier>/referrals.md"
python3 scripts/verify_claims.py "<dossier>"
python3 scripts/voice_check.py --text "<each message>"
```

Check the actual person blocks, including any research-only entries the format check skipped. Read the source references and outstanding `OPERATOR-VERIFY:` items. Quote the `verify_claims` `NOT checked:` line verbatim in the handover.

Send a named fact or phrase finding back to the writer for correction and rerun the affected checks. Hold back failing copy and name the reason. A missing source or an unreadable result needs resolution before release.

### 7. Hand over

Use `.claude/outreach-handover-format.md` and generate the two files with:

```sh
python3 scripts/outreach_bundle.py
```

For a check without writing, use `python3 scripts/outreach_bundle.py --status`. For selected companies, pass `--dossiers-file <list.txt>` with one eligible dossier path per line in a session scratch file. Check the selected paths against the live queue first. Pass held folder names with `--hold <slug> ...` where needed.

The generator checks the dossiers again and excludes failing copy. Read `READY`, `NOT READY` and the actual `WROTE` lines. Give the full paths of the files written this run. If nothing was written, report the reasons and offer to fix each one. Check the generated blocks against the latest send records and holds before offering them.

Explain the company pacing from `BIG_COMPANIES` and `SMALL_BASKET_CAP` in `scripts/config.py`. Count today's sends from the ledger. Treat unknown company size as small. Give the reason for each InMail recommendation and the recorded balance if available.

For confirmed acceptances, read the matching direct messages verbatim from the on-accept file or `referrals.md`. Identify people with no LinkedIn on record and give the verified alternative route. Hand over gated replies and nudges from the stored thread drafts, with the recipient and channel. Give the user the ledger details ready for confirmation.

### 8. Log what the user sends

When the user reports a send, append the actual date, recipient, company, channel, message reference, copy state and sender to `pipeline/sent-ledger.md`. Use `.claude/rules/records-format.md` sections 2 through 5 for the NETWORK update, follow-up state and any credit change. Correct a mistaken ledger entry with a new row.

For a reply, store the supplied screenshot or text in the dossier, update NETWORK and record who owes the next action. For an acceptance, update the relationship and bring forward the gated message. Record each event in the same turn and follow `CLAUDE.md` §10 for the batch.

### 9. Close

Run `python3 scripts/outreach_queue.py` again. Use the current counts and next action in `ops/HANDOFF.md` following the `/wave` template. Update the top of `ops/STATE.md` and add one line to `ops/log/activity.md` in the user's configured time zone. Run `python3 scripts/records_check.py` and follow the user's recorded commit and push choices.

## The walls

- Follow `CLAUDE.md` §0.2 for accounts and `.claude/rules/application-protocol.md` §13.8 for session scope. The user handles sends, acceptance checks and account access.
- Keep closed dossiers read-only. Use the recorded relationship and the user's direction for an active hiring process.
- Keep tooling and tracker changes in `ops/DEBT.md` for maintenance. Correct a false outgoing claim before handing over the affected message.
- Use the live queue and the current records. Route application work to `/wave`.
