/* Pre-paint navigation state (Wave 2). Synchronous, no dependencies: applies the
   persisted collapsed-rail class before first paint to avoid a rail-width
   flash. Replaces the former inline <script> so CSP needs no sha256 hash. */
try {
  if (window.localStorage.getItem('tni.nav.collapsed') === 'true') {
    document.documentElement.classList.add('nav-collapsed');
  }
} catch (_) {
  /* Storage may be unavailable. */
}
