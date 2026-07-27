import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  ApiError,
  getTelemetryEvents,
  getTelemetryIncidents,
  getTelemetryOverview,
  getTelemetryUsage,
} from "../../api/client";
import { TelemetryPage } from "./TelemetryPage";

vi.mock("../../api/client", async () => {
  const actual = await vi.importActual<typeof import("../../api/client")>("../../api/client");
  return {
    ...actual,
    getTelemetryEvents: vi.fn(),
    getTelemetryIncidents: vi.fn(),
    getTelemetryOverview: vi.fn(),
    getTelemetryUsage: vi.fn(),
  };
});

const refreshedAt = "2026-07-27T12:00:00";
const page = { page: 1, page_size: 25, total_items: 1, total_pages: 1, has_previous: false, has_next: false };

function mockPopulatedTelemetry() {
  vi.mocked(getTelemetryOverview).mockResolvedValue({ data: {
    range_label: "Last 30 days",
    range_options: ["Last 24 hours", "Last 7 days", "Last 30 days", "Last 90 days", "All time"],
    retention_days: 90,
    refreshed_at: refreshedAt,
    health: { label: "Watch", tone: "watch", note: "Monitor extraction quality and retry behavior" },
    usage: { calls: 12, success: 11, issues: 1, spend: 0.1234, input_tokens: 1200, output_tokens: 240, avg_latency_ms: 340 },
    previous_usage: { calls: 8, success: 8, issues: 0, spend: 0.08, input_tokens: 800, output_tokens: 160, avg_latency_ms: 300 },
    extraction: { started: 10, completed_success: 7, completed_cache: 2, completed_non_extractable: 0, completed_total: 9, failed: 1, total: 10, failure_rate: 10, cache_hits: 2, avg_duration_ms: 820 },
    previous_extraction: { started: 8, completed_success: 7, completed_cache: 1, completed_non_extractable: 0, completed_total: 8, failed: 0, total: 8, failure_rate: 0, cache_hits: 1, avg_duration_ms: 700 },
    coi: { single: 4, bulk: 6, failures: 1, total: 10 },
    previous_coi: { single: 3, bulk: 2, failures: 0, total: 5 },
    retries: 3,
    previous_retries: 1,
  } });
  vi.mocked(getTelemetryUsage).mockResolvedValue({ data: {
    range_label: "Last 30 days", refreshed_at: refreshedAt,
    aggregate: { calls: 12, success: 11, issues: 1, spend: 0.1234, input_tokens: 1200, output_tokens: 240, avg_latency_ms: 340 },
    breakdown: [{ label: "extraction", status: "success", count: 11, cost: 0.1, avg_latency_ms: 320, aggregate_value: 0 }],
    rows: [{ timestamp: refreshedAt, model: "gemini-3.1-flash-lite", request_type: "extraction", status: "success", input_tokens: 100, output_tokens: 20, cost: 0.01, latency_ms: 320, correlation_id: "usage-1" }],
    page,
  } });
  vi.mocked(getTelemetryIncidents).mockResolvedValue({ data: {
    range_label: "Last 30 days", refreshed_at: refreshedAt,
    items: [{ timestamp: refreshedAt, source: "llm_usage", event: "extraction", status: "failure", detail: "timeout", correlation_id: "incident-1" }],
  } });
  vi.mocked(getTelemetryEvents).mockResolvedValue({ data: {
    range_label: "Last 30 days", refreshed_at: refreshedAt,
    summary: [{ label: "extraction_completed", status: "success", count: 9, cost: 0, avg_latency_ms: 0, aggregate_value: 9 }],
    rows: [{ timestamp: refreshedAt, event: "extraction_completed", category: "extraction", status: "success", correlation_id: "event-1", count: 1, duration_ms: 820 }],
    page,
  } });
}

function renderTelemetry(initialEntry = "/app/telemetry") {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter basename="/app" initialEntries={[initialEntry]}>
        <TelemetryPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("TelemetryPage", () => {
  it("renders all truthful regions and URL-backed range selection", async () => {
    mockPopulatedTelemetry();
    renderTelemetry("/app/telemetry?range=Last%207%20days&event_page=2&usage_page=3");

    expect(await screen.findByRole("heading", { name: "Telemetry" })).toBeTruthy();
    expect(await screen.findByText("Watch")).toBeTruthy();
    expect(screen.getByText("10.0%")).toBeTruthy();
    expect(screen.getByText("Recent incidents")).toBeTruthy();
    expect(screen.getByText("Event summary")).toBeTruthy();
    expect(getTelemetryOverview).toHaveBeenCalledWith("Last 7 days", expect.any(AbortSignal));
    expect(getTelemetryEvents).toHaveBeenCalledWith("Last 7 days", 2, expect.any(AbortSignal));
    expect(getTelemetryUsage).toHaveBeenCalledWith("Last 7 days", 3, expect.any(AbortSignal));

    fireEvent.change(screen.getByLabelText("Time range"), { target: { value: "Last 90 days" } });
    await waitFor(() => expect(getTelemetryOverview).toHaveBeenCalledWith("Last 90 days", expect.any(AbortSignal)));
    expect(getTelemetryEvents).toHaveBeenCalledWith("Last 90 days", 1, expect.any(AbortSignal));
    expect(getTelemetryUsage).toHaveBeenCalledWith("Last 90 days", 1, expect.any(AbortSignal));
  });

  it("keeps successful regions usable when one region fails and retries it", async () => {
    mockPopulatedTelemetry();
    vi.mocked(getTelemetryIncidents).mockRejectedValueOnce(new Error("incidents unavailable"));
    renderTelemetry();

    expect(await screen.findByText("This region could not be loaded.")).toBeTruthy();
    expect(screen.getByText("LLM usage")).toBeTruthy();
    vi.mocked(getTelemetryIncidents).mockResolvedValue({ data: { range_label: "Last 30 days", refreshed_at: refreshedAt, items: [] } });
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(getTelemetryIncidents).toHaveBeenCalledTimes(2));
    expect(await screen.findByText("No incidents in the selected range.")).toBeTruthy();
  });

  it("shows explicit empty guidance without fabricated rows", async () => {
    mockPopulatedTelemetry();
    vi.mocked(getTelemetryUsage).mockResolvedValue({ data: {
      range_label: "Last 30 days", refreshed_at: refreshedAt,
      aggregate: { calls: 0, success: 0, issues: 0, spend: 0, input_tokens: 0, output_tokens: 0, avg_latency_ms: 0 },
      breakdown: [], rows: [], page: { ...page, total_items: 0 },
    } });
    vi.mocked(getTelemetryIncidents).mockResolvedValue({ data: { range_label: "Last 30 days", refreshed_at: refreshedAt, items: [] } });
    vi.mocked(getTelemetryEvents).mockResolvedValue({ data: { range_label: "Last 30 days", refreshed_at: refreshedAt, summary: [], rows: [], page: { ...page, total_items: 0 } } });
    renderTelemetry();

    expect(await screen.findByText("No LLM usage rows for this range.")).toBeTruthy();
    expect(screen.getByText("No incidents in the selected range.")).toBeTruthy();
    expect(screen.getByText("No telemetry events for this range.")).toBeTruthy();
    expect(screen.queryByText("timeout")).toBeNull();
  });

  it("uses page-level recovery when every region fails", async () => {
    const failure = new Error("unavailable");
    vi.mocked(getTelemetryOverview).mockRejectedValue(failure);
    vi.mocked(getTelemetryUsage).mockRejectedValue(failure);
    vi.mocked(getTelemetryIncidents).mockRejectedValue(failure);
    vi.mocked(getTelemetryEvents).mockRejectedValue(failure);
    renderTelemetry();

    expect(await screen.findByRole("heading", { name: "Telemetry could not be loaded." })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
  });

  it("paginates raw rows independently and preserves the other page", async () => {
    mockPopulatedTelemetry();
    vi.mocked(getTelemetryUsage).mockResolvedValue({ data: {
      range_label: "Last 30 days", refreshed_at: refreshedAt,
      aggregate: { calls: 30, success: 30, issues: 0, spend: 0.3, input_tokens: 3000, output_tokens: 600, avg_latency_ms: 320 },
      breakdown: [], rows: [], page: { ...page, total_items: 30, total_pages: 2, has_next: true },
    } });
    renderTelemetry("/app/telemetry?event_page=4");

    const rawUsageSummary = await screen.findByText("Raw recent LLM usage");
    fireEvent.click(rawUsageSummary);
    const rawUsage = rawUsageSummary.closest("details");
    expect(rawUsage?.open).toBe(true);
    const usagePages = await screen.findByRole("navigation", { name: "LLM usage pages" });
    fireEvent.click(within(usagePages).getByRole("button", { name: "Next" }));
    await waitFor(() => expect(getTelemetryUsage).toHaveBeenCalledWith("Last 30 days", 2, expect.any(AbortSignal)));
    expect(getTelemetryEvents).toHaveBeenLastCalledWith("Last 30 days", 4, expect.any(AbortSignal));
    expect(rawUsage?.open).toBe(true);
  });

  it("renders the admin-only forbidden treatment", async () => {
    const forbidden = new ApiError(403, { message: "Forbidden", error_code: "auth.missing_capability", correlation_id: "forbidden-ref", field_errors: [] });
    vi.mocked(getTelemetryOverview).mockRejectedValue(forbidden);
    vi.mocked(getTelemetryUsage).mockRejectedValue(forbidden);
    vi.mocked(getTelemetryIncidents).mockRejectedValue(forbidden);
    vi.mocked(getTelemetryEvents).mockRejectedValue(forbidden);
    renderTelemetry();

    expect(await screen.findByRole("heading", { name: "Telemetry is restricted." })).toBeTruthy();
    expect(screen.getByText("Reference forbidden-ref")).toBeTruthy();
  });
});
