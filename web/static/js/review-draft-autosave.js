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
  // Focus snapshot taken at autosave send time so the narrowed form-only swap
  // can hand focus back to the field the user was editing.
  let pendingAutosaveFocus = null;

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

  const captureAutosaveFocus = (form) => {
    pendingAutosaveFocus = null;
    const active = document.activeElement;
    if (active instanceof HTMLElement && active.name && form.contains(active)) {
      pendingAutosaveFocus = {
        name: active.name,
        start: typeof active.selectionStart === 'number' ? active.selectionStart : null,
        end: typeof active.selectionEnd === 'number' ? active.selectionEnd : null,
      };
    }
  };

  const restoreAutosaveFocus = () => {
    const snapshot = pendingAutosaveFocus;
    pendingAutosaveFocus = null;
    if (!snapshot || document.activeElement !== document.body) return;
    const field = document.querySelector(
      `form[data-review-draft-autosave] [name="${CSS.escape(snapshot.name)}"]`
    );
    if (!(field instanceof HTMLElement)) return;
    field.focus({ preventScroll: true });
    try {
      if (snapshot.start !== null && typeof field.setSelectionRange === 'function') {
        field.setSelectionRange(snapshot.start, snapshot.end ?? snapshot.start);
      }
    } catch (_) {
      /* Non-text controls have no caret; focus alone is the win. */
    }
  };

  // The section-level draft notice lives outside the autosave-swapped form.
  // Mirror it from the autosave response so "Draft saved." keeps working.
  const syncDraftNotice = (responseText) => {
    const live = document.getElementById('process-policies-draft-notice');
    if (!live || typeof responseText !== 'string' || !responseText) return;
    let fresh = null;
    try {
      fresh = new DOMParser()
        .parseFromString(responseText, 'text/html')
        .getElementById('process-policies-draft-notice');
    } catch (_) {
      return;
    }
    // Replace only: error bodies (500 pages, plain text) carry no slot and
    // must never clear the live notice.
    if (fresh) live.replaceWith(fresh);
  };

  const sendReviewDraftAutosave = (form) => {
    if (reviewSaveInProgress) return;
    if (!(form instanceof HTMLFormElement) || !form.isConnected) return;
    if (!reviewDraftForm(form) || typeof htmx === 'undefined' || !isDirtyLeaveForm(form)) return;
    if (draftAutosaveInFlight) {
      queueReviewDraftValues(form);
      return;
    }
    const action = form.dataset.reviewDraftAction;
    if (!action) return;
    draftAutosaveInFlight = true;
    activeReviewDraftAutosaveForm = form;
    captureAutosaveFocus(form);
    form.addEventListener('htmx:afterRequest', (event) => {
      const xhr = event.detail.xhr;
      finishReviewDraftAutosave(form, xhr?.status ?? 0, xhr?.responseText);
    }, { once: true });
    // NOTE (Wave 3 debug): a full-section fallback via htmx.swap() was tried
    // for 409s and reverted. htmx.swap() moves focus itself, the extra swap
    // fires detach-blur which queues values, and the narrow swap cannot be
    // reliably cancelled from here in 2.0.9 — the combination resent in a
    // tight loop. 409s therefore take the same form-only path as 2xx, with
    // the section-level conflict notice mirrored by syncDraftNotice below.
    // Disposition badges/summaries refresh on the next save/discard instead.
    htmx.ajax('POST', action, {
      source: form,
      target: '#process-policies-review-form',
      swap: 'outerHTML',
      select: '#process-policies-review-form',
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

  const finishReviewDraftAutosave = (form, status, responseText) => {
    if (form !== activeReviewDraftAutosaveForm) return;
    activeReviewDraftAutosaveForm = null;
    draftAutosaveInFlight = false;
    if (reviewSaveInProgress) {
      queuedReviewDraftValues = null;
      pendingAutosaveFocus = null;
      return;
    }
    const current = document.querySelector('form[data-review-draft-autosave]');
    const retryable = status === 0 || status >= 500;
    if (status >= 200 && status < 300) {
      resetReviewDraftAutosaveRetries(current);
      announceReviewDraftAutosaveRecovery();
      syncDraftNotice(responseText);
    } else if (status === 409 || status === 422) {
      // Validation/stale responses swap the form only; mirror the
      // section-level notice (e.g. version-conflict text) the same way.
      syncDraftNotice(responseText);
    }
    restoreAutosaveFocus();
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
    // Swaps detach the focused field, firing focusout on a stale subtree.
    // Never resend from a detached form: its baseline predates the swap and
    // always reads dirty, which self-perpetuates (observed as a 409 storm).
    if (!form?.isConnected) return;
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

  document.body.addEventListener('click', (event) => {
    const discard = event.target?.closest?.('[data-review-draft-discard]');
    if (!discard) return;
    event.preventDefault();
    if (typeof htmx === 'undefined') return;
    const action = discard.dataset.reviewDraftDiscardAction;
    if (!action) return;
    const form = discard.closest('form.review-save-form');
    const resumeAutosave = reviewDraftForm(form);
    cancelPendingReviewDraftAutosave();
    form?.removeAttribute('data-review-draft-autosave');
    htmx.ajax('POST', action, {
      source: form || discard,
      target: '#process-policies-review',
      swap: 'outerHTML',
      values: form || undefined,
    }).finally(() => {
      if (resumeAutosave && form.isConnected) form.setAttribute('data-review-draft-autosave', '');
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
