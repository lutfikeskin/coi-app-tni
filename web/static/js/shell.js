(() => {
  const toggle = document.querySelector('.nav-toggle');
  const collapseToggle = document.querySelector('.rail-collapse-toggle');
  const brandToggle = document.querySelector('.rail-brand-toggle');
  const closeButton = document.querySelector('.nav-close');
  const rail = document.querySelector('.rail');
  const scrim = document.querySelector('.nav-scrim');
  const collapseStorageKey = 'tni.nav.collapsed';
  const desktopQuery = window.matchMedia('(min-width: 821px)');

  const setCollapsed = (collapsed, persist = true) => {
    document.documentElement.classList.toggle('nav-collapsed', collapsed);
    document.body.classList.toggle('nav-collapsed', collapsed);
    if (collapseToggle) {
      collapseToggle.setAttribute('aria-expanded', String(!collapsed));
      const label = collapsed ? 'Expand navigation' : 'Collapse navigation';
      collapseToggle.setAttribute('aria-label', label);
      collapseToggle.setAttribute('title', label);
      collapseToggle.hidden = collapsed;
    }
    if (brandToggle) {
      brandToggle.hidden = !collapsed;
      brandToggle.tabIndex = collapsed ? 0 : -1;
      brandToggle.setAttribute('aria-expanded', String(!collapsed));
      brandToggle.setAttribute('aria-hidden', String(!collapsed));
    }
    if (persist) {
      try { window.localStorage.setItem(collapseStorageKey, String(collapsed)); } catch (_) { /* Storage may be unavailable. */ }
    }
  };

  if (collapseToggle) {
    let savedCollapsed = false;
    try { savedCollapsed = window.localStorage.getItem(collapseStorageKey) === 'true'; } catch (_) { /* Storage may be unavailable. */ }
    setCollapsed(savedCollapsed, false);
    document.documentElement.classList.add('nav-ready');
    collapseToggle.addEventListener('click', () => {
      if (!desktopQuery.matches) return;
      const nextCollapsed = !document.body.classList.contains('nav-collapsed');
      setCollapsed(nextCollapsed);
      (nextCollapsed ? brandToggle : collapseToggle)?.focus();
    });
  }

  if (brandToggle) {
    brandToggle.addEventListener('click', () => {
      if (!desktopQuery.matches) return;
      setCollapsed(false);
      collapseToggle?.focus();
    });
  }

  if (!toggle || !closeButton || !rail || !scrim) return;

  let previousFocus = null;
  const focusableSelector = 'a[href], button:not([disabled]), summary, input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

  const setDrawerInert = (active) => {
    if (active) {
      ['.workspace', '.mobile-bar', '#agent-launcher', '#agent-panel'].forEach((sel) => {
        const el = document.querySelector(sel);
        if (el instanceof HTMLElement && !el.inert) {
          el.inert = true;
          el.dataset.drawerInert = '1';
        }
      });
    } else {
      document.querySelectorAll('[data-drawer-inert]').forEach((el) => {
        if (el instanceof HTMLElement) {
          el.inert = false;
          delete el.dataset.drawerInert;
        }
      });
    }
  };

  const close = ({ restoreFocus = true } = {}) => {
    document.body.classList.remove('nav-open');
    toggle.setAttribute('aria-expanded', 'false');
    rail.removeAttribute('role');
    rail.removeAttribute('aria-modal');
    setDrawerInert(false);
    if (restoreFocus && previousFocus instanceof HTMLElement && previousFocus.isConnected) {
      previousFocus.focus();
    }
    previousFocus = null;
  };

  const open = () => {
    previousFocus = document.activeElement;
    document.body.classList.add('nav-open');
    toggle.setAttribute('aria-expanded', 'true');
    rail.setAttribute('role', 'dialog');
    rail.setAttribute('aria-modal', 'true');
    setDrawerInert(true);
    closeButton.focus();
  };

  toggle.addEventListener('click', open);
  closeButton.addEventListener('click', () => close({ restoreFocus: true }));
  scrim.addEventListener('click', () => close({ restoreFocus: true }));
  rail.querySelectorAll('a').forEach((link) => {
    link.addEventListener('click', () => close({ restoreFocus: false }));
  });
  document.addEventListener('keydown', (event) => {
    if (!document.body.classList.contains('nav-open')) return;
    if (event.key === 'Escape') { event.preventDefault(); close({ restoreFocus: true }); return; }
    if (event.key !== 'Tab') return;
    const focusable = [...rail.querySelectorAll(focusableSelector)].filter(
      (element) => !element.hidden && element.offsetParent !== null
    );
    if (!focusable.length) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  });
})();
