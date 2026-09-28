---
id: renewal-check
title: Renewal check for upcoming expirations
description: List policies expiring soon and flag what needs attention.
kind: workflow
---
1. Call policies_expiring with the window the person asked for (default 30 days).
2. Present a table: policy number, insured, carrier, expiration date, days left,
   responsible agent.
3. Flag policies with no responsible agent, no customer, or an expiration within 7 days.
4. For a renewed policy, call policy_compare to list what changed from the prior term
   (limits, vehicles, drivers, premium, carrier).
5. Offer to prepare an Expiring policies report if the list is long.
