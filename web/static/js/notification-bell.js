// Refreshes the notification bell every data-poll-seconds, only while the tab
// is visible. A hidden tab makes no requests; on becoming visible again it
// refreshes at once if a refresh came due while it was hidden. The count is
// also rendered with every page, so navigation keeps it current.
(() => {
  const TICK_MS = 5000;
  let lastRefresh = Date.now();

  const bell = () => document.getElementById('notification-bell');
  const intervalMs = (el) => Math.max(30, Number(el.dataset.pollSeconds) || 120) * 1000;

  const refresh = () => {
    const el = bell();
    if (!el || document.hidden || !window.htmx) return false;
    lastRefresh = Date.now();
    htmx.trigger(el, 'notifications:refresh');
    return true;
  };

  const refreshIfDue = () => {
    const el = bell();
    if (!el || document.hidden) return false;
    if (Date.now() - lastRefresh < intervalMs(el)) return false;
    return refresh();
  };

  setInterval(refreshIfDue, TICK_MS);
  document.addEventListener('visibilitychange', refreshIfDue);
  // Exposed for browser tests.
  window.TNINotificationBell = {
    refreshIfDue,
    markStale: () => {
      lastRefresh = 0;
    },
  };
})();
