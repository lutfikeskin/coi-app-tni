import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  getDashboardActivity,
  getDashboardAnalytics,
  getDashboardExpirations,
  getDashboardMetrics,
  getDashboardPolicyLookup,
} from "../../api/client";
import type { SessionData } from "../../api/schema.generated";
import { DashboardPage } from "./DashboardPage";

vi.mock("../../api/client", async () => {
  const actual = await vi.importActual<typeof import("../../api/client")>("../../api/client");
  return {
    ...actual,
    getDashboardActivity: vi.fn(),
    getDashboardAnalytics: vi.fn(),
    getDashboardExpirations: vi.fn(),
    getDashboardMetrics: vi.fn(),
    getDashboardPolicyLookup: vi.fn(),
  };
});

const session: SessionData = {
  user_id: 7,
  email: "maya.patel@example.com",
  display_name: "Maya Patel",
  role: "operator",
  capabilities: ["policy.read"],
  csrf_token: "csrf-token",
  enabled_workflows: ["dashboard", "foundation"],
};

const policy = {
  id: 41,
  policy_number: "PP-24-0041",
  insured_name: "Pacific Crown Freight",
  carrier_name: "Northstar Mutual",
  expiration_date: "2026-08-04",
  status: "active",
  updated_at: "2026-07-27T08:00:00",
  days_until_expiration: 8,
};

function mockPopulatedDashboard() {
  vi.mocked(getDashboardMetrics).mockResolvedValue({ data: {
    total_policies: 16,
    active_policies: 14,
    total_vehicles: 44,
    total_premium: 105022,
    expiring_soon_count: 4,
    refreshed_at: "2026-07-27T08:00:00",
  } });
  vi.mocked(getDashboardExpirations).mockResolvedValue({ data: {
    within_30_days: { total_items: 4, items: [policy] },
    days_31_to_60: { total_items: 1, items: [{ ...policy, id: 42, policy_number: "PP-24-0042", days_until_expiration: 40 }] },
  } });
  vi.mocked(getDashboardAnalytics).mockResolvedValue({ data: {
    carrier_distribution: [{ label: "Northstar Mutual", count: 10 }],
    expiration_timeline: [
      { label: "Jul 2026", count: 0 }, { label: "Aug 2026", count: 4 },
      { label: "Sep 2026", count: 1 }, { label: "Oct 2026", count: 0 },
      { label: "Nov 2026", count: 2 }, { label: "Dec 2026", count: 1 },
    ],
  } });
  vi.mocked(getDashboardActivity).mockResolvedValue({ data: { items: [policy] } });
  vi.mocked(getDashboardPolicyLookup).mockResolvedValue({ data: {
    query: "Pacific",
    total_items: 1,
    items: [policy],
  } });
}

function renderDashboard(initialEntry = "/app/dashboard") {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter basename="/app" initialEntries={[initialEntry]}>
        <DashboardPage session={session} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("DashboardPage", () => {
  it("renders truthful regions and working lookup destinations", async () => {
    mockPopulatedDashboard();
    renderDashboard("/app/dashboard?query=Pacific");

    expect(await screen.findByRole("heading", { name: "Good morning, Maya" })).toBeTruthy();
    expect(await screen.findByText("$105,022")).toBeTruthy();
    expect(screen.getByText("4 policies expire within 30 days")).toBeTruthy();
    expect(screen.getAllByText("PP-24-0041").length).toBeGreaterThan(0);
    expect(getDashboardPolicyLookup).toHaveBeenCalledWith("Pacific", expect.any(AbortSignal));

    const lookup = screen.getByRole("combobox", { name: /Search policy number/ });
    fireEvent.keyDown(lookup, { key: "ArrowDown" });
    fireEvent.keyDown(lookup, { key: "Enter" });
    expect(screen.getByRole("link", { name: "Edit policy" }).getAttribute("href")).toBe(
      "/database/policies/41?back=/app/dashboard",
    );
    expect(screen.getByRole("link", { name: "Open Create COI" }).getAttribute("href")).toBe(
      "/coi/create?policy_id=41",
    );
  });

  it("keeps successful regions visible when analytics fails and retries that section", async () => {
    mockPopulatedDashboard();
    vi.mocked(getDashboardAnalytics).mockRejectedValueOnce(new Error("analytics unavailable"));
    renderDashboard();

    expect(await screen.findByText("This section could not be loaded.")).toBeTruthy();
    expect(screen.getByText("$105,022")).toBeTruthy();
    vi.mocked(getDashboardAnalytics).mockResolvedValue({ data: { carrier_distribution: [], expiration_timeline: [] } });
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(getDashboardAnalytics).toHaveBeenCalledTimes(2));
  });

  it("shows purpose-specific empty states without fabricated rows", async () => {
    mockPopulatedDashboard();
    vi.mocked(getDashboardMetrics).mockResolvedValue({ data: {
      total_policies: 0, active_policies: 0, total_vehicles: 0, total_premium: 0,
      expiring_soon_count: 0, refreshed_at: "2026-07-27T08:00:00",
    } });
    vi.mocked(getDashboardExpirations).mockResolvedValue({ data: {
      within_30_days: { total_items: 0, items: [] }, days_31_to_60: { total_items: 0, items: [] },
    } });
    vi.mocked(getDashboardAnalytics).mockResolvedValue({ data: { carrier_distribution: [], expiration_timeline: [] } });
    vi.mocked(getDashboardActivity).mockResolvedValue({ data: { items: [] } });
    renderDashboard();

    expect(await screen.findByText("No policies are in this expiration window.")).toBeTruthy();
    expect(screen.getByText("No carrier data is available.")).toBeTruthy();
    expect(screen.getByText("No policy activity has been recorded yet.")).toBeTruthy();
    expect(screen.queryByText(/policies expire within 30 days/)).toBeNull();
  });

  it("uses the page-level recovery state when every portfolio region fails", async () => {
    const failure = new Error("unavailable");
    vi.mocked(getDashboardMetrics).mockRejectedValue(failure);
    vi.mocked(getDashboardExpirations).mockRejectedValue(failure);
    vi.mocked(getDashboardAnalytics).mockRejectedValue(failure);
    vi.mocked(getDashboardActivity).mockRejectedValue(failure);
    renderDashboard();

    expect(await screen.findByRole("heading", { name: "The dashboard could not be loaded." })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
  });
});
