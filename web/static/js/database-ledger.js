(() => {
  // Database ledgers (Policies, Customers, queues): row previews, row density, and export selection.
  // All handlers are delegated so they survive HTMX swaps of #policy-results.
  const densityStorageKey = 'tni.ledger.density';

  const readDensity = () => {
    try { return window.localStorage.getItem(densityStorageKey) === 'comfortable' ? 'comfortable' : 'compact'; } catch (_) { return 'compact'; }
  };

  const applyDensity = (density) => {
    document.querySelectorAll('[data-ledger]').forEach((ledger) => { ledger.dataset.density = density; });
    document.querySelectorAll('[data-ledger-density]').forEach((button) => {
      button.setAttribute('aria-pressed', String(button.dataset.ledgerDensity === density));
    });
  };

  const syncSelection = () => {
    const toolbar = document.querySelector('[data-ledger-toolbar]');
    if (!toolbar) return;
    const checks = Array.from(document.querySelectorAll('[data-ledger-check]'));
    const selected = checks.filter((check) => check.checked);
    const selection = toolbar.querySelector('[data-ledger-selection]');
    const controls = toolbar.querySelector('[data-ledger-controls]');
    const count = toolbar.querySelector('[data-ledger-selected-count]');
    if (count) count.textContent = String(selected.length);
    if (selection) selection.hidden = selected.length === 0;
    if (controls) controls.hidden = selected.length > 0;
    checks.forEach((check) => {
      check.closest('[data-ledger-row]')?.classList.toggle('is-checked', check.checked);
    });
    const all = document.querySelector('[data-ledger-check-all]');
    if (all) {
      all.checked = checks.length > 0 && selected.length === checks.length;
      all.indeterminate = selected.length > 0 && selected.length < checks.length;
    }
  };

  const setAll = (checks, checked) => {
    checks.forEach((check) => { check.checked = checked; });
    syncSelection();
  };

  const togglePreview = (button) => {
    const panel = document.getElementById(button.getAttribute('aria-controls'));
    if (!panel) return;
    const open = button.getAttribute('aria-expanded') !== 'true';
    button.setAttribute('aria-expanded', String(open));
    panel.hidden = !open;
    button.closest('[data-ledger-row]')?.classList.toggle('is-open', open);
  };

  document.addEventListener('click', (event) => {
    const target = event.target;
    if (!(target instanceof Element)) return;

    const density = target.closest('[data-ledger-density]');
    if (density) {
      const value = density.dataset.ledgerDensity;
      try { window.localStorage.setItem(densityStorageKey, value); } catch (_) { /* Storage may be unavailable. */ }
      applyDensity(value);
      return;
    }

    const toggle = target.closest('[data-ledger-toggle]');
    if (toggle) {
      togglePreview(toggle);
      return;
    }

    if (target.closest('[data-ledger-clear]')) {
      setAll(Array.from(document.querySelectorAll('[data-ledger-check]')), false);
      const fallback = document.querySelector('[data-ledger-check-all]')
        || document.querySelector('[data-ledger-controls] a, [data-ledger-controls] button, [data-ledger-controls] input');
      if (fallback instanceof HTMLElement) fallback.focus({ preventScroll: true });
      return;
    }

    const more = target.closest('[data-ledger-more]');
    if (more) {
      const list = document.getElementById(more.getAttribute('aria-controls'));
      if (!list) return;
      const expanded = more.getAttribute('aria-expanded') !== 'true';
      list.classList.toggle('is-expanded', expanded);
      more.setAttribute('aria-expanded', String(expanded));
      more.textContent = expanded ? more.dataset.lessLabel : more.dataset.moreLabel;
      return;
    }

    const groupButton = target.closest('[data-ledger-select-group]');
    if (groupButton) {
      const group = groupButton.closest('.ledger-group');
      if (group) setAll(Array.from(group.querySelectorAll('[data-ledger-check]')), true);
      return;
    }

    // A click anywhere else on a row line opens its preview, except on controls
    // or when the user finished dragging a text selection.
    const line = target.closest('[data-ledger-line]');
    if (line && !target.closest('a, button, input, label')) {
      if (window.getSelection()?.toString()) return;
      line.querySelector('[data-ledger-toggle]')?.click();
    }
  });

  // APG Switch pattern: links with role="switch" should also toggle on Space.
  document.addEventListener('keydown', (event) => {
    if (event.key !== ' ') return;
    const toggle = event.target instanceof Element ? event.target.closest('a.ledger-switch[role="switch"]') : null;
    if (!(toggle instanceof HTMLAnchorElement)) return;
    event.preventDefault();
    toggle.click();
  });

  document.addEventListener('change', (event) => {
    const target = event.target;
    if (!(target instanceof Element)) return;
    if (target.matches('[data-ledger-check-all]')) {
      setAll(Array.from(document.querySelectorAll('[data-ledger-check]')), target.checked);
    } else if (target.matches('[data-ledger-check]')) {
      syncSelection();
    }
  });

  const refresh = () => {
    applyDensity(readDensity());
    syncSelection();
  };

  document.addEventListener('htmx:after:swap', refresh);
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', refresh);
  } else {
    refresh();
  }
})();
