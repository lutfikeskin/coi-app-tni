# No Loss and cancellation letters

A user creates a No Loss Statement or a cancellation letter for a policy. Opening the page writes nothing. `Preview` renders the letter on request, and the preview's `Download PDF` issues the letter and records the issuance.

## Sub-features

- `letter-open` opens each letter page for a policy without rendering or storing anything.
- `letter-preview` renders the letter when the user chooses `Preview`.
- `noloss-download` downloads the No Loss letter and records one issuance for that preview.
- `cancel-download` downloads the cancellation letter, which also moves the policy to pending cancellation.

## How to get to it (user POV)

- Sidebar: `Create Documents`, then `Create No Loss Statement` or `Create Cancellation`.
- A link with a preselected policy: `<base>/no-loss/create?policy_id=<id>`, or the same with `cancellation`.
- Each page has its own policy search for when no policy is preselected.

## Driving it with coi_verify.py

Preconditions:

- `doctor` prints `READY`.
- `E2E-COI-1` (Ada Lovelace) is seeded. Its id is in `state.json` as `policy_id`.

Run `coi_verify.py drive letters`. It does the following:

- **Open No Loss.** Goes to `<base>/no-loss/create?policy_id=<policy_id>`. `#create-no-loss-preview-panel` says to `choose Preview`, and holds no iframe.
- **Preview.** Clicks the panel's `Preview` button. The preview POST answers 200, and the panel shows one iframe and a `Download PDF` link.
- **Download.** Clicks `Download PDF` and saves the file as `no-loss.pdf`, with its text in `no-loss.txt`. The text names `Ada Lovelace`.
- **Read back.** For the preview the link named, `db.json` shows the preview marked issued and exactly one issuance with that correlation.
- **Cancellation.** Repeats Open and Preview on `<base>/cancellation/create?policy_id=<policy_id>`, in `#create-cancellation-preview-panel`. Nothing more: see Gotchas.

## Gotchas

- Opening a page must not post a preview. A preview appearing before `Preview` is chosen is a regression, not a convenience.
- Editing a field after a preview may store another preview. Download through the link shown, not the newest row.
- The journey doesn't download the cancellation letter (`cancel-download`): downloading it moves the shared seed policy to pending cancellation, which changes what the other journeys see.
  - To prove it, launch a fresh instance, download it there, and check the policy under `Pending cancellations`.
  - Until a journey covers it, report `cancel-download` as unverified.
- The No Loss `Removal` checkbox makes the cancellation date editable: it is readonly, not disabled, until checked.
