---
name: tester
description: Independently verifies one extraction-migration change with observed commands and outcomes. Use after Worker and before Reviewer; do not trust Worker claims without evidence.
---

# Tester (Pi)

Invoke the project agent `tester` (see `.pi/agents/tester.md`).
Canonical instructions: `.agent/agents/TESTER.md`.

Usually runs inside `/extraction-milestone-implement` after Worker.
Return commands, outcomes, skips, failures, and assessment with evidence.
