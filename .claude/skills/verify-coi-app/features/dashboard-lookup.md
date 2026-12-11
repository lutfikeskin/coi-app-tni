# Dashboard lookup

The dashboard, `Portfolio health`, has a lookup box. It finds a policy by number or insured, and gives each result a shortcut straight into Create COI with that policy already chosen.

## Sub-features

- `dash-open` shows the dashboard after sign-in.
- `dash-lookup` finds a policy from the lookup box.
- `dash-coi-shortcut` opens Create COI with the found policy chosen.

## How to get to it (user POV)

- Signing in lands on the dashboard.
- The app logo, whose link is labeled `TNI Ops Platform dashboard`, returns to it from any page.

## Driving it with coi_verify.py

Preconditions:

- `doctor` prints `READY`.
- `E2E-COI-1` is seeded.

Run `coi_verify.py drive dashboard-lookup`. It does the following:

- **Open.** Sign-in lands on `<base>/dashboard`, and the heading `Portfolio health` is visible.
- **Look up.** Fills `#dashboard-query` with `E2E-COI-1` and clicks the `Search` button. The results show a link named `E2E-COI-1` and a link named `Open Create COI`.
- **Jump to Create COI.** Clicks `Open Create COI`. The URL becomes `<base>/coi/create?...`, and `.coi-selected-value` shows `E2E-COI-1`.

## Gotchas

- The lookup results replace part of the page, while the URL stays the same. So wait for the result link, not for navigation.
- `Search` is the lookup's button. The dashboard's other controls are unrelated to the lookup: the upload queue, `+ Process policies` and the agent panel.
