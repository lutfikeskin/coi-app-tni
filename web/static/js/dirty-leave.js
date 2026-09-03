// Wave 2 split of app.js: pure move, no logic changes. Load order in
// web/templates/shell/base.html (all `defer`, document order) is the contract:
// form-serialize -> upload -> combobox -> dirty-leave -> pdf-viewer -> app.
(() => {
  // Save-time-only controls. Checking them must not mark the review dirty or
  // trigger draft autosave, or the HTMX swap unchecks the box and Save looks dead.
  // Canonical definitions live in form-serialize.js (window.TNIFormSerialize);
  // the locals below are a fallback if that asset fails to load.
  const REVIEW_SAVE_ONLY_FIELDS = new Set(
    (window.TNIFormSerialize && window.TNIFormSerialize.REVIEW_SAVE_ONLY_FIELDS) || [
      'confirm_existing_update',
    ]
  );

  const serializeForm =
    (window.TNIFormSerialize && window.TNIFormSerialize.serializeForm) ||
    ((form) => {
      const data = new FormData(form);
      const parts = [];
      for (const [key, value] of data.entries()) {
        if (key === '_csrf' || key === 'idempotency_key') continue;
        if (REVIEW_SAVE_ONLY_FIELDS.has(key)) continue;
        parts.push(`${key}=${String(value)}`);
      }
      parts.sort();
      return parts.join('&');
    });

  const dirtyLeaveForms = () => [...document.querySelectorAll('form[data-dirty-leave]')];

  const markDirtyLeaveBaselines = () => {
    dirtyLeaveForms().forEach((form) => {
      form.dataset.dirtyBaseline = serializeForm(form);
      form.dataset.dirty = '0';
    });
  };

  const isDirtyLeaveForm = (form) => {
    if (!(form instanceof HTMLFormElement) || !form.hasAttribute('data-dirty-leave')) return false;
    const baseline = form.dataset.dirtyBaseline || '';
    return serializeForm(form) !== baseline;
  };

  const anyDirtyLeave = () => dirtyLeaveForms().some((form) => isDirtyLeaveForm(form));

  const dirtyLeaveMessage = () => {
    const form = dirtyLeaveForms().find((item) => isDirtyLeaveForm(item));
    return form?.dataset.dirtyLeaveMessage
      || 'You have unsaved changes. Leave without saving?';
  };

  markDirtyLeaveBaselines();
  document.body.addEventListener('htmx:afterSwap', () => {
    markDirtyLeaveBaselines();
  });

  document.body.addEventListener('input', (event) => {
    const form = event.target?.closest?.('form[data-dirty-leave]');
    if (!(form instanceof HTMLFormElement)) return;
    form.dataset.dirty = isDirtyLeaveForm(form) ? '1' : '0';
  });
  document.body.addEventListener('change', (event) => {
    const form = event.target?.closest?.('form[data-dirty-leave]');
    if (!(form instanceof HTMLFormElement)) return;
    form.dataset.dirty = isDirtyLeaveForm(form) ? '1' : '0';
  });

  window.addEventListener('beforeunload', (event) => {
    if (!anyDirtyLeave()) return;
    event.preventDefault();
    event.returnValue = '';
  });

  window.TNIDirtyLeave = {
    dirtyLeaveForms,
    isDirtyLeaveForm,
    anyDirtyLeave,
    dirtyLeaveMessage,
    markDirtyLeaveBaselines,
  };
})();
