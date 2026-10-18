"""What's new: the app's release notes, newest first.

The notes live here as data so the page needs no Markdown renderer and every
entry is escaped by Jinja. Add new months at the top of ``RELEASES``. Each
section has one topic, which drives the page's tabs.
"""

from __future__ import annotations

from dataclasses import dataclass

STAFF = "staff"
SECURITY = "security"
PLATFORM = "platform"

TOPICS: tuple[tuple[str, str], ...] = (
    ("", "All"),
    (STAFF, "For staff"),
    (SECURITY, "Security"),
    (PLATFORM, "Platform"),
)


@dataclass(frozen=True)
class Entry:
    text: str
    title: str = ""
    prs: tuple[int, ...] = ()
    details: tuple[str, ...] = ()


@dataclass(frozen=True)
class Section:
    heading: str
    topic: str
    entries: tuple[Entry, ...]


@dataclass(frozen=True)
class Release:
    slug: str
    label: str
    summary: str
    sections: tuple[Section, ...]


@dataclass(frozen=True)
class Milestone:
    period: str
    summary: str
    slug: str


@dataclass(frozen=True)
class WhatsNewView:
    topic: str
    tabs: tuple[tuple[str, str, str, bool], ...]
    releases: tuple[Release, ...]
    milestones: tuple[Milestone, ...]
    not_shipped: tuple[Entry, ...]


def _e(text: str, title: str = "", prs: tuple[int, ...] = (), details: tuple[str, ...] = ()):
    return Entry(text=text, title=title, prs=prs, details=details)


RELEASES: tuple[Release, ...] = (
    Release(
        "2026-10",
        "October 2026",
        "Document fingerprinting, Verify Document, and a second security pass.",
        (
            Section(
                "Document authenticity",
                STAFF,
                (
                    _e(
                        "COIs (single, bulk ZIP and Gmail drafts) and No Loss and Cancellation "
                        "letters carry a hidden document ID. We also store the exact file hash and "
                        "the text of what was sent.",
                        "Every issued document is fingerprinted.",
                        (118,),
                    ),
                    _e(
                        "Upload a certificate or letter someone sends back and get a verdict: "
                        "Genuine, Changed after we issued it (every changed line shown side by "
                        "side), Re-saved, Not found, or Cannot compare (scans). Open to every "
                        "signed-in user under Workspace.",
                        "Verify Document.",
                        (118, 120),
                    ),
                ),
            ),
            Section(
                "Evaluation corpus",
                STAFF,
                (
                    _e(
                        "The corpus review page uses the full screen width, and saving goes "
                        "straight to the next document still to review.",
                        prs=(117,),
                    ),
                ),
            ),
            Section(
                "Security",
                SECURITY,
                (
                    _e(
                        "",
                        "Second security pass.",
                        (122, 123, 124),
                        (
                            "Verify Document checks uploads in the background with strict limits, "
                            "so one large or crafted file can't slow the app down for everyone.",
                            "Uploaded PDFs are read once, in an isolated process with memory and "
                            "time limits.",
                            "Letter pages create a preview only when someone asks for one. Before, "
                            "every page view saved a PDF and wrote audit records.",
                            "Bitrix premium imports check every deal in Bitrix again just before "
                            "applying. Deals that changed since the preview are skipped, and "
                            "nothing is applied if Bitrix can't be reached.",
                            "Error text from the AI provider or the database no longer reaches "
                            "logs or telemetry. Identifiers in log messages are masked.",
                            "Tests can no longer run against a real database by accident.",
                        ),
                    ),
                    _e(
                        "",
                        "Assistant security audit: every Phase 2 finding is fixed.",
                        (124,),
                        (
                            "VINs, emails and phone numbers are masked before they reach the AI "
                            "model.",
                            "Each user has a daily token limit, by default half of the "
                            "organisation's limit.",
                            "Tokens are counted before every request.",
                            "Each action is checked against the user's current role.",
                        ),
                    ),
                ),
            ),
            Section(
                "Engineering",
                PLATFORM,
                (
                    _e(
                        "CI test jobs have time limits, and the nightly job skips its install when "
                        "there is nothing to run, to save GitHub Actions minutes.",
                        prs=(119,),
                    ),
                ),
            ),
        ),
    ),
    Release(
        "2026-09",
        "September 2026",
        "Policy cancellations, Bitrix automation, the Database and Admin redesign, Gmail drafts, "
        "the in-app assistant, and a full security pass. Streamlit retired.",
        (
            Section(
                "Policy cancellations and notifications",
                STAFF,
                (
                    _e(
                        "Staff pick a reason (grouped as by the insured or by the carrier, "
                        "matching Bitrix), enter an effective date and a required comment. Every "
                        "step is kept in the policy's history. Before this, all 625 production "
                        "policies showed as active, while Bitrix had 22 of them canceled.",
                        "Policies can be canceled and reinstated in the app.",
                        (94,),
                    ),
                    _e(
                        "Lists policies that have a cancellation request letter but are not "
                        "canceled yet, with Cancel policy and Not canceling actions.",
                        "Pending Cancellations queue.",
                        (94, 101),
                    ),
                    _e(
                        "Admins and the policy's Bitrix sales manager are notified when a policy "
                        "is canceled or reinstated, a cancellation letter is generated, or a "
                        "pending cancellation is dismissed. The bell opens a panel grouped Today, "
                        "Yesterday and Earlier, with an Unread filter, and works on phones.",
                        "Notifications.",
                        (94, 100),
                    ),
                    _e(
                        "Canceled deals in Bitrix are matched to policies, previewed, and applied "
                        "with a red Cancel N policies button.",
                        "Bitrix cancellation import.",
                        (94, 104),
                    ),
                    _e(
                        "Buttons that cancel something are red across the app. Buttons that only "
                        "close a form stay neutral.",
                        prs=(102,),
                    ),
                ),
            ),
            Section(
                "Bitrix integration",
                STAFF,
                (
                    _e(
                        "Changed deals sync every hour, all deals sync every night, and a sync "
                        "runs about a minute after a policy is saved. Before, syncing was manual "
                        "and read all ~1,400 deals every time.",
                        "Automatic sync.",
                        (96,),
                    ),
                    _e(
                        "Contact email, sales manager and responsible agent show on the policy, "
                        "with a Go to Deal on Bitrix button. COI Gmail drafts CC the Bitrix "
                        "contact.",
                        "Bitrix people on every policy.",
                        (71,),
                    ),
                    _e(
                        "435 of 625 policies had no servicing contact. The deal's contact person, "
                        "with phone and email, can now be imported as the servicing contact, with "
                        "a preview before anything is applied.",
                        "Servicing contacts imported from Bitrix.",
                        (92,),
                    ),
                    _e(
                        "69 of 1,409 sold deals had notes typed into the policy number field, "
                        "which blocked the match. The number is now read; fields that can't be "
                        "read safely are listed for staff to fix.",
                        "Policy numbers with typed notes now match.",
                        (99,),
                    ),
                    _e(
                        "The first nightly sync wrote 524 audit rows and 288 duplicate premium "
                        "snapshots without changing any data, which would have added about "
                        "190,000 audit rows a year. Only real changes are written now.",
                        "A sync that finds nothing new writes nothing.",
                        (98,),
                    ),
                    _e(
                        "Premiums entered by hand or by extraction are protected from Bitrix "
                        "overwrites, and the import button says exactly what it will change.",
                        prs=(78,),
                    ),
                    _e(
                        "The three Bitrix admin pages are one tabbed area, with sync status and "
                        "Sync now on every tab.",
                        prs=(95,),
                    ),
                    _e(
                        "Bitrix previews work across web processes in production. Before, Apply "
                        "sometimes failed with “list is stale”.",
                        prs=(75,),
                    ),
                ),
            ),
            Section(
                "Database workspace",
                STAFF,
                (
                    _e(
                        "One toolbar for search, status filters with counts, density and "
                        "grouping. Rows open an inline preview with coverages, vehicles, interests "
                        "and Bitrix people. Selected policies export to Excel. Reports have a live "
                        "preview and background exports.",
                        "Redesigned Policies, Customers and Reports.",
                        (72,),
                    ),
                    _e(
                        "",
                        "Redesigned policy and customer pages.",
                        (108,),
                        (
                            "Coverages, vehicles, drivers and additional interests are edited "
                            "directly in their table rows. Changed fields are highlighted, and "
                            "drafts are kept if a save fails.",
                            "The customer page shows active policies, active premium, next "
                            "expiration, COIs issued in the last 12 months, and Create COI on each "
                            "policy.",
                            "Premium can be sorted, and expiring reports gain a 120-day window.",
                        ),
                    ),
                    _e(
                        "CA7713042, CA 7713042 and CA-7713042 all match. Results are ranked exact "
                        "number first, then prefix, then insured name. In a test, numbers typed "
                        "without the dash went from 0 of 60 found to 60 of 60.",
                        "Search finds the right policy first.",
                        (73,),
                    ),
                    _e(
                        "Canceled filter and a sortable Updated column on Policies. Pending "
                        "Cancellations and Needs Assignment use the same searchable, sortable "
                        "list. Tabs no longer jump when switching.",
                        prs=(101, 103, 105),
                    ),
                    _e(
                        "Saving a policy no longer strips dashes and spaces from its number. Bulk "
                        "assignment can create a new person for a whole group, all or nothing. "
                        "Needs Assignment lists only real multi-policy groups.",
                        "Fixed.",
                        (91, 93, 110),
                    ),
                ),
            ),
            Section(
                "Create COI and Gmail",
                STAFF,
                (
                    _e(
                        "One click opens a Gmail draft with the PDF attached, the holder as To and "
                        "the customer as CC. Bulk COIs get a recipient review and a draft link for "
                        "each holder. Repeated clicks reuse existing drafts instead of creating "
                        "duplicates.",
                        "Gmail drafts from Create COI.",
                        (62,),
                    ),
                    _e(
                        "Signing in also grants Gmail draft access, so there is no separate "
                        "Connect Gmail step.",
                        "One Google consent screen.",
                        (69,),
                    ),
                    _e(
                        "Gmail connect works in Chrome. Bulk Gmail Drafts reuses the ZIP just "
                        "generated. The draft panels have a clearer card layout.",
                        prs=(68, 70, 90),
                    ),
                    _e(
                        "Driver order is kept, holders are stored in the database and survive "
                        "redeploys, previews always match the selected policy and holder, and "
                        "Lienholder vehicles are chosen next to the certificate type.",
                        "COI fixes.",
                        (58, 59),
                    ),
                    _e(
                        "Certificate holders live only in the database. 201 holders were imported "
                        "and the contact file was removed from the code.",
                        prs=(86,),
                    ),
                ),
            ),
            Section(
                "Admin pages",
                STAFF,
                (
                    _e(
                        "",
                        "Redesigned Settings, Audit Log, Telemetry, Assistant and Bitrix.",
                        (109,),
                        (
                            "Nothing is hidden behind collapsible sections any more.",
                            "Audit rows open to show everything recorded for the event, with links "
                            "to the policy's history.",
                            "Telemetry keeps its health status and eight metrics, and adds tabs for "
                            "events and AI usage.",
                            "Denying a user and deleting a skill ask for confirmation. Reset usage "
                            "is now Delete usage history and says that it deletes all history.",
                        ),
                    ),
                    _e(
                        "Removed admin features that looked like they worked but always failed in "
                        "production, such as Settings Backup.",
                        prs=(75,),
                    ),
                ),
            ),
            Section(
                "Time zone",
                STAFF,
                (
                    _e(
                        "Before, the server's UTC clock made the app behave as if it were tomorrow "
                        "from about 8 PM Eastern: policies expiring today showed as expired, and "
                        "COIs printed tomorrow's date. Times shown to staff are labelled ET.",
                        "The app uses US Eastern time.",
                        (97,),
                    ),
                ),
            ),
            Section(
                "In-app assistant (admin beta)",
                STAFF,
                (
                    _e(
                        "It answers questions about policies and customers. Actions it proposes "
                        "(a COI, a cancellation or No Loss letter, a report, a Gmail draft or a "
                        "Bitrix comment) run only after the user confirms. Daily token budgets "
                        "apply. Live for admins only.",
                        "New chat assistant.",
                        (80,),
                    ),
                    _e(
                        "The assistant can run on Gemini or OpenAI. OpenAI gpt-6-luna costs less "
                        "than half as much as Gemini 3.1 Flash-Lite per token.",
                        prs=(114,),
                    ),
                ),
            ),
            Section(
                "Extraction",
                STAFF,
                (
                    _e(
                        "Extraction moved to Gemini 3.1 Flash-Lite. Accuracy is the same (91.2% on "
                        "the private holdout set), and output tokens cost 40% less.",
                        "Lower AI cost.",
                        (113,),
                    ),
                    _e(
                        "Removed the Gemini context cache: it added an extra API call to most "
                        "uploads and never reused anything.",
                        prs=(76,),
                    ),
                    _e(
                        "Policies are no longer saved as product type Unknown. Existing rows were "
                        "corrected to Commercial Auto.",
                        prs=(56,),
                    ),
                    _e(
                        "Clear status for each uploaded document, live queue counts, the 10-page "
                        "limit checked before any AI call, and native browser PDF previews.",
                        "Upload and review fixes.",
                        (57,),
                    ),
                ),
            ),
            Section(
                "Security",
                SECURITY,
                (
                    _e(
                        "Findings from an independent code scan, verified and fixed.",
                        "First full security pass.",
                        (81, 82, 83, 84, 87, 88),
                        (
                            "Sign-in: a Google account can't take over an existing user. Sign-in is "
                            "rate limited. Pages aren't cached after logout. The API schema is no "
                            "longer public.",
                            "Data: spreadsheet exports can't run formulas. Tenant checks were "
                            "tightened. Users see only their own extraction runs. A stale Bitrix "
                            "preview can't overwrite newer premiums.",
                            "Limits: request sizes, AI call time, worker time, outstanding uploads "
                            "per user and daily AI spend all have limits. Spend is reserved before "
                            "each call, so two calls at once can't exceed the budget.",
                            "Production config: encrypted database and Redis connections outside "
                            "the private network, keyed telemetry hashes, and production refuses "
                            "to start if a required setting is missing.",
                        ),
                    ),
                    _e(
                        "Expired sessions go to the sign-in page and then back to the page the "
                        "user wanted, instead of showing an error.",
                        prs=(55,),
                    ),
                    _e("Service permission checks fail closed.", prs=(79,)),
                ),
            ),
            Section(
                "Platform and hosting",
                PLATFORM,
                (
                    _e(
                        "FastAPI and HTMX are the only interface. The September cutover moved "
                        "production data to PostgreSQL, and about 5,100 lines of retired code were "
                        "removed.",
                        "Streamlit retired.",
                        (49, 77),
                    ),
                    _e(
                        "The frontend runtime was upgraded. Create COI, No Loss and Cancellation "
                        "got a compact layout, and choosing a policy or holder no longer reloads "
                        "the page.",
                        "HTMX 4.",
                        (46, 48, 60),
                    ),
                    _e(
                        "",
                        "Ready for self-hosting.",
                        (53, 67, 85, 112),
                        (
                            "Production checks its configuration at startup and refuses to start "
                            "without a real database, Redis and file storage.",
                            "Startup scripts no longer depend on Railway.",
                            "A tested single-server setup (web, worker, scheduler, PostgreSQL 18, "
                            "Redis, Caddy for HTTPS) with written steps for install, release, "
                            "rollback, backup and restore.",
                            "A full configuration reference.",
                        ),
                    ),
                ),
            ),
            Section(
                "Engineering",
                PLATFORM,
                (
                    _e(
                        "Ruff checks and formats the code before each commit and on every pull "
                        "request.",
                        "Code standards.",
                        (65, 66),
                    ),
                    _e(
                        "Every pull request runs the unit, Chromium browser and PostgreSQL tests. "
                        "Docs-only changes skip tests and newer pushes cancel older runs, to keep "
                        "GitHub Actions costs down.",
                        "CI.",
                        (41, 106, 107),
                    ),
                    _e(
                        "Each kind of write has one owner, and the AI provider sits behind a "
                        "neutral interface, so another provider can be added without touching "
                        "product code.",
                        "Write paths consolidated.",
                        (42, 43, 44),
                    ),
                    _e(
                        "The automated test suite grew from about 1,400 to over 2,100 tests during "
                        "the month."
                    ),
                ),
            ),
        ),
    ),
    Release(
        "2026-08",
        "August 2026",
        "A new extraction pipeline with versioned policy history.",
        (
            Section(
                "New extraction pipeline",
                PLATFORM,
                (
                    _e(
                        "Every change to a policy is stored as an immutable revision with its "
                        "source, user and time. Saving without a real change creates no revision. "
                        "Existing policies were backfilled.",
                        "Policy revision history.",
                    ),
                    _e(
                        "AI extraction, Bitrix, manual edits and future carrier APIs all write "
                        "through one versioned policy format, which doesn't depend on Gemini.",
                        "Source-neutral policy format.",
                    ),
                    _e(
                        "With its own schema, prompt and validators.",
                        "Commercial Auto product module.",
                    ),
                    _e(
                        "Decided by rule-based checks with reason codes, not by the AI's own "
                        "confidence. One optional AI verification pass can target fields that "
                        "look wrong.",
                        "Pass, Review or Block results.",
                    ),
                    _e(
                        "Extraction accuracy is measured on a sanitized test set and a private "
                        "holdout set, with a spending cap on each run.",
                        "Frozen evaluation baseline.",
                    ),
                    _e(
                        "Better VIN and form matching, unique vehicle and driver identities, and "
                        "tenant-safe links."
                    ),
                ),
            ),
            Section(
                "Other",
                STAFF,
                (
                    _e(
                        "Process Policies review and the Database layout polished for the web app. "
                        "Database and COI search fixed, and a blank Policy Records table fixed.",
                        prs=(33, 35),
                    ),
                ),
            ),
        ),
    ),
    Release(
        "2026-07",
        "July 2026",
        "The app rebuilt as a web application and deployed on Railway.",
        (
            Section(
                "Rebuilt as a web application",
                STAFF,
                (
                    _e(
                        "The rollout finished in September.",
                        "FastAPI and HTMX replace Streamlit.",
                        details=(
                            "Sign-in: Google sign-in with admin approval of new users, persistent "
                            "sessions, CSRF protection, a strict content security policy and rate "
                            "limiting.",
                            "Workspaces: a portfolio dashboard, policy database, audit log and "
                            "telemetry.",
                            "Editing: policy details, vehicles, drivers, coverages and additional "
                            "interests, with conflict detection so two people can't overwrite each "
                            "other's changes, and a paged change history.",
                            "Process Policies: uploads run as background jobs, with review, "
                            "editing, autosaved drafts, Confirm & Save and Discard.",
                            "Create COI: validation and generated PDFs.",
                            "Bitrix premiums: preview, export and apply, with sync status.",
                        ),
                    ),
                    _e("Truckers National branding on the sign-in page and favicon."),
                ),
            ),
            Section(
                "Platform",
                PLATFORM,
                (
                    _e(
                        "PostgreSQL, Redis, S3-compatible file storage, Celery workers and a "
                        "scheduler. Extraction queue waits are shown to staff.",
                        "Deployed on Railway.",
                        (18,),
                    ),
                    _e(
                        "Customer identity, policy lifecycle, data provenance, transactions and "
                        "PostgreSQL readiness. Bitrix premiums stored as snapshots with a CRM "
                        "cache.",
                        "Enterprise database foundation.",
                    ),
                    _e(
                        "Fixes for GVW and model-year parsing, and for GL limits and Reefer "
                        "Breakdown on memorandums."
                    ),
                ),
            ),
        ),
    ),
    Release(
        "2026-04",
        "April – June 2026",
        "Customer records, smarter extraction, Google sign-in, Gmail drafts and the first "
        "Bitrix import.",
        (
            Section(
                "Customers and policies",
                STAFF,
                (
                    _e(
                        "With a customer resolver, overrides when saving, and links to related "
                        "policies.",
                        "Customer records.",
                    ),
                    _e(
                        "Endorsements and renewals are linked to the parent policy. Re-uploads "
                        "show a field-by-field diff before anything is overwritten, and duplicates "
                        "are detected.",
                        "Policy relationships.",
                    ),
                    _e(
                        "Central VIN validation with NHTSA decoding, central NAIC carrier lookup, "
                        "and coverage limits stored in one consistent format."
                    ),
                ),
            ),
            Section(
                "Extraction",
                STAFF,
                (
                    _e(
                        "Documents are classified before extraction. Personal Auto uses about 47% "
                        "fewer tokens through its own schema and a single AI call."
                    ),
                    _e(
                        "Fixed extraction of UM/UIM, GL aggregate and memorandum coverages, with "
                        "business names captured. A carrier knowledge base and a carrier-aware "
                        "test set."
                    ),
                    _e("AI usage tracking with correct pricing, in US Eastern time."),
                ),
            ),
            Section(
                "COI and email",
                STAFF,
                (
                    _e("", "Google sign-in and one-click Gmail COI drafts."),
                    _e(
                        "Additional Insured, Certificate Holder and Lienholder COI types; GL limit "
                        "presets with custom values; vehicle model in descriptions; insured name "
                        "split across both ACORD lines; Subrogation Waived fields; a certificate "
                        "holder library."
                    ),
                ),
            ),
            Section(
                "Integrations and operations",
                PLATFORM,
                (
                    _e("", "Bitrix premium import (first version)."),
                    _e("Telemetry dashboard, a user audit log and an app password gate."),
                    _e(
                        "The code was split into service boundaries to prepare for leaving Streamlit."
                    ),
                ),
            ),
        ),
    ),
    Release(
        "2026-01",
        "January – March 2026",
        "The first release.",
        (
            Section(
                "First release",
                STAFF,
                (
                    _e(
                        "COI generator, AI policy extraction with Gemini, a policy dashboard and "
                        "database editing.",
                        "Built on Streamlit.",
                    ),
                    _e(
                        "Extraction reduced to a single AI call per document. Chassis, body, "
                        "vehicle type and GVW-aware vehicle details added."
                    ),
                    _e(
                        "Policy analytics, policy history on update, an AI token tracker, and font "
                        "size control for COI descriptions."
                    ),
                ),
            ),
        ),
    ),
)

MILESTONES: tuple[Milestone, ...] = (
    Milestone("Jan – Mar", "First app: COI generator, AI extraction, policy database", "2026-01"),
    Milestone(
        "Apr – Jun", "Customer records, Google sign-in, Gmail drafts, Bitrix premiums", "2026-04"
    ),
    Milestone("Jul", "Rebuilt as a web app; deployed with PostgreSQL and workers", "2026-07"),
    Milestone("Aug", "New extraction pipeline with versioned policy history", "2026-08"),
    Milestone(
        "Sep", "Cancellations, Bitrix automation, redesign, assistant, security pass", "2026-09"
    ),
    Milestone("Oct", "Document fingerprinting and Verify Document", "2026-10"),
)

NOT_SHIPPED: tuple[Entry, ...] = (
    _e(
        "Tested, and Gemini performed better, so extraction stays on Gemini.",
        "OpenAI for extraction.",
        (116,),
    ),
    _e(
        "Built and paused: the OCR it needs used more memory than the planned server size allows.",
        "Identifier protection before the AI provider.",
        (111, 115),
    ),
    _e(
        "Built on a separate branch, then replaced by the lighter FastAPI and HTMX approach.",
        "React frontend.",
    ),
)


def normalize_topic(value: str | None) -> str:
    topic = (value or "").strip().lower()
    return topic if topic in {STAFF, SECURITY, PLATFORM} else ""


def present_whats_new(topic: str | None = None) -> WhatsNewView:
    selected = normalize_topic(topic)
    releases: list[Release] = []
    for release in RELEASES:
        sections = tuple(s for s in release.sections if not selected or s.topic == selected)
        if sections:
            releases.append(Release(release.slug, release.label, release.summary, sections))
    tabs = tuple(
        (key, label, f"/whats-new?topic={key}" if key else "/whats-new", key == selected)
        for key, label in TOPICS
    )
    return WhatsNewView(
        topic=selected,
        tabs=tabs,
        releases=tuple(releases),
        milestones=MILESTONES if not selected else (),
        not_shipped=NOT_SHIPPED if selected in {"", PLATFORM} else (),
    )
