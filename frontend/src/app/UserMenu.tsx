import type { SessionData } from "../api/schema.generated";
import { Icon } from "./icons";

function displayName(session: SessionData): string {
  if (session.display_name?.trim()) {
    return session.display_name.trim();
  }
  return session.email.split("@", 1)[0] || session.email;
}

function initials(session: SessionData): string {
  return displayName(session)
    .split(/[\s._-]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase())
    .join("") || "U";
}

function LogoutForm({ csrfToken }: { csrfToken: string }) {
  return (
    <form method="post" action="/auth/logout">
      <input type="hidden" name="_csrf" value={csrfToken} />
      <button type="submit">Log out</button>
    </form>
  );
}

type UserMenuProps = {
  session: SessionData;
  settingsHref: string | null;
};

export function RailUserMenu({ session, settingsHref }: UserMenuProps) {
  return (
    <details className="identity-menu">
      <summary>
        <span className="identity-avatar" aria-hidden="true">{initials(session)}</span>
        <span className="identity-copy">
          <strong>{displayName(session)}</strong>
          <small>{session.role === "admin" ? "Admin" : "Operator"}</small>
        </span>
        <span className="menu-chevron" aria-hidden="true">⌄</span>
      </summary>
      <div className="identity-actions">
        <p>{session.email}</p>
        {settingsHref ? (
          <a href={settingsHref}>
            <Icon name="settings" />Settings
          </a>
        ) : null}
        <LogoutForm csrfToken={session.csrf_token} />
      </div>
    </details>
  );
}

export function TopUserMenu({ session, settingsHref }: UserMenuProps) {
  return (
    <details className="top-identity-menu">
      <summary aria-label="Open user menu">
        <span className="identity-avatar" aria-hidden="true">{initials(session)}</span>
        <span className="top-identity-name">{displayName(session)}</span>
        <span aria-hidden="true">⌄</span>
      </summary>
      <div>
        <strong>{session.email}</strong>
        {settingsHref ? <a href={settingsHref}>Settings</a> : null}
        <LogoutForm csrfToken={session.csrf_token} />
      </div>
    </details>
  );
}
