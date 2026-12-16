---
id: fmcsa-check
title: Check a motor carrier on FMCSA
description: Look up any motor carrier's alerts, Motus and legacy authority, out-of-service orders, revocations, SMS safety BASICs, fleet, MCS-150 freshness, and insurance filings with fmcsa_carrier, and compare with our book when matched.
kind: workflow
---
1. Call fmcsa_carrier with the strongest identifier the person gave:
   - Pass dot_numbers or mc_numbers for up to 10 carriers in a single call (never one call per carrier).
   - Pass name (and optional two-letter state) when checking a prospect or carrier by company name.
   - Pass policy_ids (up to 10) or customer_id when checking carriers already on our book. If the person named a policy number or customer, find the id with policy_search or customer_search first.
   - If a policy or customer has no stored USDOT or MC number, report that plainly and ask for the carrier's DOT or MC number. Never guess it.
2. Lead with any alerts on the carrier before other details:
   - Active out-of-service orders, revocations, Inactive or Withdrawn authority in Motus or legacy L&I, insurance on file below the required minimum, cancellation dates on filings, undeliverable mail, and SMS BASIC alerts.
3. Summarize the FMCSA records concisely (and note plainly if any FMCSA dataset was temporarily unavailable so the answer is partial):
   - Registration and authority: report both Motus (FMCSA's new registration system, updated daily) and legacy L&I Carrier (updated daily) — USDOT, MC/dockets, authority types and status, pending applications or revocations, required vs on-file BI&PD/cargo/bond insurance, legal/DBA name, and address. When Motus and legacy disagree on status, show both statuses and each source's data date instead of silently picking one.
   - Enforcement and safety: active out-of-service orders (date and reason) plus rescinded count, revocation history (type and effective date), and SMS safety totals (inspections, driver/vehicle OOS inspections, and any BASIC currently in alert with its measure).
   - Census profile (SMS Census file, updated monthly): operation scope (Interstate vs Intrastate), fleet size (power units and drivers), hazmat/passenger flags, physical address, contact phone/email, and MCS-150 date (flag it when older than 24 months).
   - Insurance filings (combined legacy and Motus, deduplicated, newest first): insurer, form code and label, source (legacy or Motus), policy number, limits, effective date, and highlight any filing with a cancellation date set.
4. Report our-book cross-checks whenever the carrier matches one or more of our policies:
   - Flag legal name mismatches (distinguish a DBA match from a real mismatch).
   - State whether our policy number appears on file, whether a cancellation date is filed on our policy, and whether a different insurer is on file (comparing against in-force policies across both legacy and Motus filings). If both filings datasets were unavailable, say filings could not be checked rather than claiming none are on file.
   - Compare FMCSA carrier operation scope with our recorded operating radius when available.
   - For prospects not on our book, state that no matching policy is on our book.
5. Always state each FMCSA source's data-as-of date from the tool result and note that FMCSA open data can lag. Never treat FMCSA filings as proof of active coverage or a substitute for a binder, policy, or certificate of insurance.
