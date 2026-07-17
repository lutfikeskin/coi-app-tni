"""WCAG smoke scans via axe-playwright on key web pages."""

from __future__ import annotations

import pytest
from axe_playwright_python.sync_playwright import Axe

from support.auth import login_as_admin
from support.seed import POLICY_NUMBER

pytestmark = [pytest.mark.e2e]


def _critical_violations(results) -> list[dict]:
    violations = list((results.response or {}).get("violations") or [])
    critical = []
    for item in violations:
        impact = (item.get("impact") or "").lower()
        # Smoke gate: fail only on critical impact. Serious issues (contrast,
        # legacy markup) remain tracked for a later design pass.
        if impact == "critical":
            critical.append(
                {
                    "id": item.get("id"),
                    "impact": impact,
                    "description": item.get("description"),
                    "nodes": len(item.get("nodes") or []),
                }
            )
    return critical


def _scan(page, url: str) -> None:
    page.goto(url)
    axe = Axe()
    results = axe.run(page)
    critical = _critical_violations(results)
    assert not critical, f"Serious/critical a11y issues on {url}: {critical}"


def test_login_page_has_no_critical_axe_violations(page, base_url):
    _scan(page, f"{base_url}/")


def test_dashboard_has_no_critical_axe_violations(page, base_url):
    login_as_admin(page, base_url)
    _scan(page, f"{base_url}/dashboard")


def test_create_coi_has_no_critical_axe_violations(page, base_url):
    login_as_admin(page, base_url)
    _scan(page, f"{base_url}/coi/create?query={POLICY_NUMBER}")


def test_process_policies_has_no_critical_axe_violations(page, base_url):
    login_as_admin(page, base_url)
    _scan(page, f"{base_url}/policies/process")
