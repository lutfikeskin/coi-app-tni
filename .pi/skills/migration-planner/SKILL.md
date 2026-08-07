---
name: migration-planner
description: Creates one bounded extraction-migration task packet from Explorer evidence without editing files. Use after Explorer; always stop for explicit user approval before Worker.
---

# Migration Planner (Pi)

Invoke the project agent `migration-planner` (see `.pi/agents/migration-planner.md`).
Canonical instructions: `.agent/agents/MIGRATION_PLANNER.md`.
Packet template: `.agent/agents/contracts/TASK_PACKET_TEMPLATE.md`.

For the full plan sequence, prefer `/extraction-milestone-plan <milestone>`.

Produce exactly one packet, state the approval gate, and stop. Do not implement.
