(() => {
  const toggle = document.querySelector('.nav-toggle');
  const collapseToggle = document.querySelector('.rail-collapse-toggle');
  const brandToggle = document.querySelector('.rail-brand-toggle');
  const closeButton = document.querySelector('.nav-close');
  const rail = document.querySelector('.rail');
  const scrim = document.querySelector('.nav-scrim');
  const collapseStorageKey = 'tni.nav.collapsed';
  const desktopQuery = window.matchMedia('(min-width: 821px)');

  const isDesktopCollapsed = () =>
    desktopQuery.matches && document.body.classList.contains('nav-collapsed');

  const railDetails = () => (rail ? [...rail.querySelectorAll('details.nav-group, details.service-status')] : []);

  const closeCollapsedFlyouts = (except = null) => {
    railDetails().forEach((details) => {
      if (details !== except) {
        details.open = false;
        details.style.removeProperty('--flyout-top');
        details.style.removeProperty('--flyout-bottom');
      }
    });
  };

  const positionCollapsedFlyout = (details) => {
    if (!isDesktopCollapsed() || !details.open) return;
    const summary = details.querySelector(':scope > summary');
    if (!(summary instanceof HTMLElement)) return;
    const rect = summary.getBoundingClientRect();
    if (details.classList.contains('service-status')) {
      const bottom = Math.max(8, window.innerHeight - rect.bottom);
      details.style.setProperty('--flyout-bottom', `${Math.round(bottom)}px`);
      return;
    }
    const panel = details.querySelector(':scope > .nav-group-children');
    const panelHeight = panel ? panel.getBoundingClientRect().height : 160;
    const top = Math.max(8, Math.min(rect.top, window.innerHeight - panelHeight - 12));
    details.style.setProperty('--flyout-top', `${Math.round(top)}px`);
  };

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
    if (collapsed) {
      closeCollapsedFlyouts();
    } else if (rail) {
      closeCollapsedFlyouts();
      rail.querySelectorAll('details.nav-group.is-active').forEach((group) => {
        group.open = true;
      });
    }
    if (persist) {
      try { window.localStorage.setItem(collapseStorageKey, String(collapsed)); } catch (_) { /* Storage may be unavailable. */ }
    }
  };

  const toggleDesktopCollapse = () => {
    if (!desktopQuery.matches) return;
    const nextCollapsed = !document.body.classList.contains('nav-collapsed');
    setCollapsed(nextCollapsed);
    (nextCollapsed ? brandToggle : collapseToggle)?.focus();
  };

  if (collapseToggle) {
    let savedCollapsed = false;
    try { savedCollapsed = window.localStorage.getItem(collapseStorageKey) === 'true'; } catch (_) { /* Storage may be unavailable. */ }
    setCollapsed(savedCollapsed, false);
    document.documentElement.classList.add('nav-ready');
    collapseToggle.addEventListener('click', toggleDesktopCollapse);
  }

  if (brandToggle) {
    brandToggle.addEventListener('click', () => {
      if (!desktopQuery.matches) return;
      setCollapsed(false);
      collapseToggle?.focus();
    });
  }

  // Collapsed icon-rail flyouts (Create Documents, Service status): position
  // beside the rail when opened, keep one open at a time, and close on Escape,
  // outside click, or navigating via a child link.
  railDetails().forEach((details) => {
    details.addEventListener('toggle', () => {
      if (!isDesktopCollapsed()) return;
      if (details.open) {
        closeCollapsedFlyouts(details);
        positionCollapsedFlyout(details);
      } else {
        details.style.removeProperty('--flyout-top');
        details.style.removeProperty('--flyout-bottom');
      }
    });
  });

  document.addEventListener('click', (event) => {
    if (!isDesktopCollapsed()) return;
    const target = event.target;
    if (!(target instanceof Element)) return;
    const flyoutLink = target.closest('#shell-nav details[open] a[href]');
    if (flyoutLink) {
      closeCollapsedFlyouts();
      return;
    }
    const insideDetails = target.closest('#shell-nav details.nav-group, #shell-nav details.service-status');
    if (!insideDetails) closeCollapsedFlyouts();
  });

  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && isDesktopCollapsed()) {
      const openFlyout = rail?.querySelector('details.nav-group[open], details.service-status[open]');
      if (openFlyout instanceof HTMLDetailsElement) {
        event.preventDefault();
        openFlyout.open = false;
        const summary = openFlyout.querySelector(':scope > summary');
        if (summary instanceof HTMLElement) summary.focus();
        return;
      }
    }
    if ((event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey
        && event.key.toLowerCase() === 'b' && desktopQuery.matches) {
      const target = event.target;
      if (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement
          || target instanceof HTMLSelectElement || target?.isContentEditable) return;
      event.preventDefault();
      toggleDesktopCollapse();
    }
  });

  window.addEventListener('resize', () => {
    if (!isDesktopCollapsed()) return;
    railDetails().forEach((details) => {
      if (details.open) positionCollapsedFlyout(details);
    });
  });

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
    closeCollapsedFlyouts();
    rail.querySelectorAll('details.nav-group.is-active').forEach((group) => {
      group.open = true;
    });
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
