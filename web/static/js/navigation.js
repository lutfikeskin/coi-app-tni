(() => {
  const main = () => document.getElementById('main-content');
  let displayedURL = location.href;
  let restoringCancelledHistory = false;
  let displayedIndex = 0;
  let historyLeaveApproved = false;
  const rememberHistory = () => {
    const index = history.state?.tniIndex ?? displayedIndex;
    history.replaceState({...history.state, htmx: true, tniIndex: index}, '', location.href);
    displayedIndex = index;
    displayedURL = location.href;
  };
  rememberHistory();

  const restoreDisplayedHistory = () => {
    const targetIndex = history.state?.tniIndex;
    if (Number.isInteger(targetIndex) && targetIndex !== displayedIndex) {
      restoringCancelledHistory = true;
      history.go(displayedIndex - targetIndex);
    } else {
      history.replaceState({...history.state, tniIndex: displayedIndex}, '', displayedURL);
    }
  };

  // Cancel traversals before the browser changes the URL where supported.
  // The HTMX restore hook below also covers browsers using popstate.
  window.navigation?.addEventListener('navigate', (event) => {
    if (event.navigationType !== 'traverse' || !event.cancelable || restoringCancelledHistory) return;
    if (!window.TNIDirtyLeave.confirmLeave()) event.preventDefault();
    else historyLeaveApproved = true;
  });

  const updateNavigation = () => {
    const path = location.pathname;
    document.querySelectorAll('#shell-nav a[href]').forEach((link) => {
      const href = new URL(link.href).pathname;
      const prefix = link.dataset.activePrefix;
      const active = href === path
        || (href === '/database' && path.startsWith('/database'))
        || (!!prefix && path.startsWith(prefix));
      if (active) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    });
    const collapsedDesktop = document.body.classList.contains('nav-collapsed')
      && window.matchMedia('(min-width: 821px)').matches;
    document.querySelectorAll('.nav-group').forEach((group) => {
      const active = !!group.querySelector('[aria-current="page"]');
      group.classList.toggle('is-active', active);
      if (active && !collapsedDesktop) group.open = true;
      else if (collapsedDesktop) group.open = false;
    });
  };

  document.addEventListener('htmx:before:request', (event) => {
    const ctx = event.detail.ctx;
    if (ctx.target !== main()) return;
    const historyRestore = ctx.request.headers['HX-History-Restore-Request'] === 'true';
    if (!historyRestore && !window.TNIDirtyLeave.confirmLeave()) {
      event.preventDefault();
      return;
    }
  });

  document.addEventListener('htmx:after:history:push', () => {
    displayedIndex += 1;
    history.replaceState({...history.state, tniIndex: displayedIndex}, '', location.href);
  });
  document.addEventListener('htmx:before:history:restore', (event) => {
    if (restoringCancelledHistory) {
      restoringCancelledHistory = false;
      event.preventDefault();
      return;
    }
    if (historyLeaveApproved) { historyLeaveApproved = false; return; }
    if (window.TNIDirtyLeave.confirmLeave()) return;
    event.preventDefault();
    restoreDisplayedHistory();
  });

  document.addEventListener('htmx:after:swap', (event) => {
    const ctx = event.detail.ctx;
    if (ctx.response?.status >= 400 || ctx.swap === 'none') return;
    rememberHistory();
    updateNavigation();
    if (ctx.target !== main()) return;
    ctx.navigationSwapped = true;
    main()?.focus({preventScroll: true});
    if (!ctx.request.headers['HX-History-Restore-Request']) window.scrollTo(0, 0);
  });

  document.addEventListener('htmx:finally:request', (event) => {
    const ctx = event.detail.ctx;
    if (ctx.target === main() && ctx.request.headers['HX-History-Restore-Request']
        && !ctx.navigationSwapped && !ctx.response?.headers.get('HX-Redirect')) {
      restoreDisplayedHistory();
    }
  });
})();
