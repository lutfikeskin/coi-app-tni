import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from "react";
import { Link, useLocation } from "react-router";

import type { SessionData, ShellData } from "../api/schema.generated";
import { Icon, type IconName } from "./icons";
import { ServiceStatus } from "./ServiceStatus";
import { RailUserMenu, TopUserMenu } from "./UserMenu";

type AppShellProps = {
  children: ReactNode;
  session: SessionData;
  shell: ShellData;
};

const NAV_ICONS: Record<string, IconName> = {
  "audit-log": "audit-log",
  "bitrix-premiums": "bitrix-premiums",
  "create-coi": "create-coi",
  dashboard: "dashboard",
  database: "database",
  "process-policies": "process-policies",
  telemetry: "telemetry",
};

const GMAIL_NOTICES: Record<string, string> = {
  cancelled: "Gmail connection was cancelled. Your existing status is unchanged.",
  connected: "Gmail is connected and ready for authorized delivery workflows.",
  confirmation_required: "Confirm disconnect before removing Gmail authorization.",
  disconnect_error: "Gmail could not be disconnected. Try again.",
  disconnected: "Gmail authorization was disconnected.",
  error: "Gmail connection could not be completed. Try again.",
  identity_unavailable: "Gmail requires Google application sign-in.",
  unconfigured: "Gmail is not configured for this environment.",
};

function useDesktopNavigation(): boolean {
  const query = "(min-width: 961px)";
  const [matches, setMatches] = useState(() => window.matchMedia(query).matches);

  useEffect(() => {
    const media = window.matchMedia(query);
    const update = () => setMatches(media.matches);
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);

  return matches;
}

function NavigationGroup({
  activePath,
  label,
  items,
}: {
  activePath: string;
  label: string;
  items: ShellData["navigation"];
}) {
  if (items.length === 0) {
    return null;
  }

  return (
    <section className="nav-group" aria-labelledby={`nav-${label.toLowerCase()}`}>
      <h2 id={`nav-${label.toLowerCase()}`}>{label}</h2>
      <ul>
        {items.map((item) => (
          <li key={item.key}>
            {item.href.startsWith("/app/") ? <Link
              to={item.href.slice(4)}
              aria-current={item.href === activePath ? "page" : undefined}
            >
              <Icon name={NAV_ICONS[item.key] ?? "dashboard"} />
              <span>{item.label}</span>
            </Link> : <a href={item.href} aria-current={item.href === activePath ? "page" : undefined}>
              <Icon name={NAV_ICONS[item.key] ?? "dashboard"} />
              <span>{item.label}</span>
            </a>}
          </li>
        ))}
      </ul>
    </section>
  );
}

export function AppShell({ children, session, shell }: AppShellProps) {
  const location = useLocation();
  const isDesktop = useDesktopNavigation();
  const [navigationOpen, setNavigationOpen] = useState(false);
  const [online, setOnline] = useState(() => navigator.onLine);
  const navigationRef = useRef<HTMLElement>(null);
  const navigationTriggerRef = useRef<HTMLButtonElement>(null);
  const navigationCloseRef = useRef<HTMLButtonElement>(null);
  const mainRef = useRef<HTMLElement>(null);
  const previousPathRef = useRef(location.pathname);

  const primaryNavigation = useMemo(
    () => shell.navigation.filter((item) => item.group === "primary"),
    [shell.navigation],
  );
  const adminNavigation = useMemo(
    () => shell.navigation.filter((item) => item.group === "admin"),
    [shell.navigation],
  );
  const gmailNotice = GMAIL_NOTICES[new URLSearchParams(location.search).get("gmail") ?? ""];
  const activePath = `/app${location.pathname === "/" ? "" : location.pathname}`;
  const dashboardEnabled = session.enabled_workflows.includes("dashboard");
  const databaseEnabled = session.enabled_workflows.includes("database");

  useEffect(() => {
    if (previousPathRef.current !== location.pathname) {
      mainRef.current?.focus();
      previousPathRef.current = location.pathname;
    }
  }, [location.pathname]);

  useEffect(() => {
    const markOnline = () => setOnline(true);
    const markOffline = () => setOnline(false);
    window.addEventListener("online", markOnline);
    window.addEventListener("offline", markOffline);
    return () => {
      window.removeEventListener("online", markOnline);
      window.removeEventListener("offline", markOffline);
    };
  }, []);

  useEffect(() => {
    if (!navigationOpen || isDesktop) {
      return;
    }
    navigationCloseRef.current?.focus();
    document.body.classList.add("nav-is-open");
    return () => document.body.classList.remove("nav-is-open");
  }, [isDesktop, navigationOpen]);

  useEffect(() => {
    if (!navigationOpen || isDesktop) {
      return;
    }
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        setNavigationOpen(false);
        navigationTriggerRef.current?.focus();
      }
    };
    document.addEventListener("keydown", closeOnEscape);
    return () => document.removeEventListener("keydown", closeOnEscape);
  }, [isDesktop, navigationOpen]);

  function closeNavigation({ restoreFocus = true } = {}) {
    setNavigationOpen(false);
    if (restoreFocus) {
      navigationTriggerRef.current?.focus();
    }
  }

  function handleNavigationKeyDown(event: ReactKeyboardEvent<HTMLElement>) {
    if (isDesktop || !navigationOpen) {
      return;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      closeNavigation();
      return;
    }
    if (event.key !== "Tab") {
      return;
    }
    const focusable = Array.from(
      navigationRef.current?.querySelectorAll<HTMLElement>(
        'a[href], button:not([disabled]), summary, input:not([disabled])',
      ) ?? [],
    );
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (!first || !last) {
      return;
    }
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  }

  return (
    <div className="app-shell">
      <header className="mobile-header">
        <a className="mobile-brand" href="/app" aria-label="PolicyParse React workspace">
          <span>P</span>
          <strong>PolicyParse</strong>
        </a>
        <button
          ref={navigationTriggerRef}
          className="icon-button"
          type="button"
          aria-controls="app-navigation"
          aria-expanded={navigationOpen}
          aria-label="Open navigation"
          onClick={() => setNavigationOpen(true)}
        >
          <Icon name="menu" />
        </button>
      </header>

      <aside
        ref={navigationRef}
        id="app-navigation"
        className={`app-rail${navigationOpen ? " is-open" : ""}`}
        aria-label="Application navigation"
        aria-hidden={!isDesktop && !navigationOpen}
        onKeyDown={handleNavigationKeyDown}
      >
        <div className="rail-brand">
          <a href="/app" aria-label="PolicyParse React workspace">
            <span className="brand-mark" aria-hidden="true">P</span>
            <span>
              <strong>PolicyParse</strong>
              <small>v2.4 · OPS</small>
            </span>
          </a>
          <button
            ref={navigationCloseRef}
            className="icon-button rail-close"
            type="button"
            aria-label="Close navigation"
            onClick={() => closeNavigation()}
          >
            <Icon name="x" />
          </button>
        </div>

        <nav className="rail-navigation">
          <NavigationGroup activePath={activePath} label="Workspace" items={primaryNavigation} />
          <NavigationGroup activePath={activePath} label="Insights" items={adminNavigation} />
        </nav>

        <div className="rail-utility">
          <ServiceStatus csrfToken={session.csrf_token} shell={shell} />
          <RailUserMenu session={session} settingsHref={shell.settings_href} />
        </div>
      </aside>

      <button
        className={`navigation-scrim${navigationOpen ? " is-open" : ""}`}
        type="button"
        aria-label="Close navigation"
        tabIndex={navigationOpen ? 0 : -1}
        onClick={() => closeNavigation()}
      />

      <div className="app-workspace">
        <header className="workspace-header">
          <form className="policy-search" action={databaseEnabled ? "/app/database/policies" : dashboardEnabled ? "/app/dashboard" : "/dashboard"} method="get" role="search">
            <Icon name="search" />
            <label className="sr-only" htmlFor="global-policy-search">Search policies</label>
            <input
              id="global-policy-search"
              name="query"
              type="search"
              placeholder="Search policies, insureds, VINs…"
              autoComplete="off"
            />
          </form>
          <TopUserMenu session={session} settingsHref={shell.settings_href} />
        </header>

        <div className="global-notices" aria-live="polite">
          {!online ? (
            <p className="global-notice warning" role="status">
              You are offline. Server actions are unavailable until the connection returns.
            </p>
          ) : null}
          {gmailNotice ? <p className="global-notice">{gmailNotice}</p> : null}
        </div>

        <main ref={mainRef} id="main-content" className="workspace-content" tabIndex={-1}>
          {children}
        </main>
      </div>

    </div>
  );
}
