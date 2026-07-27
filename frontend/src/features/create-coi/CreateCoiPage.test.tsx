import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import * as client from "../../api/client";
import { CreateCoiPage } from "./CreateCoiPage";

function renderPage(initial = "/coi/create?policy_id=41") {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initial]}>
        <Routes>
          <Route path="/coi/create" element={<CreateCoiPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("CreateCoiPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("loads the workspace and shows policy context", async () => {
    vi.spyOn(client, "getCoiWorkspace").mockResolvedValue({
      data: {
        mode: "single",
        search_query: "",
        selected_policy_id: 41,
        selected_holder_name: null,
        selected_holder_names: [],
        policy: {
          policy_id: 41,
          policy_number: "COI-API-1",
          insured_name: "Ada Lovelace",
          status: "active",
          vehicle_count: 1,
          driver_count: 0,
          eligible: true,
        },
        search_results: [
          {
            id: 41,
            policy_number: "COI-API-1",
            insured_name: "Ada Lovelace",
            status: "active",
          },
        ],
        compose: {
          has_general_liability: true,
          gl_limits_preset: "$2,000,000",
          has_auto_liability: true,
          liability_limit: "1,000,000",
          description: "Operations",
          vehicles: [],
          gl_custom_fields: [],
          insured_name: "Ada Lovelace",
        },
        coi_type: "Additional Insured",
        mode_options: [
          { value: "single", label: "Single holder" },
          { value: "bulk", label: "Bulk holders" },
        ],
        coi_type_options: [{ value: "Additional Insured", label: "Additional Insured" }],
        gl_limits_options: ["$2,000,000", "Custom"],
        desc_font_sizes: [8],
        max_bulk_holders: 25,
      },
    });
    vi.spyOn(client, "searchCoiHolders").mockResolvedValue({
      data: {
        query: "",
        options: [{ name: "Acme Logistics", address_summary: "Chicago, IL", selected: false }],
        selected_names: [],
        match_count: 1,
        has_more: false,
        result_limit: 10,
      },
    });
    vi.spyOn(client, "previewCoiCertificate").mockResolvedValue({
      data: {
        validation: { ok: true, errors: [], warnings: [] },
        preview: null,
      },
    });

    renderPage();

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Create COI" })).toBeTruthy();
    });
    expect(screen.getAllByText("COI-API-1").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Ada Lovelace").length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "Validate composition" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Generate PDF" })).toBeTruthy();
    expect(screen.getByText(/Select a holder and insured to view the certificate preview/i)).toBeTruthy();
  });

  it("shows generated download actions and Gmail unavailable guidance", async () => {
    vi.spyOn(client, "getCoiWorkspace").mockResolvedValue({
      data: {
        mode: "single",
        search_query: "",
        selected_policy_id: 41,
        selected_holder_name: "Acme Logistics",
        selected_holder_names: ["Acme Logistics"],
        policy: {
          policy_id: 41,
          policy_number: "COI-API-1",
          insured_name: "Ada Lovelace",
          status: "active",
          vehicle_count: 1,
          driver_count: 0,
          eligible: true,
        },
        search_results: [],
        compose: {
          has_general_liability: true,
          gl_limits_preset: "$2,000,000",
          has_auto_liability: true,
          liability_limit: "1,000,000",
          description: "Operations",
          vehicles: [],
          gl_custom_fields: [],
          insured_name: "Ada Lovelace",
          holder_name: "Acme Logistics",
        },
        coi_type: "Additional Insured",
        mode_options: [
          { value: "single", label: "Single holder" },
          { value: "bulk", label: "Bulk holders" },
        ],
        coi_type_options: [{ value: "Additional Insured", label: "Additional Insured" }],
        gl_limits_options: ["$2,000,000"],
        desc_font_sizes: [8],
        max_bulk_holders: 25,
      },
    });
    vi.spyOn(client, "searchCoiHolders").mockResolvedValue({
      data: {
        query: "",
        options: [{ name: "Acme Logistics", address_summary: "Chicago, IL", selected: true }],
        selected_names: ["Acme Logistics"],
        match_count: 1,
        has_more: false,
        result_limit: 10,
      },
    });
    vi.spyOn(client, "previewCoiCertificate").mockResolvedValue({
      data: {
        validation: { ok: true, errors: [], warnings: [] },
        preview: {
          job_uuid: "preview-1",
          artifact_uuid: "art-1",
          filename: "preview.pdf",
          byte_count: 12,
          content_type: "application/pdf",
          artifact_href: "/api/v1/coi/preview/preview-1/artifact",
        },
      },
    });
    vi.spyOn(client, "getCoiJob").mockResolvedValue({
      data: {
        job_uuid: "job-1",
        status: "succeeded",
        policy_id: 41,
        policy_number: "COI-API-1",
        insured_name: "Ada Lovelace",
        holder_name: "Acme Logistics",
        filename: "certificate.pdf",
        artifact_ready: true,
        previewable: true,
        is_bulk: false,
        download_href: "/api/v1/coi/jobs/job-1/artifact",
        preview_href: "/api/v1/coi/jobs/job-1/preview",
        gmail: {
          job_uuid: "job-1",
          is_bulk: false,
          connected: false,
          status_label: "Gmail disconnected",
          error: "",
          show_panel: true,
          disabled_reason: "Connect Gmail above to draft an email.",
          single: {
            job_uuid: "job-1",
            holder_name: "Acme Logistics",
            default_recipient: "risk@acme.example",
            default_subject: "Certificate",
            default_body: "Body",
            history: [],
            show_create_form: true,
            show_recipient_field: true,
            create_button_label: "Create Gmail draft",
            show_reconcile_form: false,
            show_create_another_form: false,
          },
        },
      },
    });

    renderPage("/coi/create?policy_id=41&holder=Acme%20Logistics&job=job-1");

    await waitFor(() => {
      expect(screen.getByText("Certificate generated.")).toBeTruthy();
    });
    expect(screen.getByRole("link", { name: "Download PDF" })).toBeTruthy();
    expect(screen.getByText(/Connect Gmail above to draft an email/i)).toBeTruthy();
  });
});
