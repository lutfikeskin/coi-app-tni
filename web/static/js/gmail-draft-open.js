(() => {
  const link = document.querySelector('[data-gmail-draft-open]');
  if (!link) return;
  const url = new URL(link.href);
  if (url.origin === 'https://mail.google.com' && url.pathname === '/mail/') {
    window.location.replace(url.href);
  }
})();
