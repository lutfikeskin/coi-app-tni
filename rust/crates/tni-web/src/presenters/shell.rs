//! Shell nav view-model (subset of Python `web.routes.shell` NAV_ITEMS).

use serde::Serialize;

#[derive(Debug, Clone, Serialize)]
pub struct NavItem {
    pub label: String,
    pub href: String,
    pub group: String,
    pub icon: String,
    pub children: Vec<NavItem>,
    pub active_prefix: String,
}

/// Admin-visible smoke nav (local login is always admin). Other capabilities
/// still belong to Python until those routes are ported.
pub fn admin_nav_items() -> Vec<NavItem> {
    vec![
        item("Dashboard", "/dashboard", "primary", "grid", "", vec![]),
        item(
            "Process Policies",
            "/policies/process",
            "primary",
            "document",
            "",
            vec![],
        ),
        item("Database", "/database", "primary", "database", "", vec![]),
        item(
            "Create Documents",
            "#",
            "primary",
            "document-plus",
            "",
            vec![
                item("Create COI", "/coi/create", "documents", "document", "", vec![]),
                item(
                    "Create No Loss Statement",
                    "/no-loss/create",
                    "documents",
                    "document",
                    "",
                    vec![],
                ),
                item(
                    "Create Cancellation",
                    "/cancellation/create",
                    "documents",
                    "document",
                    "",
                    vec![],
                ),
            ],
        ),
        item(
            "Verify Document",
            "/documents/verify",
            "primary",
            "check-circle",
            "",
            vec![],
        ),
        item(
            "Bitrix",
            "/admin/bitrix-premiums",
            "admin",
            "sync",
            "/admin/bitrix",
            vec![],
        ),
        item("Telemetry", "/admin/telemetry", "admin", "pulse", "", vec![]),
        item(
            "Evaluation Corpus",
            "/admin/evaluation-corpus",
            "admin",
            "document",
            "",
            vec![],
        ),
        item("Audit Log", "/admin/audit-log", "admin", "audit", "", vec![]),
    ]
}

fn item(
    label: &str,
    href: &str,
    group: &str,
    icon: &str,
    active_prefix: &str,
    children: Vec<NavItem>,
) -> NavItem {
    NavItem {
        label: label.into(),
        href: href.into(),
        group: group.into(),
        icon: icon.into(),
        children,
        active_prefix: active_prefix.into(),
    }
}

pub fn identity_initials(email: &str) -> String {
    let local = email.split('@').next().unwrap_or("");
    let normalized = local.replace('.', " ").replace('_', " ");
    let parts: Vec<&str> = normalized
        .split_whitespace()
        .filter(|p| !p.is_empty())
        .collect();
    if parts.len() >= 2 {
        format!(
            "{}{}",
            parts[0].chars().next().unwrap_or('O'),
            parts[1].chars().next().unwrap_or('P')
        )
        .to_ascii_uppercase()
    } else if !local.is_empty() {
        local.chars().take(2).collect::<String>().to_ascii_uppercase()
    } else {
        "OP".into()
    }
}
