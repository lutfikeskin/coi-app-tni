import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  addDatabaseCustomerEntity,
  getDatabasePolicyHistory,
  updateDatabaseCustomerName,
  updateDatabasePolicy,
  updateDatabasePolicyVehicles,
} from "../../api/client";
import type { CustomerDetailData, PolicyDetailData } from "../../api/schema.generated";
import { CustomerIdentityEditor } from "./CustomerIdentityEditor";
import { PolicyCollectionEditor } from "./PolicyCollectionEditor";
import { PolicyDetailsEditor } from "./PolicyDetailsEditor";
import { PolicyHistory } from "./PolicyHistory";

vi.mock("../../api/client", async () => ({
  ...(await vi.importActual<typeof import("../../api/client")>("../../api/client")),
  addDatabaseCustomerEntity: vi.fn(), getDatabasePolicyHistory: vi.fn(),
  updateDatabaseCustomerName: vi.fn(), updateDatabasePolicy: vi.fn(),
  updateDatabasePolicyVehicles: vi.fn(),
}));

const policy: PolicyDetailData = {
  id: 41, version: 3, policy_number: "POL-0041", insured_name: "Pacific Freight",
  business_name: null, carrier_name: "Northstar", underwriter_name: null, naic_number: "12345",
  policy_type: "commercial_auto", status: "active", effective_date: "2026-01-01", expiration_date: "2027-01-01",
  premium: "1000", address: "", financial_responsibility_name: null, insured_address: null,
  insured_city: null, insured_state_code: null, insured_zip: null, coverages: [], drivers: [], additional_interests: [],
  vehicles: [{ year: 2025, make: "Volvo", model: "VNL", vin: "VIN001", vehicle_type: "Tractor", gvw: 80000, chassis: null, body: null }],
};

const customer: CustomerDetailData = {
  id: 7, version: 2, full_name: "Pacific Owner", primary_email: null, primary_phone: null,
  needs_real_name_entry: false, created_at: null, account_name: null, account_type: null, account_status: null,
  party_name: null, party_type: null, party_status: null, entities: [], aliases: [], policies: [], is_orphan: false,
};

function wrapper(children: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter>{children}</MemoryRouter></QueryClientProvider>);
}

afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("Database mutation workflows", () => {
  it("reviews scalar changes before saving with the current version", async () => {
    vi.mocked(updateDatabasePolicy).mockResolvedValue({ data: { policy: { ...policy, carrier_name: "Atlas", version: 4 }, message: "Policy updated.", replayed: false } });
    const dirty = vi.fn();
    wrapper(<PolicyDetailsEditor policy={policy} onDirty={dirty} onSaved={vi.fn()} reloadVersion={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Carrier"), { target: { value: "Atlas" } });
    expect(dirty).toHaveBeenLastCalledWith(true);
    fireEvent.click(screen.getByRole("button", { name: "Review changes" }));
    expect(screen.getByText("Northstar")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Confirm and save" }));
    await waitFor(() => expect(updateDatabasePolicy).toHaveBeenCalledWith(41, expect.objectContaining({ expected_version: 3, carrier_name: "Atlas" }), expect.any(String)));
    expect((await screen.findByRole("status")).textContent).toContain("Policy updated.");
  });

  it("adds and reviews collection rows before replacing the collection", async () => {
    vi.mocked(updateDatabasePolicyVehicles).mockResolvedValue({ data: { policy: { ...policy, version: 4 }, message: "Vehicles updated.", replayed: false } });
    wrapper(<PolicyCollectionEditor kind="vehicles" policy={{ ...policy, vehicles: [] }} options={{ coverage_codes: [], interest_types: [] }} onDirty={vi.fn()} onSaved={vi.fn()} reloadVersion={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Add vehicle" }));
    fireEvent.change(screen.getByLabelText("VIN"), { target: { value: "VIN002" } });
    fireEvent.click(screen.getByRole("button", { name: "Review changes" }));
    expect(screen.getByText("This will replace 0 existing rows with 1 rows.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Confirm and save" }));
    await waitFor(() => expect(updateDatabasePolicyVehicles).toHaveBeenCalledWith(41, expect.objectContaining({ expected_version: 3, items: [expect.objectContaining({ vin: "VIN002" })] }), expect.any(String)));
    const items = vi.mocked(updateDatabasePolicyVehicles).mock.calls[0][1].items as Array<Record<string, string>>;
    expect(items[0]).not.toHaveProperty("_rowId");
  });

  it("keeps neighboring row values when a middle collection row is removed", () => {
    const multiVehiclePolicy = {
      ...policy,
      vehicles: [
        { year: 2023, make: "Ford", model: "Transit", vin: "VIN-A", vehicle_type: "Van", gvw: null, chassis: null, body: null },
        { year: 2024, make: "Chevy", model: "Express", vin: "VIN-B", vehicle_type: "Van", gvw: null, chassis: null, body: null },
        { year: 2025, make: "Volvo", model: "VNL", vin: "VIN-C", vehicle_type: "Tractor", gvw: null, chassis: null, body: null },
      ],
    };
    wrapper(<PolicyCollectionEditor kind="vehicles" policy={multiVehiclePolicy} options={{ coverage_codes: [], interest_types: [] }} onDirty={vi.fn()} onSaved={vi.fn()} reloadVersion={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Remove vehicle 2" }));
    const vins = screen.getAllByLabelText("VIN").map((input) => (input as HTMLInputElement).value);
    expect(vins).toEqual(["VIN-A", "VIN-C"]);
  });

  it("keeps customer identity mutations versioned and refreshes the returned customer", async () => {
    const updated = { ...customer, version: 3, full_name: "Taylor Owner" };
    vi.mocked(updateDatabaseCustomerName).mockResolvedValue({ data: { customer: updated, message: "Customer name updated.", replayed: false } });
    const saved = vi.fn();
    wrapper(<CustomerIdentityEditor customer={customer} onSaved={saved} reloadVersion={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Full name"), { target: { value: "Taylor Owner" } });
    fireEvent.click(screen.getByRole("button", { name: "Save personal name" }));
    await waitFor(() => expect(updateDatabaseCustomerName).toHaveBeenCalledWith(7, { expected_version: 2, full_name: "Taylor Owner" }, expect.any(String)));
    expect(saved).toHaveBeenCalledWith(updated);
    expect(addDatabaseCustomerEntity).not.toHaveBeenCalled();
  });

  it("renders a truthful, paginated policy history timeline", async () => {
    vi.mocked(getDatabasePolicyHistory).mockResolvedValue({ data: { policy_id: 41, page: 1, page_size: 20, total_items: 1, total_pages: 1, has_previous: false, has_next: false, items: [{ id: 9, timestamp: "2026-07-27T09:00:00Z", source: "react_api", event_type: "updated", policy_version: 4, display_kind: "Policy details updated", changes: [{ field: "carrier_name", old_value: "Northstar", new_value: "Atlas" }] }] } });
    wrapper(<PolicyHistory policyId={41} />);
    expect(await screen.findByText("Policy Details Updated")).toBeTruthy();
    expect(screen.getByText("Northstar → Atlas")).toBeTruthy();
    expect(screen.getByText("Page 1 of 1")).toBeTruthy();
  });
});
