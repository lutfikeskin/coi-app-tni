---
name: principle-prove-it-works
description: "Apply after completing a task, before declaring done. Verify against the real artifact (run the feature, read the actual value, inspect the diff), not a proxy, self-report, or 'it compiles.'"
---

# Prove It Works

Verify every task output by checking the real thing directly. Do not infer from proxies, self-reports, or "it compiles."

**Why:** Unverified work has unknown correctness. Indirect verification (file mtimes, output freshness, agent self-reports, cached screenshots) feels cheaper than direct observation. Acting on a wrong inference costs far more than checking the source.

Check the real thing, not a proxy:
- Check process liveness directly, not indirectly through derived state
- Read the actual value, not a cached or derived representation
- When verification fails, suspect the observation method before suspecting the system

## Script the check when you can

The strongest proof is a deterministic script that re-runs the same comparison, not a one-time eyeball. Write the script, run it, and keep its output as an artifact a reviewer can re-run instead of trusting your word.

Keep the artifact visible for the human: put its output in your final message or a scratch file, and commit it only when the trail has to stay auditable (a large port or migration).

## In this repository

- A behavior change is proven by a test that fails without the change and passes with it. Run it both ways when you can.
- Run the focused tests for what you touched, then `python -m pytest tests/ -q --ignore=tests/test_accuracy.py --ignore=tests/e2e`, and `python -m ruff check` / `ruff format --check` on the changed files.
- For a page or HTMX change, drive the real app: the Playwright suite in `tests/e2e/`, or a project verification skill under `.claude/skills/verify-*/` if one exists (`/create-verification-skill` makes one).
- Never call a live AI provider to prove a change without the maintainer's go-ahead.
- Report exactly which checks ran and which were skipped.
