---
name: outreach
description: Run /outreach for referral research, message drafts, follow-ups, replies and handover. Accept a person and dossier or a list of dossier paths.
---

# Outreach

Read `.claude/commands/outreach.md` and `.claude/rules/application-protocol.md` in full. Use the command's order and the protocol's §13.6 and §13.7. Read `.claude/rules/records-format.md` for entries and `.claude/outreach-handover-format.md` for delivery.

In Codex or Claude Code without the Workflow tool, follow these steps by hand.

1. Resume from the shared records. Derive the queue as directed by `/outreach`. Apply holds and the requested scope. For a bare command, rank the `NO-ROSTER` entries and ask which companies to research. For `applications/<slug> ...`, use those dossiers. For a named person and dossier, use the command's narrow drafting and checking steps.
2. Use `.claude/agents/dossier-worker.md` for public research. Give each worker one dossier, `CLAUDE.md` §0.1 and §0.2, and explicit writable paths within that dossier. Save the exact sources and return the roster paths. Use the user's supplied text or screenshots for social account information.
3. Use `.claude/agents/writer.md` for one drafting pass per dossier. Run `python3 scripts/writer_packet.py applications/<slug> --mode prose` and read every part together with `knowledge-base/00-facts.md`. Write `referrals.md` in the command's format. For a follow-up or reply, read the stored thread first. Apply the writing and correction rules in §13.3.
4. Run the command's checks on each changed dossier. Use `python3 scripts/outreach_format.py applications/<slug>/referrals.md`, `python3 scripts/verify_claims.py applications/<slug>` and `python3 scripts/voice_check.py --sendable <message-file>` on the sendable text. Resolve factual or named-phrase findings before delivery.
5. Run `python3 scripts/outreach_bundle.py` with the command's scope and holds. Read its fresh results and give the user the applicable copy and reasons for any exclusions. Follow §13.6 for timing, account access and confirmed sends.
6. Reconcile the records, derive the queue again and close as directed by `/outreach`.

This skill authorizes bounded research and writing agents within the host's concurrency limit. Keep the queue, holds, final checks and handover in the main session. With no collaboration agents, perform each role yourself in order. Keep application work in `/wave`.
