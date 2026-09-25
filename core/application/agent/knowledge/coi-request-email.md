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
2. Find the policy: search by policy number first, otherwise by the insured name. If
   several match, list them and ask which one.
3. Search the holder library for the requesting company. Use an existing holder with a
   complete address. If none exists and the email gives a full street, city, state and
   ZIP, propose the holder with coi_holder_add and stop until the person presses Add
   holder. Never guess an address, and point out if the email's company name or address
   differs from an existing holder.
4. Prepare the COI with the requested type (Additional Insured when they ask to be added).
5. Summarize: policy, holder, type, and anything the email asked for that the certificate
   does not cover (for example a coverage line that is not on this policy).
6. Remind the person to press Generate COI, then open the job page to download it or
   create a Gmail draft to the requester.
