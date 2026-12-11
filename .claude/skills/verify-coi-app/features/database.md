# Database records

Database is where a user browses and edits the agency's records. The Policies, Customers, Pending cancellations, Needs customer assignment and Reports tabs swap content without reloading the shell. A policy record reads by default, and the user edits one section at a time.

## Sub-features

- `db-policies` lists policies in the Policies ledger.
- `db-tabs` swaps between the tabs, keeping the shell and updating the URL.
- `db-customers` lists customers.
- `db-search` finds a policy through Reports, `Search results`.
- `db-record` opens a policy record from the ledger.
- `db-edit` edits a section (policy details), saves it, and shows the saved value in the section and the hero.

## How to get to it (user POV)

- Sidebar: `Database`, which opens the Policies tab.
- Tabs inside Database: `Policies`, `Customers`, `Pending cancellations`, `Needs customer assignment`, `Reports`.
- Dashboard: `View all policies`, `View active policies` and `Open expiration-sorted Database`.
- A policy number link in any ledger or lookup result opens the record.

## Driving it with coi_verify.py

Preconditions:

- `doctor` prints `READY`.
- `E2E-COI-1`, the customer `Ada Lovelace`, and the revision-backed `VERIFY-COI-1` with premium `$1,000.00` are seeded.

Run `coi_verify.py drive database`. It does the following:

- **Policies.** Goes to `<base>/database/policies`. The heading is `Database`, and `#policy-results` has a link named `E2E-COI-1`.
- **Customers tab.** Clicks the `Customers` link.
  - `#customer-results` appears and contains `Ada Lovelace`.
  - The current tab, `#database-tabs a[aria-current="page"]`, reads `Customers`.
- **Search.** Goes to `<base>/database/reports?report=search` and fills the field labeled `Search term` with `E2E-COI-1`. `#report-results` contains the policy, and `#report-summary` says `1 rows`.
- **Open the record.** Back on Policies, clicks the `VERIFY-COI-1` link in `#policy-results`. The record's heading is `VERIFY-COI-1`.
- **Edit and save.**
  1. In `#policy-details`, clicks `Edit policy details` and fills `[name="premium"]` with `$1,234.00`. `[data-section-changes]` reads `1 change`.
  2. Clicks `Save details`. The POST to the record answers 200.
  3. `.policy-section-saved` shows, and `#policy-hero` contains `$1,234.00`.
- **Read back.** After a reload, `#policy-details` still shows `$1,234.00`, and `db.json` holds the stored premium.

## Gotchas

- Only one section edits at a time. While one is open, the other sections' `Edit` links have `aria-disabled`.
- Cancelling an edited section asks for confirmation in a browser dialog. A hand-driven run must accept or dismiss it.
- The legacy seed policy `E2E-COI-1` has no revision history to save against. Edit `VERIFY-COI-1`, as the e2e test edits its own revision-backed fixture.
- The policy ledger has no free-text box of its own. Search goes through `Reports`, `Search results`, or the dashboard lookup.
