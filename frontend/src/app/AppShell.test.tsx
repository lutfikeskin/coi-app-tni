import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { SessionData, ShellData } from "../api/schema.generated";
import { AppShell } from "./AppShell";

const session: SessionData = {
  user_id: 7,
  email: "operator@example.com",
  display_name: "Maya Patel",
  role: "operator",
  capabilities: ["policy.read"],
  csrf_token: "csrf-token",
  enabled_workflows: ["foundation"],
};

const shell: ShellData = {
  navigation: [
    { key: "dashboard", label: "Dashboard", href: "/dashboard", group: "primary" },
    { key: "database", label: "Database", href: "/database", group: "primary" },
  ],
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
};

function mockMedia(matches: boolean) {
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });
}

beforeEach(() => {
  mockMedia(true);
});

afterEach(() => {
  cleanup();
  document.body.className = "";
  vi.unstubAllGlobals();
});

describe("AppShell", () => {
  it("renders only server-authorized destinations and working server actions", () => {
    render(
      <MemoryRouter>
        <AppShell session={session} shell={shell}>
          <h1>Application shell is ready.</h1>
        </AppShell>
      </MemoryRouter>,
    );

    expect(screen.getByRole("link", { name: "Dashboard" }).getAttribute("href")).toBe(
      "/dashboard",
    );
    expect(screen.getByRole("link", { name: "Database" }).getAttribute("href")).toBe(
      "/database",
    );
    expect(screen.queryByRole("link", { name: "Telemetry" })).toBeNull();

    const search = screen.getByRole("search");
    expect(search.getAttribute("action")).toBe("/dashboard");
    expect(
      screen.getByRole("searchbox", { name: "Search policies" }).getAttribute("name"),
    ).toBe("query");

    const logoutForms = document.querySelectorAll('form[action="/auth/logout"]');
    expect(logoutForms).toHaveLength(2);
    expect(
      (document.querySelector('input[name="_csrf"]') as HTMLInputElement | null)?.value,
    ).toBe("csrf-token");
  });

  it("opens and closes the keyboard-addressable mobile navigation", () => {
    mockMedia(false);
    render(
      <MemoryRouter>
        <AppShell session={session} shell={shell}>
          <h1>Application shell is ready.</h1>
        </AppShell>
      </MemoryRouter>,
    );

    const navigation = document.getElementById("app-navigation");
    expect(navigation).not.toBeNull();
    if (!navigation) {
      throw new Error("Application navigation was not rendered.");
    }
    expect(navigation.getAttribute("aria-hidden")).toBe("true");

    fireEvent.click(screen.getByRole("button", { name: "Open navigation" }));
    expect(navigation.getAttribute("aria-hidden")).toBe("false");
    expect(document.body.classList.contains("nav-is-open")).toBe(true);

    fireEvent.keyDown(navigation, { key: "Escape" });
    expect(navigation.getAttribute("aria-hidden")).toBe("true");
  });

  it("uses React dashboard navigation and search only when the workflow is enabled", () => {
    const dashboardSession = { ...session, enabled_workflows: ["foundation", "dashboard"] };
    const dashboardShell = {
      ...shell,
      navigation: shell.navigation.map((item) =>
        item.key === "dashboard" ? { ...item, href: "/app/dashboard" } : item,
      ),
    };
    render(
      <MemoryRouter basename="/app" initialEntries={["/app/dashboard"]}>
        <AppShell session={dashboardSession} shell={dashboardShell}>
          <h1>Dashboard</h1>
        </AppShell>
      </MemoryRouter>,
    );

    const dashboardLink = screen.getByRole("link", { name: "Dashboard" });
    expect(dashboardLink.getAttribute("href")).toBe("/app/dashboard");
    expect(dashboardLink.getAttribute("aria-current")).toBe("page");
    expect(screen.getByRole("search").getAttribute("action")).toBe("/app/dashboard");
  });

  it("prefers the React Database for global policy search when enabled", () => {
    const databaseSession = { ...session, enabled_workflows: ["foundation", "dashboard", "database"] };
    const databaseShell = {
      ...shell,
      navigation: shell.navigation.map((item) =>
        item.key === "database" ? { ...item, href: "/app/database/policies" } : item,
      ),
    };
    render(
      <MemoryRouter basename="/app" initialEntries={["/app/database/policies"]}>
        <AppShell session={databaseSession} shell={databaseShell}><h1>Database</h1></AppShell>
      </MemoryRouter>,
    );
    expect(screen.getByRole("link", { name: "Database" }).getAttribute("aria-current")).toBe("page");
    expect(screen.getByRole("search").getAttribute("action")).toBe("/app/database/policies");
  });
});
