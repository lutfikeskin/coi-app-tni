(() => {
  // Evidence buttons navigate the browser's native PDF viewer.
  const wirePdfPageJumpButtons = () => {
    document.querySelectorAll('[data-pdf-jump]:not([data-pdf-jump-wired])').forEach((button) => {
      button.dataset.pdfJumpWired = '1';
      button.addEventListener('click', () => {
        const targetId = button.getAttribute('data-pdf-jump-target');
        const page = parseInt(button.getAttribute('data-pdf-jump'), 10);
        const frame = targetId ? document.getElementById(targetId) : null;
        if (!frame || !page) return;
        const fallback = frame.querySelector('iframe[src], object[data]');
        if (fallback) {
          const attribute = fallback.matches('iframe') ? 'src' : 'data';
          const base = (fallback.getAttribute(attribute) || '').split('#')[0];
          fallback.setAttribute(attribute, `${base}#navpanes=0&page=${page}`);
        }
      });
    });
  };

  wirePdfPageJumpButtons();
  document.body.addEventListener('htmx:afterSwap', wirePdfPageJumpButtons);
})();
