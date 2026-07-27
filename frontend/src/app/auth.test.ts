import { describe, expect, it, vi, afterEach } from "vitest";

import { redirectToSignIn, returnTargetFromLocation } from "./auth";

describe("returnTargetFromLocation", () => {
  it("keeps /app paths and drops nested next params", () => {
    expect(
      returnTargetFromLocation("/app/policies/process", "?next=%2Fapp%2F&page=2"),
    ).toBe("/app/policies/process?page=2");
  });

  it("falls back to /app/ for non-app paths", () => {
    expect(returnTargetFromLocation("/dashboard", "")).toBe("/app/");
  });

  it("truncates oversized return targets", () => {
    const huge = `?${"a".repeat(600)}=1`;
    expect(returnTargetFromLocation("/app/", huge)).toBe("/app/");
  });
});

describe("redirectToSignIn", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("sends the browser to the Vite-proxied auth gate", () => {
    const assign = vi.fn();
    vi.stubGlobal("location", {
      pathname: "/app/",
      search: "?next=%2Fapp%2F%3Fnext%3D%252Fapp%252F",
      hash: "",
      assign,
    });

    redirectToSignIn();

    expect(assign).toHaveBeenCalledWith("/auth/sign-in?next=%2Fapp%2F");
  });
});
