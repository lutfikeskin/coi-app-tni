---
id: renewal-check
title: Renewal check for upcoming expirations
description: List policies expiring soon and flag what needs attention.
kind: workflow
---
1. Call policies_expiring with the window the person asked for (default 30 days, up
   to 365). To see only policies still waiting for a renewal, set exclude_renewed.
2. Present a table: policy number, insured, carrier, expiration date, days left,
   responsible agent, and whether a renewal is recorded (renewal_recorded).
3. Flag policies with no responsible agent, no customer, or an expiration within 7
   days and no recorded renewal.
4. To show what changed at a renewal, call policy_compare with policy_id set to the
   renewal (renewed_by_policy_id), not the expiring policy. It lists limits,
   vehicles, drivers, premium and carrier changes from the prior term.
5. A missing renewal_recorded only means no renewal was linked in the application;
   it may still be in progress in Bitrix or with the carrier.
6. Offer to prepare an Expiring policies report if the list is long.
