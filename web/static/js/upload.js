// Wave 2 split of app.js: pure move, no logic changes. Load order in
// web/templates/shell/base.html (all `defer`, document order) is the contract:
// form-serialize -> upload -> combobox -> dirty-leave -> pdf-viewer -> app.
(() => {
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content;
  // The currently in-flight multipart upload, if any (cancellable). Declared
  // up here so the submit handler below never hits the temporal dead zone.
  let activeUploadXhr = null;
  // Wave 3: failures go to the assertive errors region (shared announcer
  // when app.js has executed, local fallback otherwise).
  const announceUploadError = (message) => {
    if (window.TNIAnnounce) window.TNIAnnounce.error(message);
    else {
      const errors = document.querySelector('.global-errors')
        || document.querySelector('.global-status');
      if (errors) errors.textContent = message;
    }
  };

  const formatUploadBytes = (bytes) => {
    const n = Number(bytes) || 0;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
    return `${(n / 1024 / 1024).toFixed(1)} MB`;
  };

  // In-place queue refresh never paints the Jinja ?uploaded= notice. Read
  // accepted vs rejected counts from the 303 Location instead of claiming
  // the client file picker selection was queued.
  const uploadCompleteAnnouncement = (locationUrl, fallbackFileLabel) => {
    try {
      const params = new URL(locationUrl, window.location.origin).searchParams;
      const rawUploaded = params.get('uploaded');
      if (rawUploaded !== null && rawUploaded !== '') {
        const uploaded = Number(rawUploaded);
        const errors = Number(params.get('upload_errors') || 0);
        if (Number.isFinite(uploaded)) {
          if (uploaded <= 0) {
            if (errors > 0) {
              return `Upload finished. ${errors} file${errors === 1 ? ' was' : 's were'} rejected. Nothing was queued.`;
            }
            return 'Upload finished. No files were queued.';
          }
          const queued = `${uploaded} file${uploaded === 1 ? '' : 's'} queued`;
          if (errors > 0) {
            return `Upload complete. ${queued}, ${errors} rejected. Follow progress in the extraction queue.`;
          }
          return `Upload complete. ${queued} — follow progress in the extraction queue.`;
        }
      }
    } catch (_) { /* fall through */ }
    return fallbackFileLabel
      ? `Upload complete. ${fallbackFileLabel} queued — follow progress in the extraction queue.`
      : 'Upload complete. Follow progress in the extraction queue.';
  };

  const createUploadProgress = (form) => {
    const progress = form?.querySelector?.('#upload-progress') || document.getElementById('upload-progress');
    const button = form?.querySelector?.('button[type="submit"]');
    const fill = progress?.querySelector('[data-upload-progress-fill]');
    const pctEl = progress?.querySelector('[data-upload-progress-pct]');
    const textEl = progress?.querySelector('[data-upload-progress-text]');
    const subEl = progress?.querySelector('[data-upload-progress-sub]');
    const paint = (percent, label, detail = '') => {
      if (fill) fill.style.width = `${percent ?? 100}%`;
      if (pctEl) pctEl.textContent = percent === null ? '' : `${Math.round(percent)}%`;
      if (textEl) textEl.textContent = label;
      if (subEl) subEl.textContent = detail;
    };
    return {
      show() {
        const hadFocus = button && document.activeElement === button;
        if (progress) progress.hidden = false;
        if (button) button.disabled = true;
        form?.setAttribute('aria-busy', 'true');
        if (hadFocus) {
          const cancelBtn = progress?.querySelector('[data-upload-cancel]');
          if (cancelBtn instanceof HTMLElement) cancelBtn.focus({ preventScroll: true });
        }
      },
      hide() {
        const hadCancelFocus = progress && progress.contains(document.activeElement);
        if (progress) progress.hidden = true;
        form?.removeAttribute('aria-busy');
        if (button?.hasAttribute('data-upload-start')) describeUploadSelection(form);
        else if (button) button.disabled = false;
        if (hadCancelFocus && button instanceof HTMLElement) {
          button.focus({ preventScroll: true });
        }
      },
      preparing(fileLabel) { paint(0, 'Preparing upload…', fileLabel); },
      uploading(loaded, total, fileLabel) {
        paint(total > 0 ? loaded / total * 100 : null, 'Uploading documents…', total > 0 ? `${fileLabel} · ${formatUploadBytes(loaded)} of ${formatUploadBytes(total)}` : fileLabel);
      },
      uploadFinished(fileLabel) { paint(null, 'Upload received — checking documents…', `${fileLabel} · Accepted PDFs will appear in the queue.`); },
      queued(fileLabel) { paint(100, 'Upload complete.', fileLabel); },
    };
  };

  // Single submit handler for uploads (Wave 2 merged the former dual handlers:
  // XHR-with-progress and native-busy-fallback). Behavior preserved exactly.
  document.body.addEventListener('submit', (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    if (!form.hasAttribute('data-csrf-multipart') || !csrfToken) {
      // Native (non-XHR) extraction submits still get a busy state if present.
      if (!form.hasAttribute('data-extraction-loading')) return;
      if (event.defaultPrevented) return;
      createUploadProgress(form).show();
      return;
    }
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
      ? `${fileCount === 1 ? input.files[0].name : `${fileCount} files`} · ${formatUploadBytes(totalBytes)}`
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
      activeUploadXhr = null;
      if (xhr.status >= 200 && xhr.status < 400) {
        if (progress) progress.queued(fileLabel);
        const loc = xhr.responseURL || action;
        window.setTimeout(() => {
          progress?.hide();
          if (typeof htmx !== 'undefined' && document.getElementById('process-policies-queue')) {
            // Stay on the page: refresh the live queue in place instead of a
            // full reload. The ?uploaded= query is kept in the URL so a
            // refresh still shows the server notice. NOTE: never fetch the
            // page URL with HX-Request here — that route returns the run-list
            // fragment, not the queue. The queue-status endpoint owns this.
            // Target the outer section (not inflight) so empty copy, count,
            // and the OOB stepper update. Do not hx-select: that strips OOB.
            try { window.history.replaceState(history.state, '', loc); } catch (_) { /* ignore */ }
            if (input instanceof HTMLInputElement) {
              input.value = '';
              describeUploadSelection(form);
            }
            const announcement = document.querySelector('.global-status');
            if (announcement) {
              announcement.textContent = uploadCompleteAnnouncement(loc, fileLabel);
            }
            if (window.TNIAnnounce) window.TNIAnnounce.clearError();
            else {
              const errors = document.querySelector('.global-errors');
              if (errors) errors.textContent = '';
            }
            htmx.ajax('GET', '/policies/process/queue/status', {
              target: '#process-policies-queue',
              swap: 'outerHTML',
            });
            return;
          }
          window.location.assign(loc);
        }, isExtraction ? 450 : 0);
        return;
      }
      progress?.hide();
      announceUploadError(
        'The upload was rejected (' + xhr.status + '). Refresh the page and try again.'
      );
    };
    xhr.onerror = () => {
      activeUploadXhr = null;
      progress?.hide();
      announceUploadError(
        'The upload could not be submitted. Check your connection and try again.'
      );
    };
    xhr.onabort = () => {
      activeUploadXhr = null;
      progress?.hide();
      const announcement = document.querySelector('.global-status');
      if (announcement) announcement.textContent = 'Upload cancelled.';
    };
    activeUploadXhr = xhr;
    xhr.send(formData);
  });

  // Wave 3: cancel the in-flight multipart upload, if any.
  document.body.addEventListener('click', (event) => {
    if (!event.target?.closest?.('[data-upload-cancel]')) return;
    if (activeUploadXhr) {
      activeUploadXhr.abort();
      activeUploadXhr = null;
    }
  });

  const describeUploadSelection = (form) => {
    const input = form.querySelector('[data-upload-input]');
    const summary = form.querySelector('[data-upload-summary]');
    const selection = form.querySelector('[data-upload-selection]');
    const list = form.querySelector('[data-upload-list]');
    if (!input || !summary || !selection || !list) return;
    const files = input.files ? [...input.files] : [];
    const start = form.querySelector('[data-upload-start]');
    const maxFiles = Number(form.dataset.uploadMaxFiles || '10');
    const maxBytes = Number(form.dataset.uploadMaxBytes || String(25 * 1024 * 1024));
    const issues = files.map((file) => {
      const pdf = file.type ? ['application/pdf', 'application/x-pdf'].includes(file.type)
        : file.name.toLowerCase().endsWith('.pdf');
      if (!pdf) return 'Not a PDF';
      if (!file.size) return 'Empty file';
      if (file.size > maxBytes) return 'Exceeds ' + formatUploadBytes(maxBytes);
      return '';
    });
    const warnings = [];
    if (files.length > maxFiles) warnings.push(`Remove ${files.length - maxFiles} to start (max ${maxFiles}).`);
    if (issues.some(Boolean)) warnings.push('Remove the invalid files before starting.');
    if (start) {
      input.setCustomValidity(warnings.join(' '));
      start.disabled = !files.length || warnings.length > 0 || form.hasAttribute('aria-busy');
    }
    list.replaceChildren();
    if (!files.length) {
      summary.textContent = '';
      selection.hidden = true;
      return;
    }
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
      if (issues[index]) size.textContent += ' · ' + issues[index];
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
    const next = input.multiple ? files : files.slice(0, 1);
    const transfer = new DataTransfer();
    next.forEach((file) => transfer.items.add(file));
    input.files = transfer.files;
    const form = input.closest('form[data-upload-form]');
    if (form) describeUploadSelection(form);
    input.dispatchEvent(new Event('change', { bubbles: true }));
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
      input.dispatchEvent(new Event('change', { bubbles: true }));
      input.focus();
      return;
    }
    const removeIndex = Number(remove.dataset.uploadRemove);
    const files = [...(input.files || [])].filter((_, index) => index !== removeIndex);
    replaceUploadFiles(input, files);
    const remaining = form.querySelectorAll('[data-upload-remove]');
    const nextButton = remaining[Math.min(removeIndex, remaining.length - 1)];
    if (nextButton instanceof HTMLElement) nextButton.focus();
    else input.focus();
  });

  const wireDropzones = () => document.querySelectorAll('[data-upload-dropzone]:not([data-dropzone-wired])').forEach((zone) => {
    zone.dataset.dropzoneWired = '1';
    const form = zone.closest('form[data-upload-form]');
    if (form?.querySelector('[data-upload-start]')) describeUploadSelection(form);
    ['dragenter', 'dragover'].forEach((type) => {
      zone.addEventListener(type, (event) => {
        event.preventDefault();
        zone.classList.add('is-dragover');
      });
    });
    zone.addEventListener('dragleave', (event) => {
      if (event.relatedTarget instanceof Node && zone.contains(event.relatedTarget)) return;
      zone.classList.remove('is-dragover');
    });
    zone.addEventListener('dragend', () => zone.classList.remove('is-dragover'));
    zone.addEventListener('drop', (event) => {
      event.preventDefault();
      zone.classList.remove('is-dragover');
      const input = zone.querySelector('[data-upload-input]');
      const files = event.dataTransfer?.files;
      if (!input || !files || !files.length) return;
      const incoming = input.multiple ? [...(input.files || []), ...files] : [files[0]];
      replaceUploadFiles(input, incoming);
    });
  });

  document.addEventListener('paste', (event) => {
    const target = event.target;
    if (target instanceof HTMLInputElement && target.type !== 'file') return;
    if (target instanceof HTMLTextAreaElement || target?.isContentEditable) return;
    const form = target instanceof Element ? target.closest('form[data-upload-form]') : null;
    if (!form) return;
    const files = event.clipboardData?.files;
    if (!files || !files.length) return;
    const input = form.querySelector('[data-upload-input]');
    if (!input) return;
    event.preventDefault();
    const incoming = input.multiple ? [...(input.files || []), ...files] : [files[0]];
    replaceUploadFiles(input, incoming);
  });
  wireDropzones();
  document.addEventListener('htmx:after:swap', wireDropzones);
  // NOTE (Wave 3): the dropzone wrapper is intentionally NOT focusable. The
  // file input inside is the keyboard control (native Space/Enter), with
  // :focus-within styling on the wrapper. The former keydown-forwarder here
  // was removed with the wrapper's tabindex/role.

})();
