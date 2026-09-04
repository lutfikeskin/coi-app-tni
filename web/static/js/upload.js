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
      // Honest copy: the bar cannot know server progress; it waits.
      setProgress(floor, 'Upload complete. Waiting for server…', fileLabel, 'process');
      creepTimer = window.setInterval(() => {
        if (targetPct >= 94) {
          stopCreep();
          return;
        }
        setProgress(Math.min(94, targetPct + 0.7), 'Waiting for server…', fileLabel, 'process');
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
      queued(fileLabel) {
        stopCreep();
        setProgress(
          Math.max(displayPct, targetPct, 94),
          'Upload complete.',
          `${fileLabel} · Refreshing the extraction queue…`,
          'process',
        );
      },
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
            try { window.history.replaceState({}, '', loc); } catch (_) { /* ignore */ }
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
  });
  // NOTE (Wave 3): the dropzone wrapper is intentionally NOT focusable. The
  // file input inside is the keyboard control (native Space/Enter), with
  // :focus-within styling on the wrapper. The former keydown-forwarder here
  // was removed with the wrapper's tabindex/role.

})();
