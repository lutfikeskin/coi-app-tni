# Create a COI

Create COI lets a user pick a policy and a certificate holder, watch an ACORD certificate preview update as they edit, and download the certificate. Downloading records the holder as an additional interest on the policy and records one document issuance.

## Sub-features

- `coi-open` opens the three-step page from each entry point.
- `coi-policy` chooses a policy through the searchable policy combobox.
- `coi-holder` chooses a holder from the holder library combobox.
- `coi-preview` renders the draft certificate preview after policy and holder are chosen, and re-renders on edits.
- `coi-download` downloads the certificate PDF with the chosen insured and holder.
- `coi-record` records the holder as an additional interest and writes one issuance row.

## How to get to it (user POV)

- Sidebar: `Create Documents`, then `Create COI`.
- From Customer Detail, choose `Create Combined COI` for a customer with multiple active policies or `Create COI` for a single active policy. The customer entry point is `<base>/coi/create?customer_id=<id>`.
- From a policy record in Database: the `Create COI` link.
- From the dashboard lookup: `Open Create COI` on a result (see [dashboard-lookup](./dashboard-lookup.md)).
- After saving a reviewed extraction: `Create a COI`.
- A link with a preselected policy, and optionally holders: `<base>/coi/create?policy_id=<id>&holder=<name>`.

## Combined policies

Each row selects one eligible policy. A unique active sibling is selected automatically. Choose explicitly when multiple policies qualify, or choose None to omit a row. The insurer badges follow ACORD order starting with GL, then Auto. Check the unavailable policies notice and open an expired policy directly to confirm that generation is blocked.

Run `python -m pytest tests/e2e/test_coi_slots.py -q` for the disposable Chromium journey through Customer Detail, coverage changes, preview, repeat download, sibling policy history, verification by PDF and policy number, a two-holder bulk ZIP, expired policy and Auto-only checks. Each issued PDF has one delivery row and one immutable snapshot per printed coverage. Check the holder role independently on each contributing policy.

## Driving it with coi_verify.py

Preconditions:

- `doctor` prints `READY`.
- `VERIFY-COI-1` and `Verify Holder Example` are seeded, and no COI has been issued for `VERIFY-COI-1` yet (a fresh `launch`).

Run `coi_verify.py drive create-coi`. It does the following:

- **Open.** Goes to `<base>/coi/create`. The heading `Create Certificate of Insurance` and the text `Step 1 of 3` are visible.
- **Choose the policy.** Fills `#create-coi-query` with `VERIFY-COI-1`, waits for `#create-coi-search-results` to list it, and clicks the `.coi-combobox-option` with that text. `.coi-selected-value` shows `VERIFY-COI-1`. Auto shows Insurer A and General Liability is unchecked.
- **Choose the holder.** Clicks `#coi-holder-query`, fills `Verify Holder Example`, and clicks the matching `#coi-holder-options .coi-combobox-option`.
  - That posts the preview, which must answer 200.
  - `#coi-selected-holder` names the holder.
  - The iframe titled `Draft certificate preview` appears in `#create-coi-preview-panel`.
- **Check the preview.** Fetches the iframe's `src` and saves it as `preview.pdf`. Its text contains `Verify Insured Example` and `Verify Holder Example`.
- **Download.** Clicks the `Download PDF` button. A download comes from a `coi/create/jobs/` URL and is saved as `certificate.pdf`, with its text in `certificate.txt`. The text names the insured and the holder.
- **Read the records back.** `db.json` shows:
  - `Verify Holder Example` among the policy's additional interests;
  - one more issuance row than before.

## Gotchas

- The preview waits for both a policy and a holder. With only a policy chosen, the panel stays empty: that isn't a failure.
- Holder search is debounced, so wait for the option to appear. For keyboard use, DOM focus stays in the input, and the arrow keys move `aria-activedescendant`.
- With `E2E-COI-1`, the preview renders, but `Download PDF` produced no download within 15 s (tried 2026-12-11).
  - That policy comes from the legacy seed and has no revision baseline.
  - So the journey issues `VERIFY-COI-1`, which is revision-backed, as the e2e Create COI tests issue their own fixture.
- Each download adds one issuance. A repeat download reuses the existing interests for that holder and role. Launch again for a clean check.
- The Chromium slot journey covers `Bulk` with `Generate ZIP`. Run `tests/e2e/test_coi_gmail.py` for Gmail drafts with the stubbed transport.
