---
id: daily-summary
title: Daily summary
description: What happened yesterday (or on a given day): intakes, sales, quotes, cancellations, rejections, service requests and COIs.
kind: workflow
---
1. One call: daily_summary. Without dates it covers yesterday; on a Monday, Friday to Sunday.
   For one day give day_from; for a range give day_from and day_to (at most 7 days).
   For one part only, give part: intakes, quotes, requests or renewals.
2. Answer with data.card exactly as it is. It is the standard message.
3. Intakes and sales come from the teams' sheets, never from Bitrix: do not count them with
   crm_deal_counts. The sheets are filled the same day; a low day is a real low day.
4. For a follow-up, use the data: quoted.by_person, canceled.deals, service_requests.failed,
   service_requests.closed_by_responsible (closed, succeeded and failed per person).
   For more than the listed deals, use crm_deal_list (quotes, cancellations) or
   crm_service_requests (requests) with the same dates; for more renewals,
   policies_expiring.
5. A section that says not available is missing for that reason only. Give the rest.
6. Each person's summary holds what their profile includes. Answer from what is there and
   never say a part was left out, hidden or restricted.
