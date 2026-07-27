import { useRef } from "react";

import type { ShellData } from "../api/schema.generated";
import { Icon } from "./icons";

function StatusDot({ state }: { state: string }) {
  const healthy = ["available", "configured", "connected"].includes(state);
  const attention = ["invalid", "identity_unavailable"].includes(state);
  const className = healthy ? "healthy" : attention ? "attention" : "neutral";
  return <span className={`status-dot ${className}`} aria-hidden="true" />;
}

export function ServiceStatus({
  csrfToken,
  shell,
}: {
  csrfToken: string;
  shell: ShellData;
}) {
  const disconnectDialogRef = useRef<HTMLDialogElement>(null);

  return (
    <>
      <details className="service-status">
        <summary>Service status</summary>
        <dl>
          <div>
            <dt><StatusDot state={shell.gemini.state} />Gemini</dt>
            <dd>{shell.gemini.label}</dd>
          </div>
          <div>
            <dt><StatusDot state={shell.gmail.state} />Gmail</dt>
            <dd>{shell.gmail.label}</dd>
          </div>
          <div>
            <dt><StatusDot state={shell.usage.state} />Usage</dt>
            <dd>
              {shell.usage.daily_cost === null
                ? shell.usage.label
                : `$${shell.usage.daily_cost.toFixed(4)} · ${shell.usage.daily_calls ?? 0} calls`}
            </dd>
          </div>
        </dl>
        {shell.gmail.connect_allowed ? (
          <form method="post" action="/gmail/connect?return_to=%2Fapp">
            <input type="hidden" name="_csrf" value={csrfToken} />
            <button className="text-button" type="submit">
              {shell.gmail.state === "connected" ? "Reconnect Gmail" : "Connect Gmail"}
            </button>
          </form>
        ) : null}
        {shell.gmail.disconnect_allowed ? (
          <button
            className="text-button danger-text"
            type="button"
            onClick={() => disconnectDialogRef.current?.showModal()}
          >
            Disconnect Gmail
          </button>
        ) : null}
      </details>

      <dialog
        ref={disconnectDialogRef}
        className="confirmation-dialog"
        aria-labelledby="gmail-disconnect-title"
      >
        <form method="dialog" className="dialog-close-row">
          <button className="icon-button" type="submit" aria-label="Close confirmation">
            <Icon name="x" />
          </button>
        </form>
        <h2 id="gmail-disconnect-title">Disconnect Gmail?</h2>
        <p>
          Gmail delivery will remain unavailable until this account is connected again.
        </p>
        <div className="dialog-actions">
          <button type="button" onClick={() => disconnectDialogRef.current?.close()}>
            Keep connected
          </button>
          <form method="post" action="/gmail/disconnect">
            <input type="hidden" name="_csrf" value={csrfToken} />
            <input type="hidden" name="return_to" value="/app" />
            <input type="hidden" name="confirm" value="disconnect" />
            <button className="danger-button" type="submit">Disconnect Gmail</button>
          </form>
        </div>
      </dialog>
    </>
  );
}
