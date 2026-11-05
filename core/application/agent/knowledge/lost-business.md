---
id: lost-business
title: Canceled and expired policies
description: Policies canceled mid-term and policies that expired without renewing, by period and person.
kind: workflow
---
1. Canceled mid-term: crm_deal_counts with stage Canceled policy. For a period, add
   closed_from and closed_to (Bitrix's close date).
2. Expired without renewing: crm_deal_counts with stage Expired & Archived, with the same
   dates when asked.
3. Per person: add group_by sales_manager or responsible_agent.
4. List them with crm_deal_list and the same filters, newest first. Each deal has its
   current or New policy number and carrier.
5. Answer with the two counts first, then the list or the per-person counts, with deal
   ids (#12345). The tools do not read the cancellation reason; say so when asked.
