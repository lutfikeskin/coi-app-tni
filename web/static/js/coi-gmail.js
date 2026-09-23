(() => {
  // htmx:after:swap reassigns ctx.sourceElement to the swap target when the
  // source element was inside it (job page Gmail forms live in the results
  // panel), so requests are marked at before:request instead.
  const isGmailRequest = (ctx) =>
    ctx.isCoiGmailRequest === true ||
    ctx.sourceElement?.hasAttribute('data-coi-gmail-request');
  const closeWaitingTab = (ctx) => {
    if (ctx.gmailWindow && !ctx.gmailWindow.closed) ctx.gmailWindow.close();
    ctx.gmailWindow = null;
  };

  document.addEventListener('htmx:before:request', (event) => {
    const ctx = event.detail.ctx;
    if (!isGmailRequest(ctx)) return;
    ctx.isCoiGmailRequest = true;
    ctx.gmailWorkspace = document.getElementById('create-coi-workspace');
    if (ctx.sourceElement.hasAttribute('data-coi-gmail-open')) {
      // Open during the click/submit gesture so slower API responses do not
      // trigger popup blocking. The source page keeps its form and results.
      ctx.gmailWindow = window.open('about:blank', '_blank');
      if (ctx.gmailWindow) {
        ctx.gmailWindow.opener = null;
        ctx.gmailWindow.document.title = 'Preparing Gmail draft';
        ctx.gmailWindow.document.body.textContent = 'Preparing your Gmail draft…';
      }
    }
  });

  document.addEventListener('htmx:before:swap', (event) => {
    const ctx = event.detail.ctx;
    if (!isGmailRequest(ctx)) return;
    if (ctx.gmailWorkspace !== document.getElementById('create-coi-workspace')) {
      event.preventDefault();
      closeWaitingTab(ctx);
    }
  });

  document.addEventListener('htmx:after:swap', (event) => {
    const ctx = event.detail.ctx;
    if (!isGmailRequest(ctx)) return;
    const results = document.getElementById('create-coi-gmail-results');
    const href = results?.dataset.gmailDraftUrl;
    if (href && ctx.gmailWindow && !ctx.gmailWindow.closed) {
      const url = new URL(href);
      if (url.origin === 'https://mail.google.com' && url.pathname === '/mail/') {
        ctx.gmailWindow.location.replace(url.href);
        ctx.gmailWindow = null;
      }
    }
    closeWaitingTab(ctx);
    results?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  });

  document.addEventListener('htmx:finally:request', (event) => {
    const ctx = event.detail.ctx;
    if (!isGmailRequest(ctx)) return;
    closeWaitingTab(ctx);
  });
})();
