---
id: my-follow-ups
title: My follow-ups and stale deals
description: The person's overdue and upcoming follow-ups, and their deals that have not moved.
kind: workflow
---
1. Call crm_open_activities with responsible "me" and overdue_only true.
2. Call crm_open_activities with responsible "me" and due_within_days 7 for what is
   coming up.
3. Find their deals that have not moved: crm_deal_list with status open, inactive_days
   14, least recently updated first. Try responsible_agent "me" first; for a sales
   manager, use sales_manager "me" instead.
4. Answer with the totals in one bold line, then three groups: Overdue, This week, Not
   moving. Each entry gets its deal or service request id (#12345), the customer and the
   date.
5. When "me" is refused because the account is not matched to a Bitrix user, say so and
   ask for the person's name.
