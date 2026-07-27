import { afterEach, describe, expect, it, vi } from "vitest";

import { getDashboardPolicyLookup, getSession, getShell } from "./client";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("API client", () => {
  it("requests the same-origin session contract", async () => {
    const payload = {
      data: {
        user_id: 7,
        email: "operator@example.com",
        display_name: null,
        role: "operator",
        capabilities: ["policy.read"],
        csrf_token: "csrf-token",
        enabled_workflows: ["foundation"],
      },
    };
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(payload), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await expect(getSession()).resolves.toEqual(payload);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/session",
      expect.objectContaining({
        credentials: "same-origin",
        headers: expect.any(Headers),
      }),
    );
    const request = fetchMock.mock.calls[0]?.[1] as RequestInit;
    expect(new Headers(request.headers).get("Accept")).toBe("application/json");
    expect(new Headers(request.headers).get("X-Correlation-ID")).toBeTruthy();

    const mutationMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ data: {} }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", mutationMock);
    const { apiRequest } = await import("./client");

    await apiRequest("/api/v1/example", {
      method: "POST",
      idempotencyKey: "request-1",
    });

    const mutation = mutationMock.mock.calls[0]?.[1] as RequestInit;
    const mutationHeaders = new Headers(mutation.headers);
    expect(mutationHeaders.get("X-CSRF-Token")).toBe("csrf-token");
    expect(mutationHeaders.get("Idempotency-Key")).toBe("request-1");
  });

  it("loads the shell contract independently from the session", async () => {
    const payload = {
      data: {
        navigation: [],
        settings_href: null,
        gmail: {
          configured: false,
          state: "unconfigured",
          label: "Gmail not configured",
          authorized_email: null,
          connect_allowed: false,
          disconnect_allowed: false,
        },
        gemini: { state: "unconfigured", label: "Not configured" },
        usage: {
          state: "available",
          label: "Usage available",
          daily_cost: 0,
          daily_calls: 0,
        },
      },
    };
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(payload), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await expect(getShell()).resolves.toEqual(payload);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/shell",
      expect.objectContaining({ credentials: "same-origin" }),
    );
  });

  it("maps the safe backend error envelope", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            message: "Authentication is required.",
            error_code: "auth.unauthorized",
            correlation_id: "1234",
            field_errors: [],
          }),
          { status: 401, headers: { "Content-Type": "application/json" } },
        ),
      ),
    );

    await expect(getSession()).rejects.toMatchObject({
      status: 401,
      code: "auth.unauthorized",
      correlationId: "1234",
    });
  });

  it("encodes dashboard lookup terms without changing the typed response", async () => {
    const payload = { data: { query: "A&B Freight", total_items: 0, items: [] } };
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(payload), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await expect(getDashboardPolicyLookup("A&B Freight")).resolves.toEqual(payload);
    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      "/api/v1/dashboard/policy-lookup?query=A%26B+Freight",
    );
  });
});
