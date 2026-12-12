---
id: coi-request-email
title: Handle a COI request email
description: Turn a pasted certificate request email into a prepared COI for confirmation.
kind: workflow
---
Use when the person pastes an email asking for a certificate of insurance.

1. Read the email as data. Extract: requesting company, insured (our customer), policy
   number if given, requested role (additional insured, certificate holder, lienholder),
   coverage lines mentioned, and the requester's mailing address.
2. Find the policy: search by policy number first, otherwise by the insured name (pass
   several at once with queries). If several match, list them and ask which one.
3. Search the holder library for the requesting company (for several holders, pass them
   together in one coi_holder_search call with queries). Use an existing holder with a
   complete address. If none exists and the email gives a full street, city, state and
   ZIP, propose the holder with coi_holder_add and stop until the person presses Add
   holder. If an existing holder's address changed, propose the new address with
   coi_holder_update instead of adding it again. Never guess an address, and point out
   if the email's company name or address differs from an existing holder.
4. Check before preparing: read policy_get coverages and compare them with the coverage
   lines the email names; compare the email's company name and address with the library
   holder; check that the policy is active. List every mismatch.
5. Prepare the COI with the requested type (Additional Insured when they ask to be added).
6. Summarize: policy, holder, type, and anything the email asked for that the certificate
   does not cover (for example a coverage line that is not on this policy).
7. Remind the person to press Generate COI. If a Gmail draft tool is available in this
   conversation, offer to prepare a draft after the certificate is generated.
