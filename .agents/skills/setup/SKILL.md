---
name: setup
description: Lead first-run setup or resume an incomplete setup. Use when the knowledge base is empty, the user asks to get started, or scripts/doctor.py reports setup blockers.
---

# Setup

Read `.claude/commands/setup.md` in full and follow its steps in order. Use the text after the setup request as input. In Codex, read `.claude/rules/application-protocol.md` before working on the résumé, knowledge base or tracker.

1. Run the initial health check and inspect the three required files. Reuse answers already on record.
2. Read the résumé with the available file tools. For a PDF or Word file, use a document reader when plain text extraction fails. Ask for pasted text only if the file remains unreadable.
3. Follow the command's questions, file updates, discovery, confirmation and checks. Carry out each step yourself when the Workflow tool is unavailable. Ask for approval before installing Python packages.
4. For the browser, check the `[mcp_servers.chrome-devtools]` entry in `.codex/config.toml` and the actual session tool list. Codex loads project configuration for a trusted project. If the tool is missing, give the Codex steps printed by `python3 scripts/doctor.py --fill`. After restart, confirm that the browser tool appears.
5. Give the setup handover and offer `/wave`. Leave application and outreach sessions for the user's next request.
