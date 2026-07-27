import { cleanup, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { App } from "./App";
import { ApiError, getSession, getShell } from "./api/client";

vi.mock("./api/client", async () => {
  const actual = await vi.importActual<typeof import("./api/client")>("./api/client");
  return {
    ...actual,
    getSession: vi.fn(),
    getShell: vi.fn(),
  };
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("App bootstrap states", () => {
  it("renders an explicit forbidden state without exposing shell navigation", async () => {
    vi.mocked(getSession).mockResolvedValue({
      data: {
        user_id: 7,
        email: "operator@example.com",
        display_name: null,
        role: "operator",
        capabilities: ["policy.read"],
        csrf_token: "csrf-token",
        enabled_workflows: ["foundation"],
      },
    });
    vi.mocked(getShell).mockRejectedValue(
      new ApiError(403, {
        message: "Access is forbidden.",
        error_code: "auth.forbidden",
        correlation_id: "forbidden-reference",
        field_errors: [],
      }),
    );
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <App />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(
      await screen.findByRole("heading", {
        name: "You do not have access to this workspace.",
      }),
    ).toBeTruthy();
    expect(screen.getByText("Reference forbidden-reference")).toBeTruthy();
    expect(screen.queryByLabelText("Application navigation")).toBeNull();
    expect(getSession).toHaveBeenCalledOnce();
    expect(getShell).toHaveBeenCalledOnce();
  });
});
