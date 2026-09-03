(() => {
  // Canonical serializeForm lives in form-serialize.js; fallback below keeps
  // autosave working if that asset fails to load.
  const REVIEW_SAVE_ONLY_FIELDS = new Set(
    (window.TNIFormSerialize && window.TNIFormSerialize.REVIEW_SAVE_ONLY_FIELDS) || [
      'confirm_existing_update',
    ]
  );
  const REVIEW_DRAFT_AUTOSAVE_RETRY_DELAYS = [700, 1400, 2800];
  let draftAutosaveTimer = null;
  let draftAutosaveInFlight = false;
  let draftAutosaveRetryCount = 0;
  let queuedReviewDraftValues = null;
  let activeReviewDraftAutosaveForm = null;
  let reviewSaveInProgress = false;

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

  const isReviewSaveOnlyControl = (target) => (
    target instanceof HTMLInputElement && REVIEW_SAVE_ONLY_FIELDS.has(target.name)
  );

  const isDirtyLeaveForm = (form) => {
    if (!(form instanceof HTMLFormElement) || !form.hasAttribute('data-dirty-leave')) return false;
    const baseline = form.dataset.dirtyBaseline || '';
    return serializeForm(form) !== baseline;
  };

  const reviewDraftForm = (form) => (
    form instanceof HTMLFormElement && form.hasAttribute('data-review-draft-autosave')
  );

  document.body.addEventListener('htmx:responseError', (event) => {
    const elt = event.detail?.elt;
    const form = elt instanceof Element
      ? elt.closest('form[data-review-draft-autosave]')
      : null;
    if (!reviewDraftForm(form) && !reviewDraftForm(elt)) return;
    const announcement = document.querySelector('.global-status');
    if (!announcement) return;
    announcement.dataset.statusSource = 'review-draft-autosave-error';
    announcement.textContent = 'Draft autosave could not be completed. Retrying your edits.';
  });

  const clearReviewDraftAutosaveRetryNotice = (form) => {
    form?.querySelector('[data-review-draft-autosave-retry-notice]')?.remove();
  };

  const resetReviewDraftAutosaveRetries = (form) => {
    draftAutosaveRetryCount = 0;
    clearReviewDraftAutosaveRetryNotice(form);
  };

  const announceReviewDraftAutosaveRecovery = () => {
    const announcement = document.querySelector('.global-status');
    if (announcement?.dataset.statusSource !== 'review-draft-autosave-error') return;
    announcement.textContent = 'Draft autosave recovered.';
    delete announcement.dataset.statusSource;
  };

  const showReviewDraftAutosaveRetryNotice = (form) => {
    if (!reviewDraftForm(form)
      || form.querySelector('[data-review-draft-autosave-retry-notice]')) return;
    const announcement = document.querySelector('.global-status');
    if (announcement?.dataset.statusSource === 'review-draft-autosave-error') {
      announcement.textContent = 'Draft autosave could not be completed. Your edits remain on this page; try again or save to the database.';
      delete announcement.dataset.statusSource;
    }
    const notice = document.createElement('p');
    notice.className = 'form-notice notice-error review-draft-status';
    notice.setAttribute('role', 'alert');
    notice.setAttribute('data-review-draft-autosave-retry-notice', '');
    notice.textContent = 'Draft autosave could not be completed. Your edits remain on this page; try again or save to the database.';
    form.prepend(notice);
  };

  const queueReviewDraftValues = (form) => {
    if (reviewDraftForm(form)) queuedReviewDraftValues = new FormData(form);
  };

  const applyQueuedReviewDraftValues = (form, values) => {
    if (!reviewDraftForm(form) || !(values instanceof FormData)) return;
    for (const control of form.elements) {
      if (!(control instanceof HTMLInputElement)
        && !(control instanceof HTMLSelectElement)
        && !(control instanceof HTMLTextAreaElement)) continue;
      if (!control.name || control.name === '_csrf' || control.name === 'expected_draft_version') {
        continue;
      }
      const saved = values.getAll(control.name);
      if (control instanceof HTMLInputElement && ['checkbox', 'radio'].includes(control.type)) {
        control.checked = saved.includes(control.value);
      } else if (control instanceof HTMLSelectElement && control.multiple) {
        for (const option of control.options) option.selected = saved.includes(option.value);
      } else if (saved.length) {
        control.value = saved[0];
      }
    }
  };

  const cancelPendingReviewDraftAutosave = () => {
    if (draftAutosaveTimer) window.clearTimeout(draftAutosaveTimer);
    draftAutosaveTimer = null;
    queuedReviewDraftValues = null;
  };

  const sendReviewDraftAutosave = (form) => {
    if (reviewSaveInProgress) return;
    if (!reviewDraftForm(form) || typeof htmx === 'undefined' || !isDirtyLeaveForm(form)) return;
    if (draftAutosaveInFlight) {
      queueReviewDraftValues(form);
      return;
    }
    const action = form.dataset.reviewDraftAction;
    if (!action) return;
    draftAutosaveInFlight = true;
    activeReviewDraftAutosaveForm = form;
    form.addEventListener('htmx:afterRequest', (event) => {
      finishReviewDraftAutosave(form, event.detail.xhr?.status ?? 0);
    }, { once: true });
    htmx.ajax('POST', action, {
      source: form,
      target: '#process-policies-review',
      swap: 'outerHTML',
    });
  };

  const scheduleReviewDraftAutosave = (form, delay = 700) => {
    if (reviewSaveInProgress) return;
    if (!reviewDraftForm(form) || typeof htmx === 'undefined') return;
    if (draftAutosaveInFlight) {
      queueReviewDraftValues(form);
      return;
    }
    if (draftAutosaveTimer) window.clearTimeout(draftAutosaveTimer);
    draftAutosaveTimer = window.setTimeout(() => {
      draftAutosaveTimer = null;
      sendReviewDraftAutosave(form);
    }, delay);
  };

  const finishReviewDraftAutosave = (form, status) => {
    if (form !== activeReviewDraftAutosaveForm) return;
    activeReviewDraftAutosaveForm = null;
    draftAutosaveInFlight = false;
    if (reviewSaveInProgress) {
      queuedReviewDraftValues = null;
      return;
    }
    const current = document.querySelector('form[data-review-draft-autosave]');
    const retryable = status === 0 || status >= 500;
    if (status >= 200 && status < 300) {
      resetReviewDraftAutosaveRetries(current);
      announceReviewDraftAutosaveRecovery();
    }
    if (queuedReviewDraftValues) {
      const values = queuedReviewDraftValues;
      queuedReviewDraftValues = null;
      applyQueuedReviewDraftValues(current, values);
      scheduleReviewDraftAutosave(current, 0);
    } else if (retryable && current) {
      const retryDelay = REVIEW_DRAFT_AUTOSAVE_RETRY_DELAYS[draftAutosaveRetryCount];
      if (retryDelay === undefined) {
        showReviewDraftAutosaveRetryNotice(current);
      } else {
        draftAutosaveRetryCount += 1;
        scheduleReviewDraftAutosave(current, retryDelay);
      }
    }
  };

  const scheduleChangedReviewDraftAutosave = (form) => {
    resetReviewDraftAutosaveRetries(form);
    scheduleReviewDraftAutosave(form);
  };

  document.body.addEventListener('input', (event) => {
    if (isReviewSaveOnlyControl(event.target)) return;
    const form = event.target?.closest?.('form[data-review-draft-autosave]');
    if (form) scheduleChangedReviewDraftAutosave(form);
  });
  document.body.addEventListener('change', (event) => {
    if (isReviewSaveOnlyControl(event.target)) {
      event.target.closest('.update-confirmation')?.classList.remove('is-invalid');
      return;
    }
    const form = event.target?.closest?.('form[data-review-draft-autosave]');
    if (form) scheduleChangedReviewDraftAutosave(form);
  });
  document.body.addEventListener('focusout', (event) => {
    if (isReviewSaveOnlyControl(event.target)) return;
    const form = event.target?.closest?.('form[data-review-draft-autosave]');
    if (!reviewDraftForm(form) || !isDirtyLeaveForm(form)) return;
    if (draftAutosaveTimer) window.clearTimeout(draftAutosaveTimer);
    draftAutosaveTimer = null;
    sendReviewDraftAutosave(form);
  }, true);

  document.body.addEventListener('htmx:beforeSwap', (event) => {
    if (!reviewSaveInProgress) return;
    if (event.detail?.target?.id === 'process-policies-review') {
      event.preventDefault();
    }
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

  document.body.addEventListener('click', (event) => {
    const discard = event.target?.closest?.('[data-review-draft-discard]');
    if (!discard) return;
    event.preventDefault();
    if (typeof htmx === 'undefined') return;
    const action = discard.dataset.reviewDraftDiscardAction;
    if (!action) return;
    const form = discard.closest('form[data-review-draft-autosave]');
    htmx.ajax('POST', action, {
      source: form || discard,
      target: '#process-policies-review',
      swap: 'outerHTML',
      values: form || undefined,
    });
  });

  document.body.addEventListener('submit', (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    if (!form.hasAttribute('data-review-draft-autosave')) return;
    reviewSaveInProgress = true;
    cancelPendingReviewDraftAutosave();
  });
})();
