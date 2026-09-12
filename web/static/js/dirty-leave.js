(() => {
  const baselines = new WeakMap();
  const serializeForm = window.TNIFormSerialize.serializeForm;
  const dirtyLeaveForms = () => [...document.querySelectorAll('form[data-dirty-leave]')];
  const markSaved = (form, snapshot = serializeForm(form)) => {
    baselines.set(form, snapshot);
    form.dataset.dirtyBaseline = snapshot;
  };
  const markDirtyLeaveBaselines = () => {
    dirtyLeaveForms().forEach((form) => {
      if (!baselines.has(form)) markSaved(form);
    });
  };
  const isDirtyLeaveForm = (form) => form instanceof HTMLFormElement
    && form.hasAttribute('data-dirty-leave')
    && serializeForm(form) !== baselines.get(form);
  const anyDirtyLeave = () => dirtyLeaveForms().some(isDirtyLeaveForm);
  const dirtyLeaveMessage = () => dirtyLeaveForms().find(isDirtyLeaveForm)?.dataset.dirtyLeaveMessage
    || 'You have unsaved changes. Leave without saving?';
  const confirmLeave = () => !anyDirtyLeave() || window.confirm(dirtyLeaveMessage());
  let nativeSubmit = false;

  markDirtyLeaveBaselines();
  document.addEventListener('htmx:after:swap', markDirtyLeaveBaselines);
  document.body.addEventListener('submit', (event) => {
    // Native saves carry the fields to the server. Failed HTMX saves do not
    // advance baselines or suppress a later leave warning.
    queueMicrotask(() => {
      if (!event.defaultPrevented && !event.target.matches('[hx-post], [hx-get]')) {
        nativeSubmit = true;
        window.setTimeout(() => { nativeSubmit = false; }, 2000);
      }
    });
  });
  window.addEventListener('beforeunload', (event) => {
    if (nativeSubmit || !anyDirtyLeave()) return;
    event.preventDefault();
    event.returnValue = '';
  });
  window.TNIDirtyLeave = {
    dirtyLeaveForms, isDirtyLeaveForm, anyDirtyLeave, dirtyLeaveMessage,
    markDirtyLeaveBaselines, markSaved, confirmLeave,
  };
})();
