import { useEffect, useRef } from "react";
import { useQueries } from "@tanstack/react-query";
import { Route, Routes } from "react-router";

import { ApiError, getSession, getShell } from "./api/client";
import { AppShell } from "./app/AppShell";
import { RouteState } from "./app/RouteState";
import { FoundationPage } from "./pages/FoundationPage";
import { NotFoundPage } from "./pages/NotFoundPage";

function redirectToSignIn(): void {
  const current = `${window.location.pathname}${window.location.search}`;
  const returnTarget = current.startsWith("/app") ? current : "/app";
  window.location.assign(`/?next=${encodeURIComponent(returnTarget)}`);
}

function LoadingState() {
  return (
    <main id="main-content" className="shell-loading" tabIndex={-1} aria-live="polite">
      <div className="loading-brand" aria-hidden="true">P</div>
      <div className="loading-copy">
        <span />
        <span />
      </div>
      <p>Opening your secure workspace…</p>
    </main>
  );
}

export function App() {
  const redirected = useRef(false);
  const [session, shell] = useQueries({
    queries: [
      {
        queryKey: ["session"],
        queryFn: ({ signal }) => getSession(signal),
      },
      {
        queryKey: ["shell"],
        queryFn: ({ signal }) => getShell(signal),
      },
    ],
  });

  const authenticationError = [session.error, shell.error].find(
    (candidate) => candidate instanceof ApiError && candidate.status === 401,
  );
  const error = authenticationError ?? session.error ?? shell.error;

  useEffect(() => {
    if (
      !redirected.current &&
      error instanceof ApiError &&
      error.status === 401
    ) {
      redirected.current = true;
      redirectToSignIn();
    }
  }, [error]);

  if (session.isPending || shell.isPending) {
    return <LoadingState />;
  }

  if (error) {
    if (error instanceof ApiError && error.status === 401) {
      return (
        <RouteState
          title="Your session has ended."
          message="Sign in again to reopen the React workspace."
          reference={error.correlationId}
        />
      );
    }
    if (error instanceof ApiError && error.status === 403) {
      return (
        <RouteState
          title="You do not have access to this workspace."
          message="Your account is signed in, but the requested shell state is not permitted."
          reference={error.correlationId}
        />
      );
    }
    return (
      <RouteState
        title="The workspace could not be opened."
        message="The server did not return the application shell. Try the request again."
        reference={error instanceof ApiError ? error.correlationId : undefined}
        action={{
          label: "Try again",
          onClick: () => {
            void Promise.all([session.refetch(), shell.refetch()]);
          },
        }}
      />
    );
  }

  if (!session.data || !shell.data) {
    return (
      <RouteState
        title="The workspace response was incomplete."
        message="Try again. If the problem continues, contact an administrator."
        action={{
          label: "Try again",
          onClick: () => {
            void Promise.all([session.refetch(), shell.refetch()]);
          },
        }}
      />
    );
  }

  const sessionData = session.data.data;
  const shellData = shell.data.data;

  return (
    <AppShell session={sessionData} shell={shellData}>
      <Routes>
        <Route index element={<FoundationPage session={sessionData} />} />
        <Route path="*" element={<NotFoundPage />} />
      </Routes>
    </AppShell>
  );
}
