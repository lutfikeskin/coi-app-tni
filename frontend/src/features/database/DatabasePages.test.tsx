import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  getDatabaseCustomer, getDatabaseCustomers, getDatabasePolicies, getDatabasePolicy, getDatabaseReports,
} from "../../api/client";
import type { SessionData } from "../../api/schema.generated";
import { CustomerDetailPage } from "./CustomerDetailPage";
import { CustomerListPage } from "./CustomerListPage";
import { DatabaseLayout } from "./DatabaseLayout";
import { PolicyDetailPage } from "./PolicyDetailPage";
import { PolicyListPage } from "./PolicyListPage";
import { ReportsPage } from "./ReportsPage";

vi.mock("../../api/client", async () => ({
  ...(await vi.importActual<typeof import("../../api/client")>("../../api/client")),
  getDatabaseCustomer: vi.fn(), getDatabaseCustomers: vi.fn(), getDatabasePolicies: vi.fn(),
  getDatabasePolicy: vi.fn(), getDatabaseReports: vi.fn(),
}));

const session: SessionData = { user_id: 1, email: "ops@example.com", role: "operator", capabilities: ["policy.read", "database.export"], csrf_token: "csrf", enabled_workflows: ["foundation", "database"] };
const policy = { id: 41, policy_number: "POL-0041", insured_name: "Pacific Freight", carrier_name: "Northstar", underwriter_name: null, policy_type: "commercial_auto", effective_date: "2026-01-01", expiration_date: "2027-01-01", status: "active", updated_at: "2026-07-27T09:00:00", matched_interest_names: "", matched_interest_types: "" };

function renderRoutes(entry: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter basename="/app" initialEntries={[entry]}><Routes>
    <Route path="database/policies" element={<DatabaseLayout><PolicyListPage /></DatabaseLayout>} />
    <Route path="database/policies/:policyId" element={<DatabaseLayout><PolicyDetailPage /></DatabaseLayout>} />
    <Route path="database/customers" element={<DatabaseLayout><CustomerListPage /></DatabaseLayout>} />
    <Route path="database/customers/:customerId" element={<DatabaseLayout><CustomerDetailPage /></DatabaseLayout>} />
    <Route path="database/reports" element={<DatabaseLayout><ReportsPage session={session} /></DatabaseLayout>} />
  </Routes></MemoryRouter></QueryClientProvider>);
}

afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("Database read pages", () => {
  it("loads URL-backed policy filters and preserves the list return location", async () => {
    vi.mocked(getDatabasePolicies).mockResolvedValue({ data: { query: "Pacific", status: "active", sort: "updated_desc", page: 1, page_size: 25, total_items: 1, total_pages: 1, has_previous: false, has_next: false, items: [policy] } });
    renderRoutes("/app/database/policies?query=Pacific&status=active");
    await waitFor(() => expect(getDatabasePolicies).toHaveBeenCalled());
    expect(await screen.findByRole("link", { name: "POL-0041" })).toBeTruthy();
    expect(getDatabasePolicies).toHaveBeenCalledWith({ query: "Pacific", status: "active", sort: "updated_desc", page: 1 }, expect.any(AbortSignal));
    expect(screen.getByText("1 matching records")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Status"), { target: { value: "expired" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    await waitFor(() => expect(getDatabasePolicies).toHaveBeenLastCalledWith({ query: "Pacific", status: "expired", sort: "updated_desc", page: 1 }, expect.any(AbortSignal)));
  });

  it("renders complete policy detail collections and working actions", async () => {
    vi.mocked(getDatabasePolicy).mockResolvedValue({ data: { ...policy, version: 3, business_name: null, naic_number: "12345", premium: "$1,000", address: "", financial_responsibility_name: null, insured_address: null, insured_city: null, insured_state_code: null, insured_zip: null, coverages: [{ name: "Auto Liability", code: "AUTO_LIAB", per_person: null, per_accident: null, per_occurrence: null, combined_single_limit: 1000000, aggregate: null, deductible: 1000, descriptor: null, family: null, vehicle_vin: null }], vehicles: [{ year: 2025, make: "Volvo", model: "VNL", vin: "VIN001", vehicle_type: "Tractor", gvw: null, chassis: null, body: null }], drivers: [{ full_name: "Taylor Morgan", is_excluded: false, license_number: null }], additional_interests: [] } });
    renderRoutes("/app/database/policies/41");
    expect(await screen.findByRole("heading", { name: "POL-0041" })).toBeTruthy();
    expect(screen.getByText("Auto Liability")).toBeTruthy();
    expect(screen.getByText("VIN001")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Create COI" }).getAttribute("href")).toBe("/coi/create?policy_id=41");
  });

  it("renders customer identity reads and linked policy navigation", async () => {
    vi.mocked(getDatabaseCustomer).mockResolvedValue({ data: {
      id: 7, version: 2, full_name: "Pacific Owner", primary_email: "owner@example.com",
      primary_phone: null, needs_real_name_entry: false, created_at: "2026-01-01T09:00:00",
      account_name: "Pacific Account", account_type: "commercial", account_status: "active",
      party_name: "Pacific Freight", party_type: "organization", party_status: "active",
      is_orphan: false, entities: [{ id: 3, name: "Pacific Logistics", entity_type: "business", is_primary: true, source: "manual" }],
      aliases: [{ id: 4, text: "Pacific", alias_type: "dba", is_primary: false }],
      policies: [{ id: 41, policy_number: "POL-0041", policy_type: "commercial_auto", carrier_name: "Northstar", effective_date: "2026-01-01", expiration_date: "2027-01-01", status: "active" }],
    } });
    renderRoutes("/app/database/customers/7");
    expect(await screen.findByRole("heading", { name: "Pacific Owner" })).toBeTruthy();
    expect(screen.getByText("Pacific Logistics")).toBeTruthy();
    expect(screen.getByRole("link", { name: "POL-0041" }).getAttribute("href")).toBe("/app/database/policies/41");
  });

  it("renders empty customer results and a retryable failure independently", async () => {
    vi.mocked(getDatabaseCustomers).mockResolvedValueOnce({ data: { query: "Nobody", filter: "active", page: 1, page_size: 25, total_items: 0, total_pages: 0, has_previous: false, has_next: false, items: [] } });
    renderRoutes("/app/database/customers?query=Nobody");
    expect(await screen.findByText("No customers match this directory view.")).toBeTruthy();
    cleanup();
    vi.mocked(getDatabaseCustomers).mockRejectedValueOnce(new Error("offline"));
    renderRoutes("/app/database/customers");
    expect((await screen.findByRole("alert")).textContent).toContain("The records could not be loaded.");
  });

  it("shows truthful report estimates and submits exports with CSRF", async () => {
    vi.mocked(getDatabaseReports).mockResolvedValue({ data: { days: 60, query: "", jobs_enabled: true, can_export: true, reports: [{ key: "expiring", label: "Expiring policies · 60 days", row_count: 8, row_limit: 100, within_limit: true, synchronous_downloads: { csv: "/database/reports/expiring-policies/csv" }, job_creation_href: null }] } });
    renderRoutes("/app/database/reports?days=60");
    expect(await screen.findByText("8 rows")).toBeTruthy();
    const button = screen.getByRole("button", { name: "Download CSV" });
    const form = button.closest("form");
    expect(form?.getAttribute("action")).toBe("/database/reports/expiring-policies/csv");
    expect((form?.querySelector('input[name="_csrf"]') as HTMLInputElement).value).toBe("csrf");
  });
});
