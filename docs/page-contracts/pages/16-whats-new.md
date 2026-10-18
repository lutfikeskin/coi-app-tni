# What's new contract

| Field | Value |
|---|---|
| Contract ID | `PC-16` |
| Surface type | Read-only page |
| Route or entry point | "What's new" in the Workspace menu; `/whats-new` |
| Roles | Every signed-in user |
| Current state | Available |
| Backend sources | `web/routes/whats_new.py`, `web/presenters/whats_new.py`, `templates/pages/whats_new.html` |

## Goal and boundaries

Show staff and IT what changed in the app, newest first, in plain language. The notes are curated by hand: they list valuable changes, not every pull request. They never describe open security weaknesses, production secrets or configuration gaps.

## Current behavior

- Release notes are data in `web/presenters/whats_new.py` (`RELEASES`, newest first). Each section has one topic: For staff, Security or Platform. Jinja escapes every value; there is no Markdown or HTML in the data.
- Topic tabs (`?topic=staff|security|platform`) are ordinary boosted links. An unknown topic shows everything.
- The All view adds a "2026 at a glance" strip and an "Evaluated, not shipped" section. The month index links to in-page anchors, which HTMX does not boost.
- Pull request numbers are shown as plain text, not links, because the repository is private.

## Updating

When a release ships, add its entries to the newest `Release` (or a new one at the top) in the same pull request or soon after. `tests/test_web_whats_new.py` checks ordering, topics and anchors.

## Routes and interactions

| Trigger | Route | Result | Failure behavior |
|---|---|---|---|
| Open page or a topic tab | `GET /whats-new` | Full page | Signed-out requests get the standard 401 |

## Dependencies

Uses PC-01 (shell).
