(() => {
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content;

  document.body.addEventListener('htmx:configRequest', (event) => {
    if (csrfToken) event.detail.headers['X-CSRF-Token'] = csrfToken;
  });

  document.body.addEventListener('submit', (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    if (!form.hasAttribute('data-csrf-multipart') || !csrfToken) return;
    event.preventDefault();
    const action = form.getAttribute('action') || window.location.href;
    const method = (form.getAttribute('method') || 'post').toUpperCase();
    fetch(action, {
      method,
      headers: { 'X-CSRF-Token': csrfToken },
      body: new FormData(form),
      credentials: 'same-origin',
      redirect: 'follow',
    }).then((response) => {
      if (response.ok || (response.status >= 300 && response.status < 400)) {
        window.location.assign(response.url || action);
        return;
      }
      const announcement = document.querySelector('.global-status');
      if (announcement) {
        announcement.textContent =
          'The upload was rejected (' + response.status + '). Refresh the page and try again.';
      }
    }).catch(() => {
      const announcement = document.querySelector('.global-status');
      if (announcement) {
        announcement.textContent = 'The upload could not be submitted. Check your connection and try again.';
      }
    });
  });

  document.body.addEventListener('htmx:beforeRequest', (event) => {
    const target = event.detail.target;
    if (target) target.setAttribute('aria-busy', 'true');
  });

  document.body.addEventListener('htmx:afterRequest', (event) => {
    const target = event.detail.target;
    if (target) target.setAttribute('aria-busy', 'false');
  });

  document.body.addEventListener('htmx:beforeSwap', (event) => {
    const status = event.detail.xhr?.status;
    const contentType = event.detail.xhr?.getResponseHeader('content-type') || '';
    if ([409, 422].includes(status) && contentType.includes('text/html')) {
      event.detail.shouldSwap = true;
      event.detail.isError = false;
    }
  });

  document.body.addEventListener('htmx:afterSwap', (event) => {
    if (event.detail.target?.id !== 'policy-results') return;
    const summary = event.detail.target.querySelector('.result-summary p');
    if (summary) {
      const announcement = document.querySelector('.global-status');
      if (announcement) announcement.textContent = summary.textContent.trim();
    }
  });

  document.body.addEventListener('click', (event) => {
    const addButton = event.target.closest('[data-add-vehicle]');
    if (addButton) {
      const form = addButton.closest('[data-vehicle-editor]');
      const template = form?.querySelector('[data-vehicle-template]');
      const rows = form?.querySelector('[data-vehicle-rows]');
      if (!template || !rows) return;
      const indexes = [...form.querySelectorAll('input[name^="vehicles."]')]
        .map((input) => Number(input.name.split('.')[1]))
        .filter(Number.isFinite);
      const index = indexes.length ? Math.max(...indexes) + 1 : 0;
      const fragment = template.content.cloneNode(true);
      fragment.querySelectorAll('[data-field]').forEach((input) => {
        input.name = `vehicles.${index}.${input.dataset.field}`;
        input.removeAttribute('data-field');
      });
      rows.append(fragment);
      rows.lastElementChild?.querySelector('input')?.focus();
      return;
    }
    const removeButton = event.target.closest('[data-remove-vehicle]');
    if (removeButton) {
      removeButton.closest('[data-vehicle-row]')?.remove();
      return;
    }
    const addDriver = event.target.closest('[data-add-driver]');
    if (addDriver) {
      const form = addDriver.closest('[data-driver-editor]');
      const template = form?.querySelector('[data-driver-template]');
      const rows = form?.querySelector('[data-driver-rows]');
      if (!template || !rows) return;
      const indexes = [...form.querySelectorAll('input[name^="drivers."]')]
        .map((input) => Number(input.name.split('.')[1]))
        .filter(Number.isFinite);
      const index = indexes.length ? Math.max(...indexes) + 1 : 0;
      const fragment = template.content.cloneNode(true);
      fragment.querySelectorAll('[data-field]').forEach((input) => {
        input.name = `drivers.${index}.${input.dataset.field}`;
        input.removeAttribute('data-field');
      });
      rows.append(fragment);
      rows.lastElementChild?.querySelector('input')?.focus();
      return;
    }
    const removeDriver = event.target.closest('[data-remove-driver]');
    if (removeDriver) {
      removeDriver.closest('[data-driver-row]')?.remove();
      return;
    }
    const addCoverage = event.target.closest('[data-add-coverage]');
    if (addCoverage) {
      const form = addCoverage.closest('[data-coverage-editor]');
      const template = form?.querySelector('[data-coverage-template]');
      const rows = form?.querySelector('[data-coverage-rows]');
      if (!template || !rows) return;
      const indexes = [...form.querySelectorAll('[name^="coverages."]')]
        .map((input) => Number(input.name.split('.')[1]))
        .filter(Number.isFinite);
      const index = indexes.length ? Math.max(...indexes) + 1 : 0;
      const fragment = template.content.cloneNode(true);
      fragment.querySelectorAll('[data-field]').forEach((input) => {
        input.name = `coverages.${index}.${input.dataset.field}`;
        input.removeAttribute('data-field');
      });
      rows.append(fragment);
      rows.lastElementChild?.querySelector('select, input')?.focus();
      return;
    }
    const removeCoverage = event.target.closest('[data-remove-coverage]');
    if (removeCoverage) {
      removeCoverage.closest('[data-coverage-row]')?.remove();
      return;
    }
    const addInterest = event.target.closest('[data-add-interest]');
    if (addInterest) {
      const form = addInterest.closest('[data-interest-editor]');
      const template = form?.querySelector('[data-interest-template]');
      const rows = form?.querySelector('[data-interest-rows]');
      if (!template || !rows) return;
      const indexes = [...form.querySelectorAll('[name^="interests."]')]
        .map((input) => Number(input.name.split('.')[1]))
        .filter(Number.isFinite);
      const index = indexes.length ? Math.max(...indexes) + 1 : 0;
      const fragment = template.content.cloneNode(true);
      fragment.querySelectorAll('[data-field]').forEach((input) => {
        input.name = `interests.${index}.${input.dataset.field}`;
        input.removeAttribute('data-field');
      });
      rows.append(fragment);
      rows.lastElementChild?.querySelector('input, select')?.focus();
      return;
    }
    const removeInterest = event.target.closest('[data-remove-interest]');
    if (removeInterest) removeInterest.closest('[data-interest-row]')?.remove();
  });

  document.body.addEventListener('htmx:responseError', () => {
    const announcement = document.querySelector('.global-status');
    if (announcement) announcement.textContent = 'The page could not be refreshed. Your search options are unchanged.';
  });

  const serializeForm = (form) => {
    const data = new FormData(form);
    const parts = [];
    for (const [key, value] of data.entries()) {
      if (key === '_csrf' || key === 'idempotency_key') continue;
      parts.push(`${key}=${String(value)}`);
    }
    parts.sort();
    return parts.join('&');
  };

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

  let draftAutosaveTimer = null;
  const scheduleReviewDraftAutosave = (form) => {
    if (!(form instanceof HTMLFormElement) || !form.hasAttribute('data-review-draft-autosave')) {
      return;
    }
    if (typeof htmx === 'undefined') return;
    const action = form.dataset.reviewDraftAction;
    if (!action) return;
    if (draftAutosaveTimer) window.clearTimeout(draftAutosaveTimer);
    draftAutosaveTimer = window.setTimeout(() => {
      if (!isDirtyLeaveForm(form)) return;
      htmx.ajax('POST', action, {
        source: form,
        target: '#process-policies-review',
        swap: 'outerHTML',
        values: form,
      });
    }, 700);
  };

  document.body.addEventListener('input', (event) => {
    const form = event.target?.closest?.('form[data-review-draft-autosave]');
    if (form) scheduleReviewDraftAutosave(form);
  });
  document.body.addEventListener('change', (event) => {
    const form = event.target?.closest?.('form[data-review-draft-autosave]');
    if (form) scheduleReviewDraftAutosave(form);
  });
  document.body.addEventListener('focusout', (event) => {
    const form = event.target?.closest?.('form[data-review-draft-autosave]');
    if (!(form instanceof HTMLFormElement)) return;
    if (!isDirtyLeaveForm(form)) return;
    if (draftAutosaveTimer) window.clearTimeout(draftAutosaveTimer);
    draftAutosaveTimer = null;
    if (typeof htmx === 'undefined') return;
    const action = form.dataset.reviewDraftAction;
    if (!action) return;
    htmx.ajax('POST', action, {
      source: form,
      target: '#process-policies-review',
      swap: 'outerHTML',
      values: form,
    });
  }, true);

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
    if (form.hasAttribute('data-dirty-leave')) {
      form.dataset.dirty = '0';
      form.dataset.dirtyBaseline = serializeForm(form);
      return;
    }
    if (!form.hasAttribute('data-dirty-leave-guard')) return;
    if (!anyDirtyLeave()) return;
    const confirmed = window.confirm(dirtyLeaveMessage());
    if (!confirmed) {
      event.preventDefault();
      return;
    }
    dirtyLeaveForms().forEach((dirtyForm) => {
      dirtyForm.dataset.dirty = '0';
    });
  });
})();
