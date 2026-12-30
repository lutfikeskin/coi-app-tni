(() => {
  // Delivery records the holder and can advance the policy version. An
  // unchanged form reopens its completed draft without issuing another COI.
  const completedDrafts = new WeakMap();
  // htmx:after:swap reassigns ctx.sourceElement to the swap target when the
  // source element was inside it (job page Gmail forms live in the results
  // panel), so requests are marked at before:request instead.
  // After an outerHTML swap of its own container, sourceElement is no longer an
  // Element, so check the type before reading attributes.
  const isGmailRequest = (ctx) =>
    ctx.isCoiGmailRequest === true ||
    (ctx.sourceElement instanceof Element
      && ctx.sourceElement.hasAttribute('data-coi-gmail-request'));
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
      const completed = completedDrafts.get(ctx.sourceElement);
      const key = ctx.request.body?.get('idempotency_key');
      if (key && completed?.key === key) {
        event.preventDefault();
        window.open(completed.href, '_blank', 'noopener');
        return;
      }
      // Open during the click/submit gesture so slower API responses do not
      // trigger popup blocking. Start loading Gmail itself right away: the
      // draft URL differs from this base only by its hash, so once the draft
      // exists the compose window opens without a second page load.
      // The opener link is kept on purpose: nulling it turns the tab into a
      // plain top-level context, and COOP then severs our handle as soon as
      // Gmail (cross-origin) loads. Gmail only ever sees window.opener from
      // a page we navigated it to.
      const base = document.querySelector('meta[name="coi-gmail-base-url"]')?.content;
      ctx.gmailWindow = window.open(base || 'about:blank', '_blank');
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
    if (href) {
      const url = new URL(href);
      if (url.origin === 'https://mail.google.com' && url.pathname === '/mail/') {
        const key = ctx.request.body?.get('idempotency_key');
        if (key) completedDrafts.set(ctx.sourceElement, { key, href: url.href });
        if (ctx.gmailWindow && !ctx.gmailWindow.closed) {
          ctx.gmailWindow.location.replace(url.href);
          ctx.gmailWindow = null;
        }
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
