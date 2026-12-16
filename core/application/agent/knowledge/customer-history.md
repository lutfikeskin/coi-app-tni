---
id: customer-history
title: Customer history
description: A customer's policies and their customer service history, for legacy deals and for the new one-deal-per-policy structure.
kind: workflow
---
1. Find the customer: customer_search in the application first (pass several names at
   once with queries), then crm_customer_search for a customer only in Bitrix. Keep the
   bitrix_company_id or bitrix_contact_id.
2. Policies. Two structures exist:
   - New structure: the customer is one company or contact, and each policy is its own
     deal under it. crm_customer_search with kind any lists the newest 5 deals per
     customer; each policy deal has its New policy #. When more_deals is set there are
     more: say the list is partial instead of counting it as every policy.
   - Legacy: one deal holds several policies. Read the deal with crm_deal_get (or several
     deals at once with deal_ids, never one call per deal) and look at its New policy #
     field: several numbers there mean several policies.
   When asked whether the customer has several policies, check both, and say which
   structure the answer comes from.
3. Customer service history: crm_service_requests with the customer, policy, company or
   contact, status all. Each request has its subject, stage, CSR (responsible) and
   opened date.
4. Recent activity: crm_customer_activity, limit 10.
5. Answer with one line on the customer (policies, last contact), then Policies, Service
   requests (newest first, with stage and CSR) and Recent activity. Write each deal and
   request id as #12345.
