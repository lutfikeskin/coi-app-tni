(() => {
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content;

  document.body.addEventListener('htmx:configRequest', (event) => {
    if (csrfToken) event.detail.headers['X-CSRF-Token'] = csrfToken;
  });

  const formatUploadBytes = (bytes) => {
    const n = Number(bytes) || 0;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
    return `${(n / 1024 / 1024).toFixed(1)} MB`;
  };

  const createUploadProgress = (form) => {
    const progress = form?.querySelector?.('#upload-progress') || document.getElementById('upload-progress');
    const button = form?.querySelector?.('button[type="submit"]');
    const fill = progress?.querySelector('[data-upload-progress-fill]');
    const pctEl = progress?.querySelector('[data-upload-progress-pct]');
    const textEl = progress?.querySelector('[data-upload-progress-text]');
    const subEl = progress?.querySelector('[data-upload-progress-sub]');
    const steps = progress ? [...progress.querySelectorAll('[data-upload-step]')] : [];
    let displayPct = 0;
    let targetPct = 0;
    let label = 'Preparing…';
    let detail = '';
    let phase = 'prepare';
    let raf = 0;
    let creepTimer = 0;

    const paint = () => {
      const shown = Math.max(0, Math.min(100, Math.round(displayPct)));
      if (fill) fill.style.width = `${shown}%`;
      if (pctEl) pctEl.textContent = `${shown}%`;
      if (textEl) textEl.textContent = label;
      if (subEl) subEl.textContent = detail;
      if (progress) progress.dataset.phase = phase;
      steps.forEach((step) => {
        const name = step.getAttribute('data-upload-step');
        const active =
          (name === 'upload' && (phase === 'prepare' || phase === 'upload')) ||
          (name === 'process' && phase === 'process') ||
          (name === 'done' && phase === 'done');
        const complete =
          (name === 'upload' && (phase === 'process' || phase === 'done')) ||
          (name === 'process' && phase === 'done');
        step.classList.toggle('is-active', active);
        step.classList.toggle('is-complete', complete);
      });
    };

    const tick = () => {
      const delta = targetPct - displayPct;
      if (Math.abs(delta) < 0.15) displayPct = targetPct;
      else displayPct += delta * 0.18;
      paint();
      if (displayPct !== targetPct) raf = window.requestAnimationFrame(tick);
      else raf = 0;
    };

    const setProgress = (percent, nextLabel, nextDetail, nextPhase) => {
      targetPct = Math.max(displayPct, Math.max(0, Math.min(100, percent)));
      if (nextLabel) label = nextLabel;
      if (nextDetail !== undefined) detail = nextDetail;
      if (nextPhase) phase = nextPhase;
      if (!raf) raf = window.requestAnimationFrame(tick);
      else paint();
    };

    const stopCreep = () => {
      if (creepTimer) {
        window.clearInterval(creepTimer);
        creepTimer = 0;
      }
    };

    const startProcessingCreep = (fileLabel) => {
      stopCreep();
      const floor = Math.max(displayPct, targetPct, 72);
      setProgress(floor, 'Processing on server…', fileLabel, 'process');
      creepTimer = window.setInterval(() => {
        if (targetPct >= 94) {
          stopCreep();
          return;
        }
        setProgress(Math.min(94, targetPct + 0.7), 'Queueing extraction…', fileLabel, 'process');
      }, 220);
    };

    return {
      show() {
        if (progress) progress.hidden = false;
        if (button) {
          button.disabled = true;
          button.setAttribute('aria-busy', 'true');
        }
        form?.setAttribute?.('aria-busy', 'true');
        displayPct = 0;
        targetPct = 0;
        label = 'Preparing…';
        detail = '';
        phase = 'prepare';
        paint();
      },
      hide() {
        stopCreep();
        if (raf) window.cancelAnimationFrame(raf);
        raf = 0;
        if (progress) progress.hidden = true;
        if (button) {
          button.disabled = false;
          button.removeAttribute('aria-busy');
        }
        form?.removeAttribute?.('aria-busy');
      },
      preparing(fileLabel) {
        setProgress(4, 'Preparing upload…', fileLabel, 'prepare');
      },
      uploading(loaded, total, fileLabel) {
        if (total > 0) {
          const mapped = 8 + (loaded / total) * 64; // 8% → 72%
          const transfer = `${formatUploadBytes(loaded)} / ${formatUploadBytes(total)}`;
          setProgress(mapped, 'Uploading documents…', transfer, 'upload');
          return;
        }
        setProgress(Math.max(displayPct, 40), 'Uploading documents…', fileLabel, 'upload');
      },
      uploadFinished(fileLabel) {
        setProgress(Math.max(displayPct, 72), 'Upload complete', fileLabel, 'upload');
        startProcessingCreep(fileLabel);
      },
      complete(fileLabel) {
        stopCreep();
        setProgress(100, 'Queued — opening results…', fileLabel, 'done');
      },
    };
  };

  document.body.addEventListener('submit', (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    if (!form.hasAttribute('data-csrf-multipart') || !csrfToken) return;
    event.preventDefault();
    const isExtraction = form.hasAttribute('data-extraction-loading');
    const progress = isExtraction ? createUploadProgress(form) : null;
    const action = form.getAttribute('action') || window.location.href;
    const method = (form.getAttribute('method') || 'post').toUpperCase();
    const formData = new FormData(form);
    const input = form.querySelector('[data-upload-input]');
    const fileCount = input?.files ? input.files.length : 0;
    const totalBytes = input?.files ? [...input.files].reduce((sum, file) => sum + file.size, 0) : 0;
    const fileLabel = fileCount
      ? `${fileCount} file${fileCount === 1 ? '' : 's'} · ${formatUploadBytes(totalBytes)}`
      : '';
    const xhr = new XMLHttpRequest();
    let uploadEnded = false;
    xhr.open(method, action, true);
    xhr.setRequestHeader('X-CSRF-Token', csrfToken);
    xhr.withCredentials = true;
    if (progress) {
      progress.show();
      progress.preparing(fileLabel);
      xhr.upload.onprogress = (event) => {
        if (!event.lengthComputable) {
          progress.uploading(0, 0, fileLabel);
          return;
        }
        progress.uploading(event.loaded, event.total, fileLabel);
        if (event.loaded >= event.total) {
          uploadEnded = true;
          progress.uploadFinished(fileLabel);
        }
      };
      xhr.upload.onload = () => {
        if (uploadEnded) return;
        uploadEnded = true;
        progress.uploadFinished(fileLabel);
      };
    }
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 400) {
        if (progress) progress.complete('Redirecting to the live queue…');
        const loc = xhr.responseURL || action;
        window.setTimeout(() => window.location.assign(loc), isExtraction ? 450 : 0);
        return;
      }
      progress?.hide();
      const announcement = document.querySelector('.global-status');
      if (announcement) {
        announcement.textContent =
          'The upload was rejected (' + xhr.status + '). Refresh the page and try again.';
      }
    };
    xhr.onerror = () => {
      progress?.hide();
      const announcement = document.querySelector('.global-status');
      if (announcement) {
        announcement.textContent =
          'The upload could not be submitted. Check your connection and try again.';
      }
    };
    xhr.send(formData);
  });

  const describeUploadSelection = (form) => {
    const input = form.querySelector('[data-upload-input]');
    const summary = form.querySelector('[data-upload-summary]');
    const selection = form.querySelector('[data-upload-selection]');
    const list = form.querySelector('[data-upload-list]');
    if (!input || !summary || !selection || !list) return;
    const files = input.files ? [...input.files] : [];
    list.replaceChildren();
    if (!files.length) {
      summary.textContent = '';
      selection.hidden = true;
      return;
    }
    const maxFiles = Number(form.dataset.uploadMaxFiles || '10');
    const maxBytes = Number(form.dataset.uploadMaxBytes || String(25 * 1024 * 1024));
    const warnings = [];
    if (files.length > maxFiles) warnings.push(`Only the first ${maxFiles} files will be accepted.`);
    const oversized = files.filter((f) => f.size > maxBytes);
    if (oversized.length) warnings.push(`${oversized.length} file(s) exceed the size limit.`);
    const nonPdf = files.filter((f) => f.type && f.type !== 'application/pdf' && !f.name.toLowerCase().endsWith('.pdf'));
    if (nonPdf.length) warnings.push(`${nonPdf.length} file(s) are not PDFs.`);
    const base = `${files.length} file${files.length === 1 ? '' : 's'} selected.`;
    summary.textContent = warnings.length ? `${base} ${warnings.join(' ')}` : base;
    files.forEach((file, index) => {
      const item = document.createElement('li');
      const details = document.createElement('span');
      const name = document.createElement('strong');
      const size = document.createElement('small');
      const remove = document.createElement('button');
      name.textContent = file.name;
      size.textContent = `${Math.max(1, Math.round(file.size / 1024)).toLocaleString()} KB`;
      details.append(name, size);
      remove.type = 'button';
      remove.className = 'quiet-button';
      remove.dataset.uploadRemove = String(index);
      remove.setAttribute('aria-label', `Remove ${file.name}`);
      remove.textContent = 'Remove';
      item.append(details, remove);
      list.append(item);
    });
    selection.hidden = false;
  };

  const replaceUploadFiles = (input, files) => {
    const transfer = new DataTransfer();
    files.forEach((file) => transfer.items.add(file));
    input.files = transfer.files;
    const form = input.closest('form[data-upload-form]');
    if (form) describeUploadSelection(form);
  };

  document.body.addEventListener('change', (event) => {
    const input = event.target;
    if (!(input instanceof HTMLInputElement) || !input.hasAttribute('data-upload-input')) return;
    const form = input.closest('form[data-upload-form]');
    if (form) describeUploadSelection(form);
  });

  document.body.addEventListener('change', (event) => {
    const select = event.target;
    if (!(select instanceof HTMLSelectElement) || !select.hasAttribute('data-upload-policy-type')) return;
    const label = select.closest('.process-advanced')?.querySelector('[data-upload-policy-type-label]');
    if (label) label.textContent = select.options[select.selectedIndex]?.text || '';
  });

  document.body.addEventListener('click', (event) => {
    const clear = event.target.closest?.('[data-upload-clear]');
    const remove = event.target.closest?.('[data-upload-remove]');
    if (!clear && !remove) return;
    const form = event.target.closest('form[data-upload-form]');
    const input = form?.querySelector('[data-upload-input]');
    if (!input) return;
    if (clear) {
      input.value = '';
      describeUploadSelection(form);
      input.focus();
      return;
    }
    const removeIndex = Number(remove.dataset.uploadRemove);
    const files = [...(input.files || [])].filter((_, index) => index !== removeIndex);
    replaceUploadFiles(input, files);
    input.focus();
  });

  document.querySelectorAll('[data-upload-dropzone]').forEach((zone) => {
    ['dragenter', 'dragover'].forEach((type) => {
      zone.addEventListener(type, (event) => {
        event.preventDefault();
        zone.classList.add('is-dragover');
      });
    });
    ['dragleave', 'dragend'].forEach((type) => {
      zone.addEventListener(type, () => zone.classList.remove('is-dragover'));
    });
    zone.addEventListener('drop', (event) => {
      event.preventDefault();
      zone.classList.remove('is-dragover');
      const input = zone.querySelector('[data-upload-input]');
      const files = event.dataTransfer?.files;
      if (!input || !files || !files.length) return;
      input.files = files;
      const form = input.closest('form[data-upload-form]');
      if (!form) return;
      describeUploadSelection(form);
    });
    zone.addEventListener('keydown', (event) => {
      if (!['Enter', ' '].includes(event.key)) return;
      event.preventDefault();
      zone.querySelector('[data-upload-input]')?.click();
    });
  });

  // Native (non-XHR) extraction submits still get a busy state if present.
  document.body.addEventListener('submit', (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement) || !form.hasAttribute('data-extraction-loading')) return;
    if (event.defaultPrevented) return;
    createUploadProgress(form).show();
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

  // Searchable comboboxes (Create COI policy + holder pickers). The popup lists
  // server-rendered option controls; this only toggles visibility, filters
  // locally when data-combobox-filter is set, and adds keyboard navigation.
  const comboboxFor = (element) => element?.closest?.('[data-combobox]') || null;

  const setComboboxOpen = (combobox, open) => {
    const input = combobox.querySelector('[data-combobox-input]');
    combobox.classList.toggle('is-open', open);
    if (input) input.setAttribute('aria-expanded', open ? 'true' : 'false');
  };

  const filterComboboxOptions = (combobox) => {
    if (!combobox.hasAttribute('data-combobox-filter')) return;
    const input = combobox.querySelector('[data-combobox-input]');
    const needle = (input?.value || '').trim().toLowerCase();
    let visible = 0;
    combobox.querySelectorAll('[data-combobox-option-item]').forEach((item) => {
      const match = !needle || item.textContent.toLowerCase().includes(needle);
      item.hidden = !match;
      if (match) visible += 1;
    });
    const empty = combobox.querySelector('[data-combobox-empty]');
    if (empty) empty.hidden = visible > 0;
  };

  const comboboxOptionButtons = (combobox) =>
    [...combobox.querySelectorAll('.coi-combobox-option')].filter(
      (button) => !button.closest('[data-combobox-option-item]')?.hidden && !button.disabled,
    );

  const submitComboboxOption = (button) => {
    const form = button?.form || button?.closest?.('form');
    if (form) form.requestSubmit(button);
  };

  document.body.addEventListener('focusin', (event) => {
    const combobox = comboboxFor(event.target);
    document.querySelectorAll('[data-combobox].is-open').forEach((open) => {
      if (open !== combobox) setComboboxOpen(open, false);
    });
    if (combobox && event.target.hasAttribute('data-combobox-input')) {
      filterComboboxOptions(combobox);
      setComboboxOpen(combobox, true);
    }
  });

  document.body.addEventListener('click', (event) => {
    const combobox = comboboxFor(event.target);
    document.querySelectorAll('[data-combobox].is-open').forEach((open) => {
      if (open !== combobox) setComboboxOpen(open, false);
    });
    if (combobox && event.target.closest('[data-combobox-input]')) {
      setComboboxOpen(combobox, true);
    }
  });

  document.body.addEventListener('input', (event) => {
    const combobox = comboboxFor(event.target);
    if (!combobox || !event.target.hasAttribute?.('data-combobox-input')) return;
    filterComboboxOptions(combobox);
    setComboboxOpen(combobox, true);
  });

  document.body.addEventListener('keydown', (event) => {
    const combobox = comboboxFor(event.target);
    if (!combobox) return;
    if (event.key === 'Escape') {
      setComboboxOpen(combobox, false);
      return;
    }
    const options = comboboxOptionButtons(combobox);
    if (!options.length) return;
    const currentIndex = options.indexOf(document.activeElement);
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      setComboboxOpen(combobox, true);
      options[Math.min(currentIndex + 1, options.length - 1)].focus();
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      if (currentIndex <= 0) {
        combobox.querySelector('[data-combobox-input]')?.focus();
      } else {
        options[currentIndex - 1].focus();
      }
    } else if (event.key === 'Enter' && event.target.hasAttribute?.('data-combobox-input')) {
      event.preventDefault();
      submitComboboxOption(options[0]);
    }
  });

  // Range sliders that mirror their value into a sibling <output> (CSP forbids
  // inline oninput handlers).
  document.body.addEventListener('input', (event) => {
    const slider = event.target;
    if (!(slider instanceof HTMLInputElement) || !slider.hasAttribute('data-slider-output')) return;
    const output = slider.parentElement?.querySelector('output');
    if (output) output.value = slider.value;
  });

  document.body.addEventListener('htmx:responseError', (event) => {
    const announcement = document.querySelector('.global-status');
    if (!announcement) return;
    if (reviewDraftForm?.(event.detail?.elt)) {
      announcement.dataset.statusSource = 'review-draft-autosave-error';
      announcement.textContent = 'Draft autosave could not be completed. Retrying your edits.';
      return;
    }
    delete announcement.dataset.statusSource;
    announcement.textContent = 'The page could not be refreshed. Your search options are unchanged.';
  });

  document.body.addEventListener('input', (event) => {
    if (!event.target?.hasAttribute?.('data-coi-description-input')) return;
    const form = event.target.closest('form');
    const dirtyField = form?.querySelector('[data-coi-description-dirty]');
    if (dirtyField) dirtyField.value = '1';
  });

  // Save-time-only controls. Checking them must not mark the review dirty or
  // trigger draft autosave, or the HTMX swap unchecks the box and Save looks dead.
  const REVIEW_SAVE_ONLY_FIELDS = new Set(['confirm_existing_update']);

  const serializeForm = (form) => {
    const data = new FormData(form);
    const parts = [];
    for (const [key, value] of data.entries()) {
      if (key === '_csrf' || key === 'idempotency_key') continue;
      if (REVIEW_SAVE_ONLY_FIELDS.has(key)) continue;
      parts.push(`${key}=${String(value)}`);
    }
    parts.sort();
    return parts.join('&');
  };

  const isReviewSaveOnlyControl = (target) => (
    target instanceof HTMLInputElement && REVIEW_SAVE_ONLY_FIELDS.has(target.name)
  );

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

  const REVIEW_DRAFT_AUTOSAVE_RETRY_DELAYS = [700, 1400, 2800];
  let draftAutosaveTimer = null;
  let draftAutosaveInFlight = false;
  let draftAutosaveRetryCount = 0;
  let queuedReviewDraftValues = null;
  let activeReviewDraftAutosaveForm = null;
  let reviewSaveInProgress = false;

  const reviewDraftForm = (form) => (
    form instanceof HTMLFormElement && form.hasAttribute('data-review-draft-autosave')
  );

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

  // Clicking the field chrome focuses the quiet input for read-first editing.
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

  // Restore extracted: reset an editor field to its as-extracted value and let the
  // existing draft-autosave / dirty-leave wiring above persist it.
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


  // Create COI: after generate, trigger the authorized artifact download once.
  const autoDownload = document.querySelector('[data-coi-auto-download]');
  if (autoDownload instanceof HTMLAnchorElement) {
    autoDownload.click();
    autoDownload.remove();
    try {
      const url = new URL(window.location.href);
      if (url.searchParams.has('download')) {
        url.searchParams.delete('download');
        window.history.replaceState({}, '', url.pathname + url.search + url.hash);
      }
    } catch (_err) {
      /* ignore malformed location */
    }
  }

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
    if (form.hasAttribute('data-review-draft-autosave')) {
      reviewSaveInProgress = true;
      cancelPendingReviewDraftAutosave();
    }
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

  // Optional PDF.js progressive enhancement: zoom + page navigation for COI PDF
  // previews when a build is manually vendored under /static/vendor/pdfjs (see
  // web/static/vendor/pdfjs/README.md). The same-origin iframe fallback stays in the
  // DOM and works with JavaScript disabled or PDF.js absent.
  const enhancePdfViewers = () => {
    if (typeof pdfjsLib === 'undefined') return;
    pdfjsLib.GlobalWorkerOptions.workerSrc = '/static/vendor/pdfjs/pdf.worker.min.js';
    document.querySelectorAll('[data-pdf-viewer]:not([data-pdf-enhanced])').forEach((frame) => {
      const fallback = frame.querySelector('iframe[src], object[data]');
      const url = fallback?.getAttribute('src') || fallback?.getAttribute('data');
      if (!fallback || !url) return;
      frame.dataset.pdfEnhanced = '1';

      const canvas = document.createElement('canvas');
      canvas.className = 'coi-pdf-canvas';
      const toolbar = document.createElement('div');
      toolbar.className = 'coi-pdf-toolbar';
      toolbar.innerHTML =
        '<button type="button" data-pdf-prev>‹ Prev</button>' +
        '<span data-pdf-page-label>Page 1</span>' +
        '<button type="button" data-pdf-next>Next ›</button>' +
        '<button type="button" data-pdf-zoom-out>−</button>' +
        '<button type="button" data-pdf-zoom-in>+</button>';

      let pdfDoc = null;
      let pageNum = 1;
      let scale = 1.0;

      const renderPage = () => {
        if (!pdfDoc) return;
        pdfDoc.getPage(pageNum).then((page) => {
          const viewport = page.getViewport({ scale });
          canvas.width = viewport.width;
          canvas.height = viewport.height;
          const context = canvas.getContext('2d');
          page.render({ canvasContext: context, viewport });
          const label = toolbar.querySelector('[data-pdf-page-label]');
          if (label) label.textContent = `Page ${pageNum} / ${pdfDoc.numPages}`;
        });
      };

      // Exposed for "Page N" evidence buttons (see wirePdfPageJumpButtons below).
      frame.pdfGotoPage = (page) => {
        const max = pdfDoc ? pdfDoc.numPages : page;
        pageNum = Math.min(Math.max(1, page), max);
        renderPage();
      };

      pdfjsLib.getDocument(url).promise.then((doc) => {
        pdfDoc = doc;
        fallback.style.display = 'none';
        frame.insertBefore(toolbar, fallback);
        frame.insertBefore(canvas, fallback);
        renderPage();
      }).catch(() => {
        // Leave the iframe/object fallback visible on any PDF.js load failure.
      });

      toolbar.addEventListener('click', (event) => {
        if (event.target.closest('[data-pdf-prev]') && pageNum > 1) {
          pageNum -= 1;
          renderPage();
        } else if (event.target.closest('[data-pdf-next]') && pdfDoc && pageNum < pdfDoc.numPages) {
          pageNum += 1;
          renderPage();
        } else if (event.target.closest('[data-pdf-zoom-in]')) {
          scale = Math.min(scale + 0.2, 3);
          renderPage();
        } else if (event.target.closest('[data-pdf-zoom-out]')) {
          scale = Math.max(scale - 0.2, 0.4);
          renderPage();
        }
      });
    });
  };

  // Evidence "Page N" buttons: jump an already-enhanced PDF.js viewer to a page, or
  // fall back to the embedded viewer's #page= fragment when PDF.js is unavailable.
  const wirePdfPageJumpButtons = () => {
    document.querySelectorAll('[data-pdf-jump]:not([data-pdf-jump-wired])').forEach((button) => {
      button.dataset.pdfJumpWired = '1';
      button.addEventListener('click', () => {
        const targetId = button.getAttribute('data-pdf-jump-target');
        const page = parseInt(button.getAttribute('data-pdf-jump'), 10);
        const frame = targetId ? document.getElementById(targetId) : null;
        if (!frame || !page) return;
        if (typeof frame.pdfGotoPage === 'function') {
          frame.pdfGotoPage(page);
          return;
        }
        const fallback = frame.querySelector('iframe[src], object[data]');
        if (fallback) {
          const attribute = fallback.matches('iframe') ? 'src' : 'data';
          const base = (fallback.getAttribute(attribute) || '').split('#')[0];
          fallback.setAttribute(attribute, `${base}#page=${page}`);
        }
      });
    });
  };

  enhancePdfViewers();
  wirePdfPageJumpButtons();
  document.body.addEventListener('htmx:afterSwap', () => {
    enhancePdfViewers();
    wirePdfPageJumpButtons();
  });
})();
