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

  const freezeReview = (form) => {
    form.dataset.conflict = 'true';
    cancelPendingReviewDraftAutosave();
    for (const control of form.elements) {
      if (control.type === 'submit' || control.matches('[data-review-draft-discard]')) {
        control.disabled = true;
      }
    }
    const skip = document.getElementById('process-policies-skip-form');
    if (skip) skip.querySelector('button').disabled = true;
  };

  // Autosave replaces only the notice. The operator owns the inputs and focus.
  document.addEventListener('htmx:before:swap', (event) => {
    const ctx = event.detail.ctx;
    if (ctx.reviewAutosave && (!ctx.sourceElement.isConnected || activeForm !== ctx.sourceElement)) {
      event.preventDefault();
    }
  });
  document.addEventListener('htmx:after:swap', (event) => {
    const ctx = event.detail.ctx;
    if (!ctx.reviewAutosave || !ctx.sourceElement.isConnected) return;
    const form = ctx.sourceElement;
    if (ctx.response.status === 409) {
      freezeReview(form);
      document.getElementById('process-policies-draft-notice')?.scrollIntoView({block: 'nearest'});
      return;
    }
    if (!ctx.response.raw.ok) return;
    const notice = document.getElementById('process-policies-draft-notice');
    if (!notice?.dataset.stateToken) return;
    form.elements.expected_state_token.value = notice.dataset.stateToken;
    const skip = document.getElementById('process-policies-skip-form');
    if (skip) skip.elements.expected_state_token.value = notice.dataset.stateToken;
    form.querySelector('[data-review-draft-discard]').hidden = false;
    window.TNIDirtyLeave.markSaved(form, ctx.sentSnapshot);
    ctx.hasNewEdits = serializeForm(form) !== ctx.sentSnapshot;
    if (ctx.hasNewEdits) notice.textContent = 'Saving changes...';
  });

  const sendReviewDraftAutosave = (form) => {
    if (!reviewDraftForm(form) || form.dataset.conflict || !form.isConnected || reviewSaveInProgress || inFlight) return;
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
      target: '#process-policies-draft-notice',
      swap: 'outerHTML',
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
      // A validation error can be corrected locally. A conflict requires a fresh read.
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
    if (!form || reviewSaveInProgress || form.dataset.conflict) return;
    const field = event.target.closest('[data-review-field]');
    const restore = field?.querySelector('[data-restore-field]');
    if (restore) {
      restore.hidden = event.target.value === restore.dataset.restoreValue;
      field.classList.toggle('is-edited', !restore.hidden);
    }
    retryCount = 0;
    scheduleReviewDraftAutosave(form);
  };
  document.body.addEventListener('input', changed);
  document.body.addEventListener('change', changed);
  document.body.addEventListener('focusout', (event) => {
    if (isReviewSaveOnlyControl(event.target)) return;
    const form = event.target.closest('form[data-review-draft-autosave]');
    if (!form?.isConnected || !isDirtyLeaveForm(form) || reviewSaveInProgress) return;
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
    try {
      await inFlight;
      if (!form.isConnected || form.dataset.conflict) return;
      // HTMX also collects the button's enclosing form. Discard needs only the two tokens.
      discard.addEventListener('htmx:config:request', (event) => {
        const {ctx} = event.detail;
        ctx.request.body = new URLSearchParams(ctx.values);
      }, {once: true});
      await htmx.ajax('POST', discard.dataset.reviewDraftDiscardAction, {
        source: discard,
        values: {
          _csrf: form.elements._csrf.value,
          expected_state_token: form.elements.expected_state_token.value,
        },
        target: '#process-policies-review',
        swap: 'outerHTML',
      });
    } finally {
      reviewSaveInProgress = false;
    }
  });

  document.body.addEventListener('submit', async (event) => {
    const form = event.target;
    if (form.id !== 'process-policies-review-form' && form.id !== 'process-policies-skip-form') return;
    if (!form.elements.expected_state_token?.value) {
      event.preventDefault();
      return;
    }
    if (event.defaultPrevented) return;
    cancelPendingReviewDraftAutosave();
    if (reviewSaveInProgress || document.querySelector('#process-policies-review-form[data-conflict]')) {
      event.preventDefault();
      return;
    }
    reviewSaveInProgress = true;
    if (inFlight) {
      event.preventDefault();
      const submitter = event.submitter;
      try {
        await inFlight;
      } finally {
        reviewSaveInProgress = false;
      }
      if (form.isConnected && !document.querySelector('#process-policies-review-form[data-conflict]')) {
        form.requestSubmit(submitter?.isConnected ? submitter : undefined);
      }
      return;
    }
    // If native validation or another listener prevents submission, allow edits.
    setTimeout(() => { reviewSaveInProgress = false; }, 0);
  });
})();
