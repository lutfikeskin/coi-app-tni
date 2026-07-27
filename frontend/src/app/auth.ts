export function redirectToSignIn(): void {
  const current = `${window.location.pathname}${window.location.search}`;
  const returnTarget = current.startsWith("/app") ? current : "/app";
  window.location.assign(`/?next=${encodeURIComponent(returnTarget)}`);
}
