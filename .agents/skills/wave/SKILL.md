---
name: wave
description: Run /wave to find, rank, prepare, review and fill job applications. Also use for crawl, map, letter, fill, prep and master-review requests.
---

# Wave

Read `.claude/commands/wave.md` and `.claude/rules/application-protocol.md` in full before acting. Follow the command's mode, order, limits and handoff template. Read `.claude/rules/records-format.md` for shared records.

In Codex or Claude Code without the Workflow tool, carry out the same stages by hand. This skill authorizes bounded collaboration agents when available. Give each worker one dossier, `CLAUDE.md` §0.1 and §0.2, and explicit writable paths. Keep ranking, decisions, browser state and handover in the main session. With no collaboration agents, perform the roles yourself in order.

1. **Resume.** Check the three required knowledge-base files in step 0a. If they are still templates, offer `/setup` and stop. Otherwise resume from the records in §13.8.
2. **Crawl when due or requested.** Run `python3 pipeline/job-crawler/discover.py --sweep` and `python3 pipeline/job-crawler/discover.py --queries`. Search the web for the queries and feed every result URL, one per line, to `python3 pipeline/job-crawler/discover.py --urls -`. Use `--company` for employers the user names. Run `python3 pipeline/job-crawler/crawl.py --write`. Report the sources and counts from its JSON. Search employers' own career pages and wider title and location searches. Add live postings the crawler missed as tracker `lead` rows under the command's step 1. Any employer or board can be added.
3. **Rank.** Use `.claude/agents/dossier-worker.md` for triage and uncertain openings. Check liveness and run `python3 scripts/seniority_gate.py --jds <files>` on the postings. Apply §13.4 to the results and confirm the targets.
4. **Build.** Read `.claude/workflows/dossier-build.js` for stages 3 through 6. Run `python3 scripts/fill_ready.py master`. Start from the dossier template, save the live posting and form snapshot, number the fields and record the cover slot. Check seniority and scan the posting and snapshot. Save research and complete the pre-send check. Run `python3 scripts/scaffold.py applications/<slug>` and update the dossier index.
5. **Map and tailor.** Run `python3 scripts/writer_packet.py applications/<slug>` and read every part. Run `python3 scripts/scaffold.py applications/<slug> --gaps`. Complete the requirement map and tailoring trace. Use `.claude/agents/dossier-writer.md` for the résumé, render the PDF and check it with `scripts/resume_gate.py` and `scripts/verify_claims.py`.
6. **Choose the story and write.** Run `python3 scripts/writer_packet.py --told applications/<a> ...` on the relevant dossiers and inspect the earlier work. Use §13.3 to choose the evidence. Give `.claude/agents/writer.md` all parts from `python3 scripts/writer_packet.py applications/<slug> --mode prose`. Prepare the numbered answers, sentence sources and any applicable cover. Render the files and run `python3 scripts/fill_ready.py gates applications/<slug> --writing`.
7. **Review.** Invoke the `application-review` skill for command stage 6. For `master-review`, use its master mode and pass `full: true` only on request.
8. **Fill.** Follow §14.0 and command stage 7. Start with `python3 scripts/doctor.py --fill` and inspect the actual tool list. In Codex, the project browser entry is in `.codex/config.toml`. Use the printed restart steps if needed. Assign `.claude/agents/form-filler.md` per form. Pass the whole `scripts/form_blanks.js` file as the `function` argument to `evaluate_script`. Keep the main session responsible for work-authorization read-back, the final tab checks and the verified count.
9. **Close.** Use the command's submission and close steps, including the handoff record. For a limited mode, run only its requested work and applicable checks. Use `/wave prep` for interview research and `/outreach` for messages, each on demand.
