(() => {
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content;

  document.body.addEventListener('htmx:configRequest', (event) => {
    if (csrfToken) event.detail.headers['X-CSRF-Token'] = csrfToken;
  });

  document.body.addEventListener('htmx:beforeRequest', (event) => {
    const target = event.detail.target;
    if (target) target.setAttribute('aria-busy', 'true');
  });

  document.body.addEventListener('htmx:afterRequest', (event) => {
    const target = event.detail.target;
    if (target) target.setAttribute('aria-busy', 'false');
  });

  document.body.addEventListener('htmx:beforeSwap', (event) => {
    const status = event.detail.xhr?.status;
    const contentType = event.detail.xhr?.getResponseHeader('content-type') || '';
    if ([409, 422].includes(status) && contentType.includes('text/html')) {
      event.detail.shouldSwap = true;
      event.detail.isError = false;
    }
  });

  document.body.addEventListener('htmx:afterSwap', (event) => {
    if (event.detail.target?.id !== 'policy-results') return;
    const summary = event.detail.target.querySelector('.result-summary p');
    if (summary) {
      const announcement = document.querySelector('.global-status');
      if (announcement) announcement.textContent = summary.textContent.trim();
    }
  });

  document.body.addEventListener('htmx:responseError', () => {
    const announcement = document.querySelector('.global-status');
    if (announcement) announcement.textContent = 'The page could not be refreshed. Your search options are unchanged.';
  });
})();
