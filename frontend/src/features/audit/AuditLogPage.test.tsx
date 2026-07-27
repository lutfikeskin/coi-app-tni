import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError, getAuditEvent, getAuditEvents, getAuditOptions } from "../../api/client";
import { AuditLogPage } from "./AuditLogPage";

vi.mock("../../api/client", async () => {
  const actual = await vi.importActual<typeof import("../../api/client")>("../../api/client");
  return { ...actual, getAuditEvent: vi.fn(), getAuditEvents: vi.fn(), getAuditOptions: vi.fn() };
});

const item = {
  event_uuid: "event-1", timestamp: "2026-07-27T12:00:00", actor_email: "admin@example.com", actor_role: "admin",
  action: "policy.saved", category: "policy", outcome: "success", correlation_id: "audit-1",
  object_type: "policy", object_id: "42", object_url: "/database/policies/42", metadata: '{\n  "operation_id": "safe-1"\n}',
};

function mockPopulatedAudit() {
  vi.mocked(getAuditOptions).mockResolvedValue({ data: {
    actions: ["policy.saved"], categories: ["policy"], outcomes: ["success"], users: ["admin@example.com"], object_types: ["policy"], retention_days: 365, can_export: true,
  } });
  vi.mocked(getAuditEvents).mockResolvedValue({ data: {
    start_date: null, end_date: null, actor_email: "", action: "", category: "", outcome: "", object_type: "",
    page: 1, page_size: 100, total_items: 1, total_pages: 1, has_previous: false, has_next: false, items: [item],
  } });
  vi.mocked(getAuditEvent).mockResolvedValue({ data: item });
}

function renderAudit(initialEntry = "/app/audit-log") {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={queryClient}><MemoryRouter basename="/app" initialEntries={[initialEntry]}><AuditLogPage /></MemoryRouter></QueryClientProvider>);
}

afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("AuditLogPage", () => {
  it("renders sanitized event records, filter choices, export, and direct policy links", async () => {
    mockPopulatedAudit();
    renderAudit();
    expect(await screen.findByRole("heading", { name: "Audit Log" })).toBeTruthy();
    expect((await screen.findAllByText("policy.saved")).length).toBeGreaterThan(1);
    expect(screen.getByRole("link", { name: "policy: 42" }).getAttribute("href")).toBe("/database/policies/42");
    expect(screen.getByRole("link", { name: "Export CSV" }).getAttribute("href")).toContain("/api/v1/audit/export?");
    fireEvent.change(screen.getByLabelText("Action"), { target: { value: "policy.saved" } });
    await waitFor(() => expect(getAuditEvents).toHaveBeenLastCalledWith(expect.objectContaining({ action: "policy.saved", page: 1 }), expect.any(AbortSignal)));
  });

  it("opens a sanitized detail drawer from a URL-backed event selection", async () => {
    mockPopulatedAudit();
    renderAudit("/app/audit-log?event=event-1");
    expect(await screen.findByRole("dialog", { name: "Audit event detail" })).toBeTruthy();
    expect(await screen.findByText("Allowlisted metadata")).toBeTruthy();
    expect(getAuditEvent).toHaveBeenCalledWith("event-1", expect.any(AbortSignal));
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Audit event detail" })).toBeNull());
  });

  it("preserves a clear page-level forbidden treatment", async () => {
    const forbidden = new ApiError(403, { message: "Forbidden", error_code: "auth.missing_capability", correlation_id: "audit-forbidden", field_errors: [] });
    vi.mocked(getAuditOptions).mockRejectedValue(forbidden);
    vi.mocked(getAuditEvents).mockRejectedValue(forbidden);
    renderAudit();
    expect(await screen.findByRole("heading", { name: "Audit Log is restricted." })).toBeTruthy();
    expect(screen.getByText("Reference audit-forbidden")).toBeTruthy();
  });
});
