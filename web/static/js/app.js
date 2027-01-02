(() => {
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content;
  const coiFormState = (form) => {
    if (!(form instanceof HTMLFormElement)) return '';
    const params = new URLSearchParams();
    for (const el of form.elements) {
      if (!el.name || el.disabled) continue;
      if (el.name === 'idempotency_key' || el.name === '_csrf') continue;
      const type = (el.type || '').toLowerCase();
      if ((type === 'checkbox' || type === 'radio') && !el.checked) continue;
      params.append(el.name, el.value ?? '');
    }
    return params.toString();
  };
  // randomUUID is unavailable on development hosts served over HTTP.
  const coiRequestKey = () => Array.from(crypto.getRandomValues(new Uint8Array(18)),
    (b) => b.toString(16).padStart(2, '0')).join('');
  const clearCoiPreview = () => document.querySelector('[data-coi-preview-content]')?.remove();
  const requestErrorMessage = 'The request could not be completed. Your edits remain on this page.';
  // A rejected security token only recovers with the token a fresh page load carries.
  const csrfErrorMessage = (ctx) => {
    if (ctx.response?.status !== 403) return null;
    try {
      const body = JSON.parse(ctx.text);
      if (String(body?.error_code).startsWith('csrf.') && body.message) {
        return `${body.message} Reload the page and try again.`;
      }
    } catch {
      // Not JSON; use the generic message.
    }
    return null;
  };

  document.body.addEventListener('input', (event) => {
    const form = event.target.form;
    if (form?.id !== 'create-coi-generate-form') return;
    form.elements.idempotency_key.value = coiRequestKey();
    clearCoiPreview();
    // Reactive controls preview once their new coverage and vehicle fields arrive.
    // A second change timer on blur can otherwise race the native download.
    if (!event.target.hasAttribute('hx-post')) htmx.trigger(form, 'coi-preview');
  });

  document.addEventListener('htmx:config:request', (event) => {
    const headers = event.detail.ctx.request.headers;
    // HTMX 4.0.0 history requests supply a replacement headers object.
    // Keep browser/session negotiation and CSRF consistent on that path.
    headers['HX-Request'] = 'true';
    headers['HX-Current-URL'] = location.href;
    headers.Accept = 'text/html';
    if (csrfToken) headers['X-CSRF-Token'] = csrfToken;
  });

  document.addEventListener('htmx:before:request', (event) => {
    const target = event.detail.ctx.target;
    if (target) target.setAttribute('aria-busy', 'true');
    const form = event.detail.ctx.sourceElement;
    if (form?.id === 'create-coi-generate-form') {
      event.detail.ctx.coiFormState = coiFormState(form);
    } else if (target?.id === 'create-coi-workspace') {
      target.inert = true;
      const previewForm = document.getElementById('create-coi-generate-form');
      if (previewForm) htmx.trigger(previewForm, 'htmx:abort');
    }
  });

  document.addEventListener('htmx:finally:request', (event) => {
    const target = event.detail.ctx.target;
    if (target) target.setAttribute('aria-busy', 'false');
    if (target?.id === 'create-coi-workspace') target.inert = false;
  });

  // Reject non-HTML bodies before status handling can opt a validation response in.
  document.addEventListener('htmx:after:request', (event) => {
    const ctx = event.detail.ctx;
    const status = ctx.response?.status;
    if (ctx.text && !ctx.response.headers.get('content-type')?.includes('text/html')) {
      ctx.responseRejected = true;
      event.preventDefault();
      window.TNIAnnounce?.error(csrfErrorMessage(ctx) || requestErrorMessage);
    } else if (status >= 400 && !(ctx.sourceElement?.hasAttribute(`hx-status:${status}`)
        && [409, 422].includes(status))) {
      // Suppress every swap, including out-of-band content and URL changes.
      // Authentication redirects are handled by HTMX's HX-Redirect header.
      if (status !== 401) event.preventDefault();
      if (status !== 401) announceRequestError(event);
    }
  });

  document.addEventListener('htmx:before:swap', (event) => {
    const ctx = event.detail.ctx;
    const form = ctx.sourceElement;
    if (form?.id === 'create-coi-generate-form'
        && (!form.isConnected || ctx.coiFormState !== coiFormState(form))) {
      event.preventDefault();
    }
  });

  document.addEventListener('htmx:after:swap', (event) => {
    // Advance sibling forms only from the version this successful save used.
    const section = document.getElementById(event.detail.ctx.target?.id);
    if (['create-coi-coverage-section', 'create-coi-operations-section'].includes(section?.id)) {
      clearCoiPreview();
      const form = document.getElementById('create-coi-generate-form');
      form.elements.idempotency_key.value = coiRequestKey();
      htmx.trigger(form, 'coi-preview');
    }
    const previousVersion = event.detail.ctx.request?.body?.get('version');
    const nextVersion = section?.querySelector('input[name="version"]')?.value;
    if (section?.closest('.policy-grid') && event.detail.ctx.response?.status === 200
        && event.detail.ctx.request?.method === 'POST' && previousVersion && nextVersion) {
      section.closest('.policy-grid').querySelectorAll('form input[name="version"]').forEach((input) => {
        if (input.value === String(previousVersion)) input.value = nextVersion;
      });
    }
    if (event.detail.ctx.target?.id !== 'policy-results') return;
    // Result counts already live in #policy-results (aria-live). Clear any
    // prior search-error announcement so it does not linger as a duplicate line.
    const announcement = document.querySelector('.global-status');
    if (announcement && announcement.dataset.statusSource !== 'review-draft-autosave-error') {
      announcement.textContent = '';
      delete announcement.dataset.statusSource;
    }
  });

  // Vehicle rows and their VINs can change without a server round trip.
  // Keep stale selections visible so a deleted vehicle cannot silently rebind.
  document.addEventListener('focusin', (event) => {
    const select = event.target;
    if (!select.matches('select[data-review-vehicle]')) return;
    const selected = select.value;
    const options = new Map();
    select.form.querySelectorAll('[data-vehicle-row]').forEach((row) => {
      const read = (key) => row.querySelector('[name$=".' + key + '"]')?.value.trim() || '';
      const vin = read('vin').toUpperCase();
      if (!vin) return;
      const label = [read('year'), read('make'), read('model'), vin].filter(Boolean).join(' ');
      options.set(vin, options.has(vin) ? null : label);
    });
    select.options.length = 1;
    options.forEach((label, vin) => {
      if (label) select.add(new Option(label, vin));
    });
    if (selected && !options.get(selected)) {
      select.add(new Option(selected + ' (check VIN)', selected));
    }
    select.value = selected;
  });

  // The corpus form saves only on submit. An edit makes shown errors and differences stale.
  document.addEventListener('input', (event) => {
    const form = event.target.closest('#evaluation-corpus-review-form');
    form?.querySelectorAll('#corpus-feedback, #corpus-comparison').forEach((pane) => pane.replaceChildren());
  });
  document.addEventListener('htmx:after:request', (event) => {
    const ctx = event.detail.ctx;
    if (ctx.sourceElement?.id === 'evaluation-corpus-review-form' &&
        ctx.response?.status === 204 && ctx.response.headers.has('HX-Redirect')) {
      window.TNIDirtyLeave.markSaved(ctx.sourceElement);
    }
  });

  const addEditorRow = ({
    addButton,
    editorSelector,
    templateSelector,
    rowsSelector,
    fieldPrefix,
    idPrefix,
    focusSelector,
    removeSelector,
    removeLabel,
  }) => {
    const editor = addButton.closest(editorSelector);
    const template = editor?.querySelector(templateSelector);
    const rows = editor?.querySelector(rowsSelector);
    if (!template || !rows) return;
    const indexes = [...editor.querySelectorAll(`[name^="${fieldPrefix}."]`)]
      .map((input) => Number(input.name.split('.')[1]))
      .filter(Number.isFinite);
    const index = indexes.length ? Math.max(...indexes) + 1 : 0;
    const fragment = template.content.cloneNode(true);
    const newRow = fragment.firstElementChild;
    if (newRow instanceof HTMLElement) {
      newRow.dataset.newRow = '1';
      const morePanel = newRow.querySelector('[data-row-more-panel]');
      const moreToggle = newRow.querySelector('[data-row-more]');
      if (morePanel instanceof HTMLElement && !morePanel.id) {
        morePanel.id = `${fieldPrefix}-${index}-more`;
      }
      if (moreToggle instanceof HTMLElement && morePanel instanceof HTMLElement && morePanel.id) {
        moreToggle.setAttribute('aria-controls', morePanel.id);
      }
      const removeBtn = newRow.querySelector(removeSelector);
      if (
        removeBtn instanceof HTMLElement
        && !removeBtn.hasAttribute('aria-label')
        && !removeBtn.querySelector('.visually-hidden')
      ) {
        const sr = document.createElement('span');
        sr.className = 'visually-hidden';
        sr.textContent = ` ${removeLabel} ${index + 1}`;
        removeBtn.append(sr);
      }
    }
    fragment.querySelectorAll('[data-field]').forEach((control) => {
      const field = control.dataset.field;
      control.name = `${fieldPrefix}.${index}.${field}`;
      control.removeAttribute('data-field');
      if (!control.id) {
        const controlId = `${idPrefix}-${index}-${field}`;
        control.id = controlId;
        const label = control.closest('.review-field')?.querySelector('label')
          || control.closest('label');
        if (label instanceof HTMLLabelElement && !label.htmlFor) {
          label.htmlFor = controlId;
        }
      }
    });
    rows.append(fragment);
    rows.closest('[data-review-draft-autosave]')?.dispatchEvent(new Event('input', { bubbles: true }));
    rows.lastElementChild?.querySelector(focusSelector)?.focus();
  };

  const removeEditorRow = ({ removeButton, rowSelector, editorSelector, removeSelector, addSelector }) => {
    const row = removeButton.closest(rowSelector);
    const editor = removeButton.closest(editorSelector);
    if (!row) return;
    const siblingRows = editor ? [...editor.querySelectorAll(rowSelector)] : [];
    const idx = siblingRows.indexOf(row);
    const nextRow = siblingRows[idx + 1] || siblingRows[idx - 1] || null;
    row.remove();
    if (editor?.closest('#evaluation-corpus-review-form, [data-review-draft-autosave]')) {
      editor.dispatchEvent(new Event('input', { bubbles: true }));
    }
    const target = nextRow?.querySelector(removeSelector)
      || nextRow?.querySelector('input, select, textarea, button')
      || editor?.querySelector(addSelector);
    if (target instanceof HTMLElement) target.focus();
  };

  document.body.addEventListener('click', (event) => {
    const addVehicle = event.target.closest('[data-add-vehicle]');
    if (addVehicle) {
      addEditorRow({
        addButton: addVehicle,
        editorSelector: '[data-vehicle-editor]',
        templateSelector: '[data-vehicle-template]',
        rowsSelector: '[data-vehicle-rows]',
        fieldPrefix: 'vehicles',
        idPrefix: 'vehicle',
        focusSelector: 'input',
        removeSelector: '[data-remove-vehicle]',
        removeLabel: 'vehicle',
      });
      return;
    }
    const removeVehicle = event.target.closest('[data-remove-vehicle]');
    if (removeVehicle) {
      removeEditorRow({
        removeButton: removeVehicle,
        rowSelector: '[data-vehicle-row]',
        editorSelector: '[data-vehicle-editor]',
        removeSelector: '[data-remove-vehicle]',
        addSelector: '[data-add-vehicle]',
      });
      return;
    }
    const addDriver = event.target.closest('[data-add-driver]');
    if (addDriver) {
      addEditorRow({
        addButton: addDriver,
        editorSelector: '[data-driver-editor]',
        templateSelector: '[data-driver-template]',
        rowsSelector: '[data-driver-rows]',
        fieldPrefix: 'drivers',
        idPrefix: 'driver',
        focusSelector: 'input',
        removeSelector: '[data-remove-driver]',
        removeLabel: 'driver',
      });
      return;
    }
    const removeDriver = event.target.closest('[data-remove-driver]');
    if (removeDriver) {
      removeEditorRow({
        removeButton: removeDriver,
        rowSelector: '[data-driver-row]',
        editorSelector: '[data-driver-editor]',
        removeSelector: '[data-remove-driver]',
        addSelector: '[data-add-driver]',
      });
      return;
    }
    const copyCoverage = event.target.closest('[data-copy-coverage]');
    const addCoverage = event.target.closest('[data-add-coverage]') || copyCoverage;
    if (addCoverage) {
      addEditorRow({
        addButton: addCoverage,
        editorSelector: '[data-coverage-editor]',
        templateSelector: '[data-coverage-template]',
        rowsSelector: '[data-coverage-rows]',
        fieldPrefix: 'coverages',
        idPrefix: 'coverage',
        focusSelector: 'select, input',
        removeSelector: '[data-remove-coverage]',
        removeLabel: 'coverage',
      });
      if (copyCoverage) {
        const source = copyCoverage.closest('[data-coverage-row]');
        const added = copyCoverage.closest('[data-coverage-editor]').querySelector('[data-coverage-rows]').lastElementChild;
        added.querySelectorAll('[name]').forEach((input) => {
          const key = input.name.split('.').pop();
          if (key !== 'vehicle_vin') input.value = source.querySelector('[name$=".' + key + '"]').value;
        });
        const vehicle = added.querySelector('[data-review-vehicle]');
        vehicle.focus();
        vehicle.dispatchEvent(new Event('input', { bubbles: true }));
      }
      return;
    }
    const removeCoverage = event.target.closest('[data-remove-coverage]');
    if (removeCoverage) {
      removeEditorRow({
        removeButton: removeCoverage,
        rowSelector: '[data-coverage-row]',
        editorSelector: '[data-coverage-editor]',
        removeSelector: '[data-remove-coverage]',
        addSelector: '[data-add-coverage]',
      });
      return;
    }
    const addClass = event.target.closest('[data-add-classification]');
    const removeClass = event.target.closest('[data-remove-classification]');
    if (addClass || removeClass) {
      const options = {
        editorSelector: '[data-classifications]',
        removeSelector: '[data-remove-classification]',
      };
      if (addClass) {
        addEditorRow({
          ...options, addButton: addClass, templateSelector: '[data-classification-template]',
          rowsSelector: '[data-classification-rows]', fieldPrefix: 'gl_classes',
          idPrefix: 'gl-class', focusSelector: 'input', removeLabel: 'classification',
        });
      } else {
        removeEditorRow({
          ...options, removeButton: removeClass, rowSelector: '[data-classification-row]',
          addSelector: '[data-add-classification]',
        });
      }
      return;
    }
    const addInterest = event.target.closest('[data-add-interest]');
    if (addInterest) {
      addEditorRow({
        addButton: addInterest,
        editorSelector: '[data-interest-editor]',
        templateSelector: '[data-interest-template]',
        rowsSelector: '[data-interest-rows]',
        fieldPrefix: 'interests',
        idPrefix: 'interest',
        focusSelector: 'input, select',
        removeSelector: '[data-remove-interest]',
        removeLabel: 'interest',
      });
      return;
    }
    const removeInterest = event.target.closest('[data-remove-interest]');
    if (removeInterest) {
      removeEditorRow({
        removeButton: removeInterest,
        rowSelector: '[data-interest-row]',
        editorSelector: '[data-interest-editor]',
        removeSelector: '[data-remove-interest]',
        addSelector: '[data-add-interest]',
      });
    }
  });

  // Once the user enters a value into a newly cloned row, promote it so
  // autosave includes and persists it normally.
  const promoteNewRowIfPopulated = (event) => {
    const target = event.target;
    if (!(target instanceof HTMLElement)) return;
    const row = target.closest('[data-new-row]');
    if (!row) return;
    const controls = row.querySelectorAll('input, select, textarea');
    const hasValue = [...controls].some((el) => {
      if (el instanceof HTMLInputElement && (el.type === 'checkbox' || el.type === 'radio')) {
        return el.checked;
      }
      return String(el.value || '').trim() !== '';
    });
    if (hasValue) delete row.dataset.newRow;
  };
  document.body.addEventListener('input', promoteNewRowIfPopulated);
  document.body.addEventListener('change', promoteNewRowIfPopulated);

  // Range sliders that mirror their value into a sibling <output> (CSP forbids
  // inline oninput handlers).
  document.body.addEventListener('input', (event) => {
    const slider = event.target;
    if (!(slider instanceof HTMLInputElement) || !slider.hasAttribute('data-slider-output')) return;
    const output = slider.parentElement?.querySelector('output');
    if (output) output.value = slider.value;
  });

  // Wave 3: hard failures announce in the assertive errors region, leaving
  // the polite status region for transient/background updates (autosave,
  // upload progress). The old statusSource handoff is obsolete.
  // Shared announcers for sibling modules (upload.js loads earlier and
  // falls back locally when this file has not executed).
  window.TNIAnnounce = {
    error(message) {
      const errors = document.querySelector('.global-errors');
      if (errors) errors.textContent = message;
      else {
        const fallback = document.querySelector('.global-status');
        if (fallback) fallback.textContent = message;
      }
    },
    clearError() {
      const errors = document.querySelector('.global-errors');
      if (errors) errors.textContent = '';
    },
    status(message) {
      const status = document.querySelector('.global-status');
      if (status) status.textContent = message;
    },
  };

  const announceGlobalError = (message) => window.TNIAnnounce.error(message);

  document.addEventListener('htmx:finally:request', (event) => {
    const response = event.detail?.ctx?.response;
    if (event.detail?.ctx?.responseRejected) return;
    if (!response || response.status < 200 || response.status >= 300) return;
    const path = event.detail?.ctx?.request.action || '';
    if (String(path).includes('/review/draft')) return;
    const elt = event.detail?.ctx?.sourceElement;
    const target = event.detail?.ctx?.target;
    if (elt instanceof Element && elt.closest('form[data-review-draft-autosave]')) {
      return;
    }
    if (target instanceof Element && (
      target.id === 'process-policies-review-form'
      || target.closest('form[data-review-draft-autosave]')
    )) {
      return;
    }
    window.TNIAnnounce.clearError();
  });

  const announceRequestError = (event) => {
    const ctx = event.detail?.ctx;
    const status = ctx?.response?.status;
    // HTMX follows the server's session-expiry redirect itself.
    if (status === 401 || ctx?.request.signal?.aborted) return;
    const elt = ctx?.sourceElement;
    if (elt instanceof Element && elt.closest('form[data-review-draft-autosave]')) return;
    if ([409, 422].includes(status) && elt?.hasAttribute(`hx-status:${status}`)
        && ctx.response.headers.get('content-type')?.includes('text/html')) return;
    const scoped = elt instanceof Element && elt.closest('[data-error-message]');
    announceGlobalError(scoped?.getAttribute('data-error-message') || requestErrorMessage);
  };
  document.addEventListener('htmx:response:error', announceRequestError);
  document.addEventListener('htmx:error', announceRequestError);

  document.body.addEventListener('input', (event) => {
    if (!event.target?.hasAttribute?.('data-coi-description-input')) return;
    const form = event.target.closest('form');
    const dirtyField = form?.querySelector('[data-coi-description-dirty]');
    if (dirtyField) dirtyField.value = '1';
  });

  // Create COI: after generate, trigger the authorized artifact download once.
  const downloadGeneratedArtifact = () => {
    const autoDownload = document.querySelector('[data-coi-auto-download]');
    if (autoDownload instanceof HTMLAnchorElement) {
      autoDownload.click();
      autoDownload.remove();
      try {
        const url = new URL(window.location.href);
        if (url.searchParams.has('download')) {
          url.searchParams.delete('download');
          window.history.replaceState(history.state, '', url.pathname + url.search + url.hash);
        }
      } catch (_err) {
        /* ignore malformed location */
      }
    }
  };
  downloadGeneratedArtifact();
  document.addEventListener('htmx:after:swap', downloadGeneratedArtifact);

  // Create COI section reset: restore fields under the nearest reset root.
  document.body.addEventListener('click', (event) => {
    const button = event.target?.closest?.('[data-coi-reset-section]');
    if (!button) return;
    event.preventDefault();
    const root = button.closest('[data-coi-reset-root]');
    if (!root) return;
    root.querySelectorAll('input, textarea, select').forEach((el) => {
      if (el instanceof HTMLInputElement && (el.type === 'checkbox' || el.type === 'radio')) {
        el.checked = el.defaultChecked;
      } else if (el instanceof HTMLSelectElement) {
        Array.from(el.options).forEach((option) => {
          option.selected = option.defaultSelected;
        });
      } else {
        el.value = el.defaultValue;
      }
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
    });
  });

  // Shared accessible confirmation modal (alertdialog) replacing blocking
  // window.confirm() for async actions (data-confirm forms, section discard,
  // assistant session deletion).
  let pendingConfirmResolve = null;
  window.TNIConfirm = ({
    title = 'Confirm action',
    message = 'Are you sure you want to continue?',
    confirmLabel = 'Confirm',
    cancelLabel = 'Cancel',
    danger = false,
  } = {}) => {
    const dialog = document.getElementById('app-confirm-dialog');
    if (!(dialog instanceof HTMLDialogElement) || typeof dialog.showModal !== 'function') {
      return Promise.resolve(window.confirm(message));
    }
    if (dialog.open) {
      dialog.close('cancel');
    }
    const titleEl = dialog.querySelector('#app-confirm-title');
    const msgEl = dialog.querySelector('#app-confirm-message');
    const cancelBtn = dialog.querySelector('[data-confirm-cancel]');
    const acceptBtn = dialog.querySelector('[data-confirm-accept]');
    if (titleEl) titleEl.textContent = title;
    if (msgEl) msgEl.textContent = message;
    if (cancelBtn) cancelBtn.textContent = cancelLabel;
    if (acceptBtn) {
      acceptBtn.textContent = confirmLabel;
      acceptBtn.classList.toggle('is-danger', Boolean(danger));
    }
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    dialog.returnValue = '';
    return new Promise((resolve) => {
      if (pendingConfirmResolve) {
        pendingConfirmResolve(false);
        pendingConfirmResolve = null;
      }
      pendingConfirmResolve = resolve;
      const finish = () => {
        const confirmed = dialog.returnValue === 'confirm';
        dialog.returnValue = '';
        const done = pendingConfirmResolve;
        pendingConfirmResolve = null;
        if (done) done(confirmed);
        if (!confirmed && opener && opener.isConnected && document.activeElement === document.body) {
          opener.focus({ preventScroll: true });
        }
      };
      dialog.addEventListener('close', finish, { once: true });
      dialog.showModal();
    });
  };

  // Native <dialog> progressive enhancement: browsers without Invoker Commands
  // (command/commandfor) use data-dialog-open / data-dialog-close, and browsers
  // without closedby="any" get pointerdown+pointerup backdrop light-dismiss.
  const supportsCommandFor = () =>
    typeof HTMLButtonElement !== 'undefined' && 'commandForElement' in HTMLButtonElement.prototype;
  const supportsClosedBy = () =>
    typeof HTMLDialogElement !== 'undefined' && 'closedBy' in HTMLDialogElement.prototype;
  const dialogOpeners = new WeakMap();

  document.body.addEventListener('click', (event) => {
    const openTrigger = event.target?.closest?.('[data-dialog-open]');
    if (openTrigger instanceof HTMLElement) {
      const dialog = document.getElementById(openTrigger.getAttribute('data-dialog-open') || '');
      if (dialog instanceof HTMLDialogElement) {
        dialogOpeners.set(dialog, openTrigger);
        if (!supportsCommandFor() || openTrigger.getAttribute('command') !== 'show-modal') {
          event.preventDefault();
          if (!dialog.open) dialog.showModal();
        }
      }
      return;
    }
    const closeTrigger = event.target?.closest?.('[data-dialog-close]');
    if (closeTrigger instanceof HTMLElement) {
      const dialog = document.getElementById(closeTrigger.getAttribute('data-dialog-close') || '')
        || closeTrigger.closest('dialog');
      if (dialog instanceof HTMLDialogElement) {
        if (!supportsCommandFor() || closeTrigger.getAttribute('command') !== 'close') {
          event.preventDefault();
          if (dialog.open) dialog.close();
        }
      }
    }
  });

  document.addEventListener('close', (event) => {
    const dialog = event.target;
    if (!(dialog instanceof HTMLDialogElement)) return;
    const opener = dialogOpeners.get(dialog);
    if (!opener) return;
    queueMicrotask(() => {
      if (opener.isConnected && (!document.activeElement || document.activeElement === document.body)) {
        opener.focus({ preventScroll: true });
      }
    });
  }, true);

  let dialogBackdropDown = null;
  const pointOutsideRect = (rect, x, y) =>
    x < rect.left || x > rect.right || y < rect.top || y > rect.bottom;

  document.addEventListener('pointerdown', (event) => {
    if (supportsClosedBy()) return;
    const dialog = event.target;
    if (!(dialog instanceof HTMLDialogElement) || !dialog.open) return;
    if (dialog.getAttribute('closedby') !== 'any') return;
    if (pointOutsideRect(dialog.getBoundingClientRect(), event.clientX, event.clientY)) {
      dialogBackdropDown = dialog;
    } else {
      dialogBackdropDown = null;
    }
  });

  document.addEventListener('pointerup', (event) => {
    if (supportsClosedBy() || !dialogBackdropDown) return;
    const dialog = dialogBackdropDown;
    dialogBackdropDown = null;
    if (event.target !== dialog || !dialog.open) return;
    if (pointOutsideRect(dialog.getBoundingClientRect(), event.clientX, event.clientY)) {
      dialog.close();
    }
  });

  // Forms marked data-confirm ask first via #app-confirm-dialog (deny a user,
  // delete a skill). Capture phase stops HTMX / native submission until
  // confirmed, then resubmits once with confirmBypass set.
  document.addEventListener('submit', (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement) || !form.dataset.confirm) return;
    if (form.dataset.confirmBypass === '1') {
      delete form.dataset.confirmBypass;
      return;
    }
    event.preventDefault();
    event.stopImmediatePropagation();
    const submitter = event.submitter instanceof HTMLElement ? event.submitter : null;
    const label = submitter?.textContent?.trim() || 'Confirm';
    window.TNIConfirm({
      title: form.dataset.confirmTitle || label,
      message: form.dataset.confirm,
      confirmLabel: form.dataset.confirmLabel || label,
      danger: true,
    }).then((confirmed) => {
      if (!confirmed || !form.isConnected) return;
      form.dataset.confirmBypass = '1';
      if (submitter && submitter.isConnected && submitter.form === form) {
        form.requestSubmit(submitter);
      } else {
        form.requestSubmit();
      }
    });
  }, true);

  // Rows with more detail (audit events, skills): the row's toggle button
  // shows the panel its aria-controls names. A click elsewhere on the row does
  // the same, except on links and controls or when it ends a text selection.
  document.addEventListener('click', (event) => {
    const target = event.target;
    if (!(target instanceof Element)) return;
    let toggle = target.closest('[data-row-toggle]');
    if (!toggle) {
      const row = target.closest('[data-toggle-row]');
      if (!row || target.closest('a, button, input, select, textarea, label')) return;
      if (window.getSelection()?.toString()) return;
      toggle = row.querySelector('[data-row-toggle]');
    }
    const panel = toggle && document.getElementById(toggle.getAttribute('aria-controls'));
    if (!panel) return;
    const open = panel.hidden;
    panel.hidden = !open;
    toggle.setAttribute('aria-expanded', String(open));
    toggle.closest('[data-toggle-row]')?.classList.toggle('is-open', open);
  });

  // Dirty-guard for cross-form navigation. Implementations live in
  // dirty-leave.js (window.TNIDirtyLeave) and form-serialize.js; fall back to
  // allowing the submit if those assets failed to load.
  document.body.addEventListener('submit', (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    const guards = window.TNIDirtyLeave || {};
    if (form.hasAttribute('data-dirty-leave')) return;
    if (!form.hasAttribute('data-dirty-leave-guard')) return;
    const anyDirtyLeave = guards.anyDirtyLeave || (() => false);
    const dirtyLeaveMessage =
      guards.dirtyLeaveMessage || (() => 'You have unsaved changes. Leave without saving?');
    if (!anyDirtyLeave()) return;
    const confirmed = window.confirm(dirtyLeaveMessage());
    if (!confirmed) {
      event.preventDefault();
      return;
    }
  });

  // Native popover fallback (Wave 3): browsers without the Popover API ignore
  // popovertarget and would leave [popover] content inline in the layout.
  // Emulate open/close with a class plus Escape handling and focus return.
  // Detection runs per interaction so tests can simulate absence. Modern
  // browsers keep full native behavior (this handler exits early).
  const popoverApiPresent = () =>
    typeof HTMLElement !== 'undefined' && 'showPopover' in HTMLElement.prototype;

  const closeFallbackPopover = (popover, trigger) => {
    popover.classList.remove('popover-fallback-open');
    popover.dispatchEvent(new CustomEvent('app:popover-close'));
    if (trigger instanceof HTMLElement) {
      if (popover.classList.contains('ui-toggletip-popover')) {
        trigger.setAttribute('aria-expanded', 'false');
      }
      trigger.focus();
    }
  };

  // Downgrade popover="hint" to popover="auto" on browsers without hint support
  // so popovertarget still opens toggletips reliably.
  const supportsHintPopover = (() => {
    if (typeof document === 'undefined') return false;
    const probe = document.createElement('div');
    probe.popover = 'hint';
    return probe.popover === 'hint';
  })();

  const upgradeHintPopovers = (root = document) => {
    if (supportsHintPopover) return;
    root.querySelectorAll('[popover="hint"]').forEach((el) => {
      el.setAttribute('popover', 'auto');
    });
  };
  upgradeHintPopovers();
  document.addEventListener('htmx:after:swap', () => upgradeHintPopovers());
  if (!supportsHintPopover) {
    document.addEventListener('beforetoggle', (event) => {
      const target = event.target;
      if (target instanceof HTMLElement && target.getAttribute('popover') === 'hint') {
        target.popover = 'auto';
      }
    }, true);
  }

  const positionToggletip = (popover, trigger) => {
    if (!(popover instanceof HTMLElement) || !(trigger instanceof HTMLElement)) return;
    if (typeof CSS !== 'undefined' && CSS.supports?.('position-area: block-end')) {
      const rect = popover.getBoundingClientRect();
      // If browser anchored it implicitly, keep CSS positioning; otherwise position below trigger.
      if (rect.top !== 0 || rect.left !== 0) return;
    }
    const anchor = trigger.getBoundingClientRect();
    const box = popover.getBoundingClientRect();
    const edge = 12;
    const gap = 6;
    const left = Math.min(Math.max(edge, anchor.left), Math.max(edge, window.innerWidth - box.width - edge));
    const spaceBelow = window.innerHeight - anchor.bottom - gap - edge;
    const top = spaceBelow >= box.height
      ? anchor.bottom + gap
      : Math.max(edge, anchor.top - box.height - gap);
    popover.style.top = `${Math.round(top)}px`;
    popover.style.left = `${Math.round(left)}px`;
  };

  document.addEventListener('toggle', (event) => {
    const popover = event.target;
    if (!(popover instanceof HTMLElement) || !popover.classList.contains('ui-toggletip-popover')) return;
    const trigger = document.querySelector(`[popovertarget="${CSS.escape(popover.id)}"]`);
    const isOpen = event.newState === 'open';
    if (trigger instanceof HTMLElement) {
      trigger.setAttribute('aria-expanded', String(isOpen));
      if (isOpen) {
        popover.style.removeProperty('top');
        popover.style.removeProperty('left');
        positionToggletip(popover, trigger);
      }
    }
  }, true);

  // Interest Invokers fallback for [interestfor] toggletips: hover + keyboard
  // focus open the hint popover, moving pointer onto the tooltip keeps it open
  // (WCAG 1.4.13 Hoverable), and Escape dismisses it.
  const supportsInterestFor = () =>
    typeof HTMLButtonElement !== 'undefined' && 'interestForElement' in HTMLButtonElement.prototype;
  const interestTimers = new WeakMap();
  const clearInterestTimer = (el) => {
    const id = interestTimers.get(el);
    if (id) {
      clearTimeout(id);
      interestTimers.delete(el);
    }
  };
  const showInterestTip = (trigger) => {
    if (!popoverApiPresent() || supportsInterestFor()) return;
    const tip = document.getElementById(trigger.getAttribute('interestfor') || '');
    if (!(tip instanceof HTMLElement) || !tip.hasAttribute('popover')) return;
    clearInterestTimer(tip);
    if (tip.matches(':popover-open')) return;
    interestTimers.set(tip, setTimeout(() => {
      try {
        tip.showPopover({ source: trigger });
      } catch {
        try { tip.showPopover(); } catch { /* ignore */ }
      }
      positionToggletip(tip, trigger);
    }, 150));
  };
  const scheduleHideInterestTip = (tip, trigger) => {
    if (!popoverApiPresent() || supportsInterestFor()) return;
    if (!(tip instanceof HTMLElement) || !tip.matches(':popover-open')) return;
    if (tip.dataset.pinnedByClick === '1') return;
    clearInterestTimer(tip);
    interestTimers.set(tip, setTimeout(() => {
      if (trigger?.matches(':hover') || trigger?.matches(':focus-visible') || tip.matches(':hover')) return;
      try { tip.hidePopover(); } catch { /* ignore */ }
    }, 180));
  };

  document.addEventListener('pointerenter', (event) => {
    if (!(event.target instanceof Element)) return;
    const trigger = event.target.closest('[interestfor]');
    if (trigger instanceof HTMLElement) {
      showInterestTip(trigger);
      return;
    }
    const tip = event.target.closest('.ui-toggletip-popover');
    if (tip instanceof HTMLElement) clearInterestTimer(tip);
  }, true);

  document.addEventListener('pointerleave', (event) => {
    if (!(event.target instanceof Element)) return;
    const trigger = event.target.closest('[interestfor]');
    if (trigger instanceof HTMLElement) {
      const tip = document.getElementById(trigger.getAttribute('interestfor') || '');
      if (tip) scheduleHideInterestTip(tip, trigger);
      return;
    }
    const tip = event.target.closest('.ui-toggletip-popover');
    if (tip instanceof HTMLElement) {
      const opener = document.querySelector(`[interestfor="${CSS.escape(tip.id)}"]`);
      scheduleHideInterestTip(tip, opener instanceof HTMLElement ? opener : null);
    }
  }, true);

  document.addEventListener('focusin', (event) => {
    const trigger = event.target instanceof Element ? event.target.closest('[interestfor]') : null;
    if (trigger instanceof HTMLElement) showInterestTip(trigger);
  });

  document.addEventListener('focusout', (event) => {
    const trigger = event.target instanceof Element ? event.target.closest('[interestfor]') : null;
    if (trigger instanceof HTMLElement) {
      const tip = document.getElementById(trigger.getAttribute('interestfor') || '');
      if (tip) scheduleHideInterestTip(tip, trigger);
    }
  });

  document.body.addEventListener('click', (event) => {
    const trigger = event.target?.closest?.('[popovertarget][interestfor]');
    if (!(trigger instanceof HTMLElement)) return;
    const tip = document.getElementById(trigger.getAttribute('popovertarget') || '');
    if (tip instanceof HTMLElement) {
      tip.dataset.pinnedByClick = '1';
      tip.addEventListener('toggle', (e) => {
        if (e.newState === 'closed') delete tip.dataset.pinnedByClick;
      }, { once: true });
    }
  }, true);

  // WCAG 1.4.13 Dismissible: Escape suppresses hovered/focused CSS tooltips
  // (.rail-popover in collapsed rail and .admin-tip-pop on Bitrix status).
  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    document.querySelectorAll('.rail a:hover, .rail summary:hover, .rail button:hover, .rail a:focus-visible, .rail summary:focus-visible, .rail button:focus-visible, .admin-tip-wrap:hover, .admin-tip-wrap:focus-within').forEach((host) => {
      host.classList.add('is-tip-dismissed');
    });
  });

  const clearDismissedTip = (event) => {
    const host = event.target instanceof Element ? event.target.closest('.is-tip-dismissed') : null;
    if (host) host.classList.remove('is-tip-dismissed');
  };
  document.addEventListener('pointerleave', clearDismissedTip, true);
  document.addEventListener('focusout', clearDismissedTip, true);

  document.body.addEventListener('click', (event) => {
    if (popoverApiPresent()) return;
    const hideAction = event.target?.closest?.('[popovertargetaction="hide"]');
    const trigger = event.target?.closest?.('[popovertarget]');
    if (hideAction) {
      const popover = hideAction.closest('[popover]')
        || document.getElementById(hideAction.getAttribute('popovertarget'));
      if (popover?.classList.contains('popover-fallback-open')) {
        const opener = popover.dataset.fallbackTrigger
          ? document.getElementById(popover.dataset.fallbackTrigger)
          : null;
        closeFallbackPopover(popover, opener);
      }
      return;
    }
    if (!trigger || trigger === hideAction) return;
    const popover = document.getElementById(trigger.getAttribute('popovertarget'));
    if (!popover || !popover.hasAttribute('popover')) return;
    event.preventDefault();
    if (!trigger.id) trigger.id = `popover-trigger-${popover.id}`;
    popover.dataset.fallbackTrigger = trigger.id;
    popover.classList.add('popover-fallback-open');
    // Native popovers fire toggle; tell listeners this one opened too.
    popover.dispatchEvent(new CustomEvent('app:popover-open'));
    const focusTarget = popover.querySelector('[data-popover-autofocus]')
      || popover.querySelector('button, [href], input, select, textarea, [tabindex]');
    if (focusTarget instanceof HTMLElement) focusTarget.focus();
  });

  // Wave 4: a checkbox with data-enable-target locks the named control.
  // Use readonly, never disabled — HTMX/form serialization omits disabled
  // fields, and the server already ignores the date unless Removal is on.
  // Dimming is pure CSS via :has() in create-coi.css.
  document.body.addEventListener('change', (event) => {
    const toggle = event.target?.closest?.('[data-enable-target]');
    if (!(toggle instanceof HTMLInputElement)) return;
    const target = document.getElementById(toggle.getAttribute('data-enable-target') || '');
    if (
      !(target instanceof HTMLInputElement)
      && !(target instanceof HTMLTextAreaElement)
    ) return;
    const lock = !toggle.checked;
    target.readOnly = lock;
    target.setAttribute('aria-disabled', lock ? 'true' : 'false');
  });

  document.body.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape' || popoverApiPresent()) return;
    const open = document.querySelector('.popover-fallback-open');
    if (!open) return;
    const trigger = open.dataset.fallbackTrigger
      ? document.getElementById(open.dataset.fallbackTrigger)
      : null;
    closeFallbackPopover(open, trigger);
  });

  // Bitrix cancellations: the apply button counts what it will cancel, the
  // ready rows plus the rows given a reason, as reasons are picked or cleared.
  document.body.addEventListener('change', (event) => {
    const select = event.target;
    if (!(select instanceof HTMLSelectElement) || select.name !== 'row_reason') return;
    const form = select.closest('[data-bitrix-cancel-form]');
    const button = form?.querySelector('[data-cancel-count]');
    if (!button) return;
    const chosen = [...form.querySelectorAll('select[name="row_reason"]')].filter((s) => s.value).length;
    const count = (Number(button.dataset.ready) || 0) + chosen;
    button.textContent = `Cancel ${count} ${count === 1 ? 'policy' : 'policies'}`;
    button.disabled = count === 0;
    button.setAttribute('aria-disabled', count === 0 ? 'true' : 'false');
  });

})();
