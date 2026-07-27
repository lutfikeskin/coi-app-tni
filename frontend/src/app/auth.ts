const MAX_RETURN_TARGET_LENGTH = 512;

/** Build a post-login return path without nested `next` query params. */
export function returnTargetFromLocation(
  pathname: string,
  search: string,
  hash = "",
): string {
  const params = new URLSearchParams(search);
  params.delete("next");
  const query = params.toString();
  const path = pathname.startsWith("/app") ? pathname : "/app/";
  const target = `${path}${query ? `?${query}` : ""}${hash}`;
  if (target.length > MAX_RETURN_TARGET_LENGTH) {
    return "/app/";
  }
  return target;
}

/**
 * Send an unauthenticated React session to the FastAPI sign-in gate.
 *
 * Uses `/auth/sign-in` (proxied by Vite) instead of `/`, because Vite's
 * `base: "/app/"` rewrites bare `/` back into `/app/?next=...` and nests forever.
 */
export function redirectToSignIn(): void {
  const returnTarget = returnTargetFromLocation(
    window.location.pathname,
    window.location.search,
    window.location.hash,
  );
  window.location.assign(`/auth/sign-in?next=${encodeURIComponent(returnTarget)}`);
}
