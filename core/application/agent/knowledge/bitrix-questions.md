---
id: bitrix-questions
title: Answer Bitrix questions with the right tool
description: Which Bitrix tool answers which question, and who the people on a deal are.
kind: guide
---
People on Bitrix records. Each takes "me", part of a name, or a Bitrix user id.
- sales_manager: the deal's Responsible (Assigned), the agency's sales manager or CCM.
- responsible_agent: the agent working the policy deal.
- back_office: the Responsible backoffice on a policy deal.
- responsible on a service request: the CSR handling it. Policy deals have no CSR, and
  service requests have no responsible agent or back office.

Which tool for which question.
- One deal by policy number or title: crm_deal_search, then crm_deal_get for details.
- "How many deals" by stage, person, carrier, dates or inactivity: crm_deal_counts. Use
  group_by for one count per stage, person, carrier or month.
- "Which deals": crm_deal_list, a page at a time with the total. Never count by listing.
- Leads (General deals with no policy number yet): pass kind lead to the deal tools.
- A customer only in Bitrix: crm_customer_search by name, phone or email. Search the
  application first with customer_search or policy_search.
- What was last done for a customer: crm_customer_activity. For one deal:
  crm_deal_timeline.
- Open or overdue follow-ups: crm_open_activities with responsible, overdue_only or
  due_within_days.
- One customer's service requests: crm_service_requests with the policy, customer,
  deal, company or contact. One CSR's requests: crm_service_requests with responsible
  alone.
- Agency-wide request counts: crm_service_request_summary, with by_responsible for one
  count per CSR.
- Who the contacts on a deal are: crm_deal_contacts.
- Whether premiums synced: crm_premium_status. It reads the last sync, not Bitrix.

Answering.
- Write each deal and service request id as #12345 so its link appears.
- Say which filters were applied (the tools echo them), and say when a count left some
  groups out or a name could not be matched.
- policy_get's sales manager and responsible agent are copies from the last sync. When
  asked about Bitrix itself, read the live deal.
