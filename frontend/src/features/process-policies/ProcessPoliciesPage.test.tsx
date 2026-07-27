import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  getProcessPoliciesOptions,
  getProcessPoliciesQueue,
  getProcessPoliciesRuns,
  saveExtractedProcessPoliciesJob,
} from "../../api/client";
import { ProcessPoliciesPage } from "./ProcessPoliciesPage";

vi.mock("../../api/client", async () => {
  const actual = await vi.importActual<typeof import("../../api/client")>("../../api/client");
  return {
    ...actual,
    getProcessPoliciesOptions: vi.fn(),
    getProcessPoliciesQueue: vi.fn(),
    getProcessPoliciesRuns: vi.fn(),
    uploadProcessPoliciesDocuments: vi.fn(),
    cancelProcessPoliciesJob: vi.fn(),
    retryProcessPoliciesJob: vi.fn(),
    saveExtractedProcessPoliciesJob: vi.fn(),
  };
});

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter basename="/app" initialEntries={["/app/policies/process"]}>
        <ProcessPoliciesPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("ProcessPoliciesPage", () => {
  it("renders upload options, queue rails, and history", async () => {
    vi.mocked(getProcessPoliciesOptions).mockResolvedValue({
      data: {
        extraction_enabled: true,
        max_files: 10,
        max_bytes: 10_000_000,
        max_bytes_label: "9 MiB",
        note: "Upload PDFs to enqueue durable extraction jobs.",
        policy_type_options: [
          { value: "", label: "Auto-detect (recommended)", selected: false },
          { value: "commercial_auto", label: "Commercial Auto", selected: true },
        ],
        gemini_state: "configured",
        gemini_label: "Configured",
        manual_entry_href: "/app/policies/process/manual",
      },
    });
    vi.mocked(getProcessPoliciesQueue).mockResolvedValue({
      data: {
        empty: false,
        poll: true,
        inflight: [
          {
            job_uuid: "job-1",
            filename: "policy.pdf",
            status: "processing",
            status_label: "Processing",
            attempt_count: 1,
            created_at: "2026-07-27 12:00",
            error_message: "",
            error_code: null,
            review_href: null,
            job_href: "/app/policies/process/jobs/job-1",
            can_cancel: true,
            can_retry: false,
            retry_unavailable_reason: "",
            decision: null,
          },
        ],
        decisions: [
          {
            job_uuid: "job-2",
            filename: "ready.pdf",
            status: "reviewing",
            status_label: "Ready",
            attempt_count: 1,
            created_at: "2026-07-27 12:01",
            error_message: "",
            error_code: null,
            review_href: "/app/policies/process/jobs/job-2/review",
            job_href: "/app/policies/process/jobs/job-2",
            can_cancel: false,
            can_retry: false,
            retry_unavailable_reason: "",
            decision: {
              decision_available: true,
              can_save_extracted: true,
              save_idempotency_key: "save-key",
              has_existing_policy: false,
              requires_update_confirmation: false,
              is_noop_match: false,
              completion_message: "Extraction is complete.",
              completion_warning: "",
              unavailable_reason: "",
              review_href: "/app/policies/process/jobs/job-2/review",
              diff_rows: [],
            },
          },
        ],
        recent: [],
      },
    });
    vi.mocked(getProcessPoliciesRuns).mockResolvedValue({
      data: {
        page: 1,
        page_size: 25,
        total_items: 1,
        total_pages: 1,
        has_previous: false,
        has_next: false,
        empty: false,
        migration_note: "Each completed document has its own Save or Review decision.",
        items: [
          {
            id: 9,
            status: "succeeded",
            correlation_id: "corr-9",
            document_sha256_short: "abcdef",
            started_at: "2026-07-27 11:00",
            completed_at: "2026-07-27 11:01",
            duration_label: "1s",
            document_type: "policy",
            policy_type: "AL",
            model: "flash",
            policy_id_label: "—",
            detail_href: "/app/policies/process/runs/9",
          },
        ],
      },
    });
    vi.mocked(saveExtractedProcessPoliciesJob).mockResolvedValue({
      data: {
        disposition: "saved",
        job_uuid: "job-2",
        next_job_uuid: null,
        policy_id: 1,
      },
    });

    renderPage();

    expect(await screen.findByRole("heading", { name: "Process Policies" })).toBeTruthy();
    expect(await screen.findByText(/Upload PDFs to enqueue durable extraction jobs/)).toBeTruthy();
    expect(await screen.findByText("policy.pdf")).toBeTruthy();
    expect(screen.getByText("ready.pdf")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Review before Saving" }).getAttribute("href")).toBe(
      "/app/policies/process/jobs/job-2/review",
    );
    expect(screen.getByText("Extraction history")).toBeTruthy();
    expect(screen.getByText("succeeded")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Save to the Database" }));
    await waitFor(() => {
      expect(saveExtractedProcessPoliciesJob).toHaveBeenCalledWith(
        "job-2",
        expect.objectContaining({ confirm_existing_update: false }),
        "save-key",
      );
    });
  });
});
