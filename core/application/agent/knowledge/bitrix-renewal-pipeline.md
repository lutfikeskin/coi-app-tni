---
id: bitrix-renewal-pipeline
title: Renewal pipeline check in Bitrix
description: Match policies expiring soon with their Bitrix deals and flag renewals that are stuck or missing.
kind: workflow
---
1. Call policies_expiring with the window the person asked for (default 30 days). Set
   exclude_renewed to leave out policies whose renewal is already recorded.
2. For each policy, read its deal with crm_deal_get (policy_id). Note the stage, the
   stage_status, the responsible agent and when the deal last changed.
3. When the person wants the overall picture rather than one list, count the open deals
   by stage with crm_deal_counts (status open, group_by stage).
4. Flag:
   - a policy whose deal is still in an early stage, such as Waiting for quote, within
     14 days of expiring;
   - a deal not changed for 7 days or more (crm_deal_list with inactive_days 7);
   - a policy with no linked deal, or a deal with no responsible agent.
5. For a flagged deal, check crm_open_activities with deal_id: no open follow-up means
   nobody is chasing it.
6. Answer with the count first, then the flagged deals grouped by what needs doing, each
   with its policy number, customer, expiration date and deal id (#12345).
7. Offer to draft a comment on a stuck deal with crm_comment_prepare, or an Expiring
   policies report when the list is long.
