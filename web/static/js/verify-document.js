// Verify Document: keep the picker to one file, advance the stepper, and dim
// the previous result and preview once a different file is chosen. The checked
// PDF itself opens in the browser's own viewer (see the preview fragment).
(() => {
  const verifyInput = () => document.querySelector('[data-verify-form] [data-upload-input]');

  const setStep = (step) => {
    document.querySelectorAll('[data-verify-stepper] [data-verify-step]').forEach((item) => {
      const active = Number(item.dataset.verifyStep) === step;
      item.classList.toggle('is-active', active);
      if (active) item.setAttribute('aria-current', 'step');
      else item.removeAttribute('aria-current');
    });
  };

  const markStale = (stale) => {
    document.querySelectorAll('#verify-result[data-verify-status], #verify-preview').forEach((element) => {
      element.classList.toggle('is-stale', stale);
    });
  };

  const syncSelection = () => {
    const input = verifyInput();
    if (!input) return;
    const hasFile = Boolean(input.files && input.files.length);
    markStale(hasFile);
    setStep(hasFile ? 2 : 1);
  };

  document.addEventListener('change', (event) => {
    if (event.target === verifyInput()) syncSelection();
  });

  // upload.js appends dropped files; this picker checks one file at a time.
  document.addEventListener('drop', (event) => {
    const input = verifyInput();
    if (!input || !event.target.closest?.('[data-verify-form] [data-upload-dropzone]')) return;
    input.value = '';
    window.setTimeout(() => {
      if (input.files && input.files.length > 1) {
        const transfer = new DataTransfer();
        transfer.items.add(input.files[0]);
        input.files = transfer.files;
      }
      input.dispatchEvent(new Event('change', { bubbles: true }));
    }, 0);
  }, true);

  document.addEventListener('click', (event) => {
    if (!event.target.closest?.('[data-verify-form] [data-upload-clear], [data-verify-form] [data-upload-remove]')) return;
    window.setTimeout(syncSelection, 0);
  });

  document.addEventListener('htmx:after:swap', () => {
    if (!document.querySelector('#verify-result[data-verify-status]')) return;
    markStale(false);
    setStep(3);
  });
})();
