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

  // The bell opens #notification-panel (a native popover: Esc and a click
  // outside close it). Each opening places it under the bell and loads the
  // newest notifications into it. Phones get it full screen from the CSS.
  const PANEL_GAP = 6;
  const EDGE = 12;
  const fullScreen = () => window.matchMedia('(max-width: 719px)').matches;

  const place = (panel) => {
    const button = document.querySelector('#notification-bell .topbar-bell-link');
    if (!button || fullScreen()) {
      panel.style.removeProperty('top');
      panel.style.removeProperty('left');
      return;
    }
    const anchor = button.getBoundingClientRect();
    const width = panel.getBoundingClientRect().width;
    const left = Math.min(anchor.left, window.innerWidth - width - EDGE);
    panel.style.top = `${Math.round(anchor.bottom + PANEL_GAP)}px`;
    panel.style.left = `${Math.round(Math.max(EDGE, left))}px`;
  };

  // Browsers without the Popover API get app.js's fallback, which opens the
  // panel with a class and fires app:popover-open instead of toggle.
  const nativePopover = () => 'showPopover' in HTMLElement.prototype;
  const isOpen = (panel) =>
    panel.classList.contains('popover-fallback-open')
    || (nativePopover() && panel.matches(':popover-open'));
  let closingForNavigation = false;
  const hide = (panel) => {
    if (panel.classList.contains('popover-fallback-open')) {
      panel.classList.remove('popover-fallback-open');
      closed(panel, !closingForNavigation);
    } else if (nativePopover()) {
      panel.hidePopover();
    }
  };

  const syncTriggerExpanded = (open) => {
    const button = document.querySelector('#notification-bell .topbar-bell-link');
    if (button) button.setAttribute('aria-expanded', String(Boolean(open)));
  };

  const setMobileInert = (active) => {
    const shouldLock = Boolean(active && fullScreen());
    if (shouldLock) {
      ['#main-content', '.rail', '.mobile-bar', '#agent-launcher', '#agent-panel'].forEach((sel) => {
        const el = document.querySelector(sel);
        if (el instanceof HTMLElement && !el.inert) {
          el.inert = true;
          el.dataset.notifInert = '1';
        }
      });
    } else {
      document.querySelectorAll('[data-notif-inert]').forEach((el) => {
        if (el instanceof HTMLElement) {
          el.inert = false;
          delete el.dataset.notifInert;
        }
      });
    }
  };

  const opened = (panel) => {
    if (!(panel instanceof HTMLElement) || panel.id !== 'notification-panel') return;
    closingForNavigation = false;
    place(panel);
    syncTriggerExpanded(true);
    setMobileInert(true);
    if (nativePopover()) panel.focus({ preventScroll: true });
    const body = document.getElementById('notification-panel-body');
    if (body && window.htmx) htmx.trigger(body, 'notifications:open');
  };

  const closed = (panel, restoreFocus) => {
    if (!(panel instanceof HTMLElement) || panel.id !== 'notification-panel') return;
    syncTriggerExpanded(false);
    setMobileInert(false);
    const shouldRestore = restoreFocus && !closingForNavigation;
    closingForNavigation = false;
    if (shouldRestore) {
      const active = document.activeElement;
      if (!active || active === document.body || panel.contains(active)) {
        const button = document.querySelector('#notification-bell .topbar-bell-link');
        if (button instanceof HTMLElement) button.focus({ preventScroll: true });
      }
    }
  };

  // Neither event bubbles, so listen in the capture phase.
  document.addEventListener(
    'toggle',
    (event) => {
      if (event.newState === 'open') opened(event.target);
      else if (event.newState === 'closed') closed(event.target, true);
    },
    true,
  );
  document.addEventListener('app:popover-open', (event) => opened(event.target), true);
  document.addEventListener('app:popover-close', (event) => closed(event.target, true), true);

  // Preserve aria-expanded across OOB bell swaps and recover focus if "Mark all
  // read" swaps #notification-panel-body while removing the focused button.
  document.addEventListener('htmx:after:swap', (event) => {
    const panel = document.getElementById('notification-panel');
    if (!panel || !isOpen(panel)) return;
    syncTriggerExpanded(true);
    const target = event.detail?.ctx?.target;
    if (target?.id === 'notification-panel-body') {
      const active = document.activeElement;
      if (!active || active === document.body) {
        const fallback = panel.querySelector('.notification-panel-close') || panel;
        if (fallback instanceof HTMLElement) fallback.focus({ preventScroll: true });
      }
    }
  });

  // A link out of the panel (View all, a filter-less link) navigates in place,
  // so close the panel first; the filters load inside it and keep it open.
  document.addEventListener('click', (event) => {
    const link = event.target instanceof Element ? event.target.closest('#notification-panel a[href]') : null;
    if (!link || link.hasAttribute('hx-get')) return;
    const panel = document.getElementById('notification-panel');
    if (panel && isOpen(panel)) {
      closingForNavigation = true;
      hide(panel);
    }
  });

  window.addEventListener('resize', () => {
    const panel = document.getElementById('notification-panel');
    if (panel && isOpen(panel)) {
      place(panel);
      setMobileInert(true);
    }
  });
  // Exposed for browser tests.
  window.TNINotificationBell = {
    refreshIfDue,
    markStale: () => {
      lastRefresh = 0;
    },
  };
})();
