---
id: policy-change-review
title: Explain what changed on a policy
description: Summarize recorded changes on a policy with dates, sources and limits.
kind: guide
---
1. Identify the policy (use the page context when present).
2. Read policy_history. Group changes by date. For each change give field, before, after,
   source and whether it is canonical_revision or legacy_history.
3. Read policy_get summary for the current values and point out if the latest history
   value differs from the current value.
4. Say clearly that history does not record why a change happened.
