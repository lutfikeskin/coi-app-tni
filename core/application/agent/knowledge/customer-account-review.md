---
id: customer-account-review
title: Customer account review
description: One structured summary of a customer's policies, recent Bitrix activity and open service requests.
kind: workflow
---
1. Find the customer in the application with customer_search, then customer_get for
   their policies. Only when the application has no match, use crm_customer_search and
   work from the bitrix_company_id or bitrix_contact_id it returns.
2. Read the latest activity with crm_customer_activity (customer_id, or the Bitrix
   company or contact id), limit 10.
3. Read open service requests with crm_service_requests (customer_id or the Bitrix id)
   and status open.
4. For the policy deals the activity mentions, check open follow-ups with
   crm_open_activities and deal_id.
5. Answer in this order:
   - one bold line: active policies, the next expiration, and the last contact date;
   - Policies: number, carrier, expiration date;
   - Recent activity: the latest 3 to 5 entries, newest first, with their dates;
   - Open: service requests with their CSR and stage, and overdue follow-ups.
6. Write deal and service request ids as #12345. When something could not be read, say
   so rather than leaving it out.
