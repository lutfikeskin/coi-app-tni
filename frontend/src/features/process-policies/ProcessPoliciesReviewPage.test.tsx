import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  ApiError,
  getProcessPoliciesReview,
  saveProcessPoliciesReview,
  skipProcessPoliciesReview,
  upsertProcessPoliciesReviewDraft,
} from "../../api/client";
import { ProcessPoliciesReviewPage } from "./ProcessPoliciesReviewPage";

vi.mock("../../api/client", async () => {
  const actual = await vi.importActual<typeof import("../../api/client")>("../../api/client");
  return {
    ...actual,
    getProcessPoliciesReview: vi.fn(),
    upsertProcessPoliciesReviewDraft: vi.fn(),
    discardProcessPoliciesReviewDraft: vi.fn(),
    saveProcessPoliciesReview: vi.fn(),
    skipProcessPoliciesReview: vi.fn(),
  };
});

const reviewData = {
  job_uuid: "job-9",
  available: true,
  unavailable_reason: null,
  display_filename: "review.pdf",
  extraction_run_id: 3,
  document_type: "policy",
  policy_type: "commercial_auto",
  extractable: true,
  classification_summary: "Commercial Auto policy",
  policy_fields: [],
  editable_policy_fields: [
    {
      name: "insured_name",
      label: "Insured name",
      input_type: "text",
      value: "Ada Lovelace",
      error: "",
      confidence: "high",
      evidence_page: 1,
      evidence_snippet: "Ada Lovelace",
      edited: false,
      extracted_value: "Ada Lovelace",
    },
  ],
  coverages: [],
  vehicles: [],
  drivers: [],
  interests: [],
  evidence_fields: [],
  repair_notes: [],
  duplicate: null,
  coverage_truncated: false,
  vehicle_truncated: false,
  driver_truncated: false,
  interest_truncated: false,
  review_disposition: null,
  review_policy_id: null,
  can_save: true,
  can_skip: true,
  save_idempotency_key: "save-review-key",
  skip_idempotency_key: "skip-review-key",
  vehicle_editor: null,
  driver_editor: null,
  coverage_editor: null,
  interest_editor: null,
  draft_version: 0,
  has_draft: false,
  has_source_document: true,
  document_href: "/api/v1/process-policies/jobs/job-9/document",
  is_endorsement: false,
  endorsement_fields: [],
  unknown_fields: [],
  low_confidence_count: 0,
  medium_confidence_count: 0,
  confidence_filter: "",
  customer_match: null,
  diff_rows: [],
  related_policies: [],
  selected_duplicate_action: "",
  queue_href: "/app/policies/process",
  job_href: "/app/policies/process/jobs/job-9",
  draft_notice: "",
  draft_notice_tone: "",
};

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter basename="/app" initialEntries={["/app/policies/process/jobs/job-9/review"]}>
        <Routes>
          <Route path="policies/process/jobs/:jobUuid/review" element={<ProcessPoliciesReviewPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("ProcessPoliciesReviewPage", () => {
  it("loads the PDF iframe and saves review edits", async () => {
    vi.mocked(getProcessPoliciesReview).mockResolvedValue({ data: reviewData });
    vi.mocked(upsertProcessPoliciesReviewDraft).mockResolvedValue({
      data: {
        ...reviewData,
        draft_version: 1,
        has_draft: true,
        draft_notice: "Draft saved.",
        draft_notice_tone: "success",
      },
    });
    vi.mocked(saveProcessPoliciesReview).mockResolvedValue({
      data: {
        disposition: "saved",
        job_uuid: "job-9",
        next_job_uuid: null,
        policy_id: 11,
        message: "Saved.",
      },
    });

    renderPage();

    expect(await screen.findByRole("heading", { name: "review.pdf" })).toBeTruthy();
    expect(screen.getByTitle("Source PDF for review.pdf").getAttribute("src")).toBe(
      "/api/v1/process-policies/jobs/job-9/document",
    );

    fireEvent.change(screen.getByDisplayValue("Ada Lovelace"), { target: { value: "Ada L." } });
    fireEvent.click(screen.getByRole("button", { name: "Confirm & Save" }));
    await waitFor(() => {
      expect(saveProcessPoliciesReview).toHaveBeenCalledWith(
        "job-9",
        expect.objectContaining({
          policy_overrides: expect.objectContaining({ insured_name: "Ada L." }),
        }),
        "save-review-key",
      );
    });
  }, 15_000);

  it("surfaces draft conflicts and can discard the review item", async () => {
    vi.mocked(getProcessPoliciesReview).mockResolvedValue({ data: reviewData });
    vi.mocked(upsertProcessPoliciesReviewDraft).mockRejectedValue(
      new ApiError(409, {
        error_code: "resource.stale_version",
        message: "This review draft changed after you opened it. Reload and try again.",
        correlation_id: "corr-1",
        field_errors: [],
      }),
    );
    vi.mocked(skipProcessPoliciesReview).mockResolvedValue({
      data: {
        disposition: "discarded",
        job_uuid: "job-9",
        next_job_uuid: null,
        policy_id: null,
        message: "Discarded.",
      },
    });

    renderPage();
    expect(await screen.findByDisplayValue("Ada Lovelace")).toBeTruthy();
    fireEvent.change(screen.getByDisplayValue("Ada Lovelace"), { target: { value: "Stale" } });
    await waitFor(
      () => {
        expect(upsertProcessPoliciesReviewDraft).toHaveBeenCalled();
      },
      { timeout: 5_000 },
    );
    expect(
      await screen.findByText(/record changed|changed after you opened/i),
    ).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Discard" }));
    await waitFor(() => {
      expect(skipProcessPoliciesReview).toHaveBeenCalledWith("job-9", "skip-review-key");
    });
  }, 15_000);
});
