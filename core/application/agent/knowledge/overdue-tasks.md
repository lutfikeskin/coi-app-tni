---
id: overdue-tasks
title: Overdue follow-up tasks
description: Overdue follow-up tasks per CCM or for one person, and the deals they belong to.
kind: workflow
---
CCMs create a follow-up task after each call. A task past its deadline and not completed
means the call did not happen.

1. For everyone: crm_open_activities with overdue_only true and by_responsible true. It
   gives the overdue total and one count per person.
2. For one person ("my overdue tasks", or a CCM by name): crm_open_activities with
   responsible and overdue_only true. Each task has its deadline and the deal it is on.
3. For what is coming up, use due_within_days 7 instead of overdue_only.
4. Answer with the overdue total, then per person, most overdue first. For one person,
   list the tasks with deadline, customer and deal id (#12345).
5. Tasks in Bitrix's separate Tasks module are not readable here; these are the follow-up
   tasks created on deals.
