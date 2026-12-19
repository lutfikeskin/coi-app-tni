---
id: bitrix-questions
title: How our Bitrix works, and which tool answers what
description: The agency's Bitrix pipelines, stages, deal kinds and people, and which tool answers which question.
kind: guide
---
Pipelines and stages.
- General holds the policy work. Its stages, in order: New, Renewal, Did not answer,
  Need to call back, AOR sent, Signed AOR, Sold AOR, Collecting documents, Waiting for
  quote, Quoted, Waiting for the agent call, Waiting for customer decision, Creation of a
  policy after payment, then Sold policy (won), Rejected (lost), Canceled policy, Not
  interested for now and Expired & Archived (policies that did not renew).
- Customer Service holds one deal per customer request: New, Need to call back, In
  process, Presenting updates, then Successfully completed or Fail.

Deal kinds (kind on the deal tools).
- policy: a sold policy, with a New policy #.
- existing: an existing customer's deal, with the current Policy # and no New policy #
  yet. About two months before a policy expires, its deal is copied into the Renewal stage
  and the sales manager is notified; those copies are existing deals, but so are most deals
  in Not interested for now. For renewals, use the Renewal stage, not the kind alone.
  current_policy_number and current_expiration_date are the customer's current policy.
- lead: no policy number at all.

People. Each takes "me", part of a name, or a Bitrix user id.
- sales_manager: the deal's Responsible, the CCM.
- responsible_agent: the agent on the deal; with the CSR, quotes the renewal.
- back_office: the Responsible backoffice.
- responsible on a service request: its CSR.
- Staff first, customers second: when a question about deals, quotes, renewals, service
  requests, tasks or counts names a person, treat the name as a staff member first (a staff
  name maps to many deals by role, while a customer name usually maps to one company's few
  deals). Pass it to the role field of crm_deal_counts / crm_deal_list (sales_manager,
  responsible_agent, back_office), crm_service_requests / crm_service_request_summary
  (responsible), or crm_open_activities (responsible); those tools resolve names among
  Bitrix's active staff and the people this application knows. When the question does not
  say the role, count or list per role (one call per role, or group_by where it fits) and
  report each role that has deals. Only when no staff member matches (the tool's
  unknown-person refusal), search customers (customer_search, then crm_customer_search).

Which tool for which question.
- One deal by policy number or title: crm_deal_search with query (kind any also finds the
  renewal copy carrying the same number in its current Policy #), then crm_deal_get (or
  several deals at once with deal_ids). For several policy numbers, pass them all in one
  crm_deal_search call with policy_numbers, never one call per number.
- "How many": crm_deal_counts, with group_by for one count per stage, person, carrier or
  month. "Which": crm_deal_list. Never count by listing.
- Renewals by expiration: stage Renewal with expires_from and expires_to, sorted
  expiring_soonest.
- Quoted but not moved to Quoted: quoted_not_moved.
- Follow-up tasks: crm_open_activities (tasks on deals are to-dos; pass several deals at
  once with deal_ids), overdue_only and by_responsible for overdue tasks per person.
  due_from and due_to limit the deadline to some days; with overdue_only, the tasks due
  then and missed ("missed this week").
- Service requests: crm_service_requests lists them, for one customer, or across the
  agency by subject, stage, status, created dates, CSR or unassigned. Part of a subject
  is enough: cancel finds Cancel Policy, Pending Cancel and the cancelation forms. Each
  request has its title (usually the customer's name) and contact.
  crm_service_request_summary counts them, between created or closed dates.
- What was done for a customer: crm_customer_activity. One deal: crm_deal_timeline.

Answering.
- Write each deal and service request id as #12345 so its link appears.
- Say which filters were applied, and when a count left groups out.
