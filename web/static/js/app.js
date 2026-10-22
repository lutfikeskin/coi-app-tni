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
  const clearCoiPreview = () => document.querySelector('[data-coi-preview-content]')?.remove();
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
    form.elements.idempotency_key.value = crypto.randomUUID();
    clearCoiPreview();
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
      window.TNIAnnounce?.error(csrfErrorMessage(ctx)
        || 'The request could not be completed. Your edits remain on this page.');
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
      form.elements.idempotency_key.value = crypto.randomUUID();
      htmx.trigger(form, 'change');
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
    announceGlobalError(scoped?.getAttribute('data-error-message') ||
      'The request could not be completed. Your edits and selections remain on this page.');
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
      } else {
        el.value = el.defaultValue;
      }
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
    });
  });

  // Forms marked data-confirm ask first (deny a user, delete a skill). Capture
  // phase, so declining stops HTMX before it builds a request, and a native
  // post never leaves the page.
  document.addEventListener('submit', (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement) || !form.dataset.confirm) return;
    if (!window.confirm(form.dataset.confirm)) {
      event.preventDefault();
      event.stopImmediatePropagation();
    }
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
    if (trigger instanceof HTMLElement) trigger.focus();
  };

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
