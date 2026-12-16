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

  document.addEventListener('htmx:after:swap', () => {
    if (!document.querySelector('#verify-result[data-verify-status]')) return;
    markStale(false);
    setStep(3);
  });
})();
