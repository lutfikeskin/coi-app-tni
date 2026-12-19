---
id: renewal-follow-up
title: Renewal follow-up in Bitrix (renewals needing work or chasing)
description: Bitrix Renewal-stage deals and the renewal pipeline: renewals expiring soon that still need work, follow-up, or chasing, by days to expiration and which ones nobody is working.
kind: workflow
---
How renewals work here: about two months before a policy expires, its deal is copied into
the Renewal stage and the sales manager is notified. The CSR checks the renewal price and
documents; if the customer wants a new quote, the CSR or the responsible agent quotes it,
possibly with another carrier.

1. Count the open existing-customer deals expiring soon: crm_deal_counts with kind
   existing, status open, expires_from today and expires_to the end of the window (default
   60 days), and group_by stage. Renewal holds copies nobody has started; later stages are
   in progress; Not interested for now is not being worked, so leave it out of the answer.
2. List the first page of deals still in the Renewal stage, soonest expiration first:
   crm_deal_list with kind existing, stage Renewal, the same expiration window and sort
   expiring_soonest (up to 25). Each has its current_policy_number and
   current_expiration_date. When has_more is true, say how many there are in all and
   offer the next page rather than reading every page.
3. Flag:
   - a deal expiring within 30 days that is still in Renewal, Did not answer or Need to
     call back;
   - a deal with no responsible agent;
   - a deal with no open follow-up: check crm_open_activities with deal_ids in one call
     for the urgent deals, never one call per deal.
4. Answer with the count first, then the flagged deals grouped by what needs doing, each
   with its customer, current policy number, expiration date, sales manager and deal id
   (#12345).
5. A policy that was not renewed ends in Expired & Archived; a policy dropped mid-term in
   Canceled policy. For those, use the lost-business skill.
