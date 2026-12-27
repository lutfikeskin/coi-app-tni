(() => {
  const {serializeForm, REVIEW_SAVE_ONLY_FIELDS} = window.TNIFormSerialize;
  const retryDelays = [700, 1400, 2800];
  let timer = null;
  let inFlight = null;
  let activeForm = null;
  let retryCount = 0;
  let reviewSaveInProgress = false;
  const reviewDraftForm = (form) => form instanceof HTMLFormElement
    && form.hasAttribute('data-review-draft-autosave');
  const isReviewSaveOnlyControl = (control) => REVIEW_SAVE_ONLY_FIELDS.includes(control?.name);
  const isDirtyLeaveForm = (form) => window.TNIDirtyLeave.isDirtyLeaveForm(form);
  const cancelPendingReviewDraftAutosave = () => {
    clearTimeout(timer);
    timer = null;
  };

  const restoreValues = (form, values, saveOnly = false) => {
    for (const control of form.elements) {
      if (!control.name || ['_csrf', 'expected_draft_version', 'expected_state_token', 'idempotency_key'].includes(control.name)) continue;
      if (saveOnly && !isReviewSaveOnlyControl(control)) continue;
      const saved = values.getAll(control.name);
      if (['checkbox', 'radio'].includes(control.type)) control.checked = saved.includes(control.value);
      else if (control.multiple && control.options) {
        for (const option of control.options) option.selected = saved.includes(option.value);
      } else if (saved.length && 'value' in control) control.value = saved[0];
    }
  };

  document.addEventListener('htmx:before:swap', (event) => {
    const ctx = event.detail.ctx;
    if (!ctx.reviewAutosave) return;
    const form = ctx.sourceElement;
    if (!form.isConnected || activeForm !== form) {
      event.preventDefault();
      return;
    }
    ctx.latestValues = new FormData(form);
    ctx.hasNewEdits = serializeForm(form) !== ctx.sentSnapshot;
  });
  document.addEventListener('htmx:after:swap', (event) => {
    const ctx = event.detail.ctx;
    if (!ctx.reviewAutosave || !ctx.sourceElement.isConnected) return;
    const form = ctx.sourceElement;
    if (ctx.latestValues) {
      restoreValues(form, ctx.latestValues, ctx.response.status < 400 && !ctx.hasNewEdits);
    }
    if (ctx.response.status >= 200 && ctx.response.status < 300) {
      window.TNIDirtyLeave.markSaved(form, ctx.sentSnapshot);
    }
  });

  const sendReviewDraftAutosave = (form) => {
    if (!reviewDraftForm(form) || !form.isConnected || reviewSaveInProgress || inFlight) return;
    if (!isDirtyLeaveForm(form)) return;
    if (activeForm !== form) retryCount = 0;
    activeForm = form;
    const sentSnapshot = serializeForm(form);
    let responseStatus = 0;
    let newEdits = false;
    const finished = (event) => {
      const ctx = event.detail.ctx;
      if (!ctx.reviewAutosave) return;
      responseStatus = ctx.response?.status || 0;
      newEdits = ctx.hasNewEdits || false;
    };
    form.addEventListener('htmx:finally:request', finished);
    inFlight = htmx.ajax('POST', form.dataset.reviewDraftAction, {
      source: form,
      target: '#process-policies-review-form',
      swap: 'outerMorph',
      select: '#process-policies-review-form',
      reviewAutosave: true,
      sentSnapshot,
    }).finally(() => {
      form.removeEventListener('htmx:finally:request', finished);
      inFlight = null;
      if (!form.isConnected || activeForm !== form || reviewSaveInProgress) return;
      if (responseStatus >= 200 && responseStatus < 300) {
        retryCount = 0;
        form.querySelector('[data-review-draft-autosave-retry-notice]')?.remove();
        const status = document.querySelector('.global-status');
        if (status?.dataset.statusSource === 'review-draft-autosave-error') {
          status.textContent = 'Draft autosave recovered.';
          delete status.dataset.statusSource;
        }
        if (newEdits && isDirtyLeaveForm(form)) scheduleReviewDraftAutosave(form, 0);
      } else if (responseStatus === 0 || responseStatus >= 500) {
        const delay = retryDelays[retryCount++];
        const status = document.querySelector('.global-status');
        if (delay !== undefined) {
          if (status) {
            status.dataset.statusSource = 'review-draft-autosave-error';
            status.textContent = 'Draft autosave could not be completed. Retrying your edits.';
          }
          scheduleReviewDraftAutosave(form, delay);
        } else if (!form.querySelector('[data-review-draft-autosave-retry-notice]')) {
          const notice = document.createElement('p');
          notice.className = 'form-notice notice-error review-draft-status';
          notice.setAttribute('role', 'alert');
          notice.setAttribute('data-review-draft-autosave-retry-notice', '');
          notice.textContent = 'Draft autosave could not be completed. Your edits remain on this page; try again or save to the database.';
          form.prepend(notice);
          if (status) { status.textContent = ''; delete status.dataset.statusSource; }
        }
      }
      // 409/422 remain visible and dirty. Retry only after another user edit.
    });
    return inFlight;
  };
  const scheduleReviewDraftAutosave = (form, delay = 700) => {
    cancelPendingReviewDraftAutosave();
    timer = setTimeout(() => sendReviewDraftAutosave(form), delay);
  };
  const changed = (event) => {
    if (isReviewSaveOnlyControl(event.target)) {
      event.target.closest('.update-confirmation')?.classList.remove('is-invalid');
      return;
    }
    const form = event.target.closest('form[data-review-draft-autosave]');
    if (!form || reviewSaveInProgress) return;
    retryCount = 0;
    scheduleReviewDraftAutosave(form);
  };
  document.body.addEventListener('input', changed);
  document.body.addEventListener('change', changed);
  document.body.addEventListener('focusout', (event) => {
    if (isReviewSaveOnlyControl(event.target)) return;
    const form = event.target.closest('form[data-review-draft-autosave]');
    if (!form?.isConnected || !isDirtyLeaveForm(form) || reviewSaveInProgress) return;
    // Do not autosave-morph while the user is still moving across fields inside
    // a newly cloned, empty collection row (the server strips empty rows).
    const next = event.relatedTarget;
    if (next instanceof Element && next.closest('[data-new-row]')) return;
    cancelPendingReviewDraftAutosave();
    sendReviewDraftAutosave(form);
  });

  document.body.addEventListener('invalid', (event) => {
    const input = event.target;
    if (!isReviewSaveOnlyControl(input)) return;
    input.closest('.update-confirmation')?.classList.add('is-invalid');
  }, true);

  const preserveRestoreFocus = (event) => {
    if (event.target?.closest?.('[data-restore-field]')) event.preventDefault();
  };
  document.body.addEventListener('pointerdown', preserveRestoreFocus);
  document.body.addEventListener('mousedown', preserveRestoreFocus);

  // Wave 4: stage the related-policy id before the native form(formaction)
  // submit. Replaces a CSP-blocked inline onclick (script-src 'self' forbids
  // inline handlers), which silently submitted an empty related_policy_id.
  // No preventDefault: the native submit must proceed with the staged value.
  document.body.addEventListener('click', (event) => {
    const button = event.target?.closest?.('[data-set-related-policy]');
    if (!button) return;
    const formId = button.getAttribute('form') || '';
    const form = formId ? document.getElementById(formId) : button.closest('form');
    const hidden = form?.querySelector?.('input[name="related_policy_id"]')
      || (formId
        ? document.querySelector(`input[name="related_policy_id"][form="${CSS.escape(formId)}"]`)
        : null);
    if (hidden instanceof HTMLInputElement) {
      hidden.value = button.getAttribute('data-set-related-policy') || '';
    }
  });

  document.body.addEventListener('click', (event) => {
    const field = event.target?.closest?.('[data-review-field]');
    if (!field || event.target.closest('button, a, input, select, textarea, label')) return;
    const input = field.querySelector('[data-review-field-input]');
    if (input instanceof HTMLInputElement) input.focus();
  });
  document.body.addEventListener('focusin', (event) => {
    const field = event.target?.closest?.('[data-review-field]');
    if (field) field.classList.add('is-editing');
  });
  document.body.addEventListener('focusout', (event) => {
    const field = event.target?.closest?.('[data-review-field]');
    if (!field) return;
    const next = event.relatedTarget;
    if (next instanceof Node && field.contains(next)) return;
    field.classList.remove('is-editing');
  });

  document.body.addEventListener('click', (event) => {
    const restore = event.target?.closest?.('[data-restore-field]');
    if (!restore) return;
    event.preventDefault();
    const name = restore.getAttribute('data-restore-field');
    const value = restore.getAttribute('data-restore-value') || '';
    const form = restore.closest('form');
    const input = form?.querySelector(`[name="${CSS.escape(name || '')}"]`);
    if (!(input instanceof HTMLInputElement)) return;
    input.value = value;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new Event('change', { bubbles: true }));
    input.focus();
  });

  document.body.addEventListener('click', async (event) => {
    const discard = event.target.closest('[data-review-draft-discard]');
    if (!discard) return;
    event.preventDefault();
    if (reviewSaveInProgress) return;
    const form = discard.closest('form');
    reviewSaveInProgress = true;
    cancelPendingReviewDraftAutosave();
    await inFlight;
    if (form.isConnected) {
      const payload = new FormData();
      for (const field of ['_csrf', 'expected_draft_version', 'expected_state_token']) {
        const input = form.querySelector(`input[name="${field}"]`);
        if (input instanceof HTMLInputElement) payload.append(field, input.value);
      }
      await htmx.ajax('POST', discard.dataset.reviewDraftDiscardAction, {
        source: discard,
        values: payload,
        target: '#process-policies-review',
        swap: 'outerHTML',
      });
    }
    reviewSaveInProgress = false;
  });

  document.body.addEventListener('submit', async (event) => {
    const form = event.target;
    if (!reviewDraftForm(form) && form.id !== 'process-policies-skip-form') return;
    if (event.defaultPrevented) return;
    cancelPendingReviewDraftAutosave();
    if (reviewSaveInProgress) {
      event.preventDefault();
      return;
    }
    reviewSaveInProgress = true;
    if (inFlight) {
      event.preventDefault();
      const submitter = event.submitter;
      await inFlight;
      reviewSaveInProgress = false;
      if (form.isConnected) form.requestSubmit(submitter?.isConnected ? submitter : undefined);
    }
    // If native validation or another listener prevents submission, allow edits.
    setTimeout(() => { reviewSaveInProgress = false; }, 0);
  });
})();
