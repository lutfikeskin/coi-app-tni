---
name: reviewer
description: Independent adversarial review of one extraction-migration change. Use after Tester for merge readiness; never self-approve Worker output.
---

# Reviewer (Pi)

Invoke the project agent `reviewer` (see `.pi/agents/reviewer.md`).
Canonical instructions: `.agent/agents/REVIEWER.md`.
Finding schema: `.agent/agents/contracts/REVIEW_FINDING_SCHEMA.md`.

Usually runs inside `/extraction-milestone-implement` after Tester.
Remain read-only. Verdict must be `ready`, `changes_required`, or `blocked`.
