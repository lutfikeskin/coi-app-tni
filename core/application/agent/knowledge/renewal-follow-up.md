---
id: renewal-follow-up
title: Renewal follow-up
description: Renewal deals by days to expiration, and which ones nobody is working before the policy expires.
kind: workflow
---
How renewals work here: about two months before a policy expires, its deal is copied into
the Renewal stage and the sales manager is notified. The CSR checks the renewal price and
documents; if the customer wants a new quote, the CSR or the responsible agent quotes it,
possibly with another carrier.

1. Count the open renewal deals expiring soon: crm_deal_counts with kind renewal, status
   open, expires_from today and expires_to the end of the window (default 60 days), and
   group_by stage.
2. List the ones still in the Renewal stage, oldest expiration first: crm_deal_list with
   kind renewal, stage Renewal and the same expiration window. Each has its
   current_policy_number and current_expiration_date.
3. Flag:
   - a deal expiring within 30 days that is still in Renewal, Did not answer or Need to
     call back;
   - a deal with no responsible agent;
   - a deal with no open follow-up: crm_open_activities with deal_id.
4. Answer with the count first, then the flagged deals grouped by what needs doing, each
   with its customer, current policy number, expiration date, sales manager and deal id
   (#12345).
5. A policy that was not renewed ends in Expired & Archived; a policy dropped mid-term in
   Canceled policy. For those, use the lost-business skill.
