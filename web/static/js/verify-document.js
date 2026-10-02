// Verify Document: render the chosen PDF in the browser with the vendored
// pdf.js (the file is never stored), keep the picker to one file, advance the
// stepper, and outline text the server reports as changed. CSP forbids blob:
// frames, so pages are drawn to canvas from the file's bytes.
(() => {
  const MAX_PAGES = 10;
  let pdfjsLoading = null;
  let renderToken = 0;
  let rendered = null; // Promise of [{ sheet, viewport, items }] for the current file.

  const pageRoot = () => document.querySelector('[data-verify-page]');
  const verifyInput = () => document.querySelector('[data-verify-form] [data-upload-input]');

  const loadPdfjs = (root) => {
    if (window.pdfjsLib) return Promise.resolve(window.pdfjsLib);
    if (!pdfjsLoading) {
      pdfjsLoading = new Promise((resolve, reject) => {
        const script = document.createElement('script');
        script.src = root.dataset.pdfjsSrc;
        script.onload = () => {
          window.pdfjsLib.GlobalWorkerOptions.workerSrc = root.dataset.pdfjsWorker;
          resolve(window.pdfjsLib);
        };
        script.onerror = () => {
          pdfjsLoading = null;
          reject(new Error('pdf.js could not be loaded'));
        };
        document.head.append(script);
      });
    }
    return pdfjsLoading;
  };

  const setStep = (step) => {
    document.querySelectorAll('[data-verify-stepper] [data-verify-step]').forEach((item) => {
      const active = Number(item.dataset.verifyStep) === step;
      item.classList.toggle('is-active', active);
      if (active) item.setAttribute('aria-current', 'step');
      else item.removeAttribute('aria-current');
    });
  };

  const previewParts = () => ({
    empty: document.querySelector('[data-verify-preview-empty]'),
    status: document.querySelector('[data-verify-preview-status]'),
    pages: document.querySelector('[data-verify-pages]'),
    meta: document.querySelector('[data-verify-preview-meta]'),
    legend: document.querySelector('[data-verify-legend]'),
  });

  const showStatus = (message) => {
    const { status } = previewParts();
    if (!status) return;
    status.textContent = message || '';
    status.hidden = !message;
  };

  const formatSize = (bytes) => (bytes >= 1024 * 1024
    ? `${(bytes / (1024 * 1024)).toFixed(1)} MB`
    : `${Math.max(1, Math.round(bytes / 1024)).toLocaleString()} KB`);

  const clearPreview = () => {
    renderToken += 1;
    rendered = null;
    const { empty, pages, meta, legend } = previewParts();
    pages?.replaceChildren();
    if (empty) empty.hidden = false;
    if (meta) meta.textContent = '';
    if (legend) legend.hidden = true;
    showStatus('');
  };

  const renderFile = async (file) => {
    const root = pageRoot();
    const { empty, pages, meta, legend } = previewParts();
    if (!root || !pages) return [];
    const token = ++renderToken;
    pages.replaceChildren();
    if (empty) empty.hidden = true;
    if (legend) legend.hidden = true;
    if (meta) meta.textContent = `${file.name} · ${formatSize(file.size)}`;
    showStatus('Rendering preview…');
    const pdfjsLib = await loadPdfjs(root);
    const data = new Uint8Array(await file.arrayBuffer());
    const doc = await pdfjsLib.getDocument({ data, isEvalSupported: false }).promise;
    if (token !== renderToken) return [];
    const width = Math.max(280, pages.clientWidth || 600);
    const count = Math.min(doc.numPages, MAX_PAGES);
    const out = [];
    for (let number = 1; number <= count; number += 1) {
      const page = await doc.getPage(number);
      if (token !== renderToken) return [];
      const base = page.getViewport({ scale: 1 });
      const viewport = page.getViewport({ scale: Math.min(2, width / base.width) });
      const ratio = window.devicePixelRatio || 1;
      const canvas = document.createElement('canvas');
      canvas.width = Math.floor(viewport.width * ratio);
      canvas.height = Math.floor(viewport.height * ratio);
      canvas.setAttribute('aria-label', `Page ${number} of ${doc.numPages}`);
      canvas.setAttribute('role', 'img');
      const sheet = document.createElement('div');
      sheet.className = 'verify-page-sheet';
      sheet.style.width = `${viewport.width}px`;
      sheet.append(canvas);
      pages.append(sheet);
      await page.render({
        canvasContext: canvas.getContext('2d'),
        viewport,
        transform: ratio === 1 ? null : [ratio, 0, 0, ratio, 0, 0],
      }).promise;
      const text = await page.getTextContent();
      out.push({ sheet, viewport, items: text.items });
    }
    if (token !== renderToken) return [];
    if (meta) {
      const pageLabel = `${doc.numPages} page${doc.numPages === 1 ? '' : 's'}`;
      meta.textContent = `${file.name} · ${formatSize(file.size)} · ${pageLabel}`;
    }
    showStatus(doc.numPages > MAX_PAGES ? `Showing the first ${MAX_PAGES} pages.` : '');
    return out;
  };

  const syncSelection = () => {
    const input = verifyInput();
    if (!input) return;
    const file = input.files && input.files[0];
    document.querySelector('#verify-result')?.classList.toggle('is-stale', Boolean(file));
    if (!file) {
      clearPreview();
      setStep(1);
      return;
    }
    setStep(2);
    rendered = renderFile(file).catch(() => {
      showStatus('This file cannot be previewed. You can still check it.');
      return [];
    });
  };

  const normalize = (value) => String(value || '').replace(/\s+/g, ' ').trim().toLowerCase();

  const highlight = async (lines) => {
    const { legend } = previewParts();
    const pages = rendered ? await rendered : [];
    const wanted = lines.map(normalize).filter((line) => line.length >= 2);
    let drawn = 0;
    pages.forEach(({ sheet, viewport, items }) => {
      sheet.querySelectorAll('.verify-highlight').forEach((box) => box.remove());
      items.forEach((item) => {
        const text = normalize(item.str);
        if (text.length < 2) return;
        const matches = wanted.some((line) => line.includes(text) && text.length >= Math.min(6, line.length)
          || text.includes(line));
        if (!matches) return;
        const tx = window.pdfjsLib.Util.transform(viewport.transform, item.transform);
        const height = Math.hypot(tx[2], tx[3]);
        const box = document.createElement('span');
        box.className = 'verify-highlight';
        box.style.left = `${(tx[4] / viewport.width) * 100}%`;
        box.style.top = `${((tx[5] - height) / viewport.height) * 100}%`;
        box.style.width = `${((item.width * viewport.scale) / viewport.width) * 100}%`;
        box.style.height = `${(height * 1.15 / viewport.height) * 100}%`;
        sheet.append(box);
        drawn += 1;
      });
    });
    if (legend) legend.hidden = drawn === 0;
  };

  const applyResult = () => {
    const result = document.querySelector('#verify-result');
    if (!result || !result.dataset.verifyStatus) return;
    result.classList.remove('is-stale');
    setStep(3);
    let lines = [];
    try {
      lines = JSON.parse(result.dataset.verifyHighlights || '[]');
    } catch (_error) {
      lines = [];
    }
    highlight(Array.isArray(lines) ? lines : []);
  };

  document.addEventListener('change', (event) => {
    if (event.target === verifyInput()) syncSelection();
  });

  // upload.js appends dropped files; this picker checks one file at a time.
  document.addEventListener('drop', (event) => {
    const input = verifyInput();
    if (!input || !event.target.closest?.('[data-verify-form] [data-upload-dropzone]')) return;
    input.value = '';
    window.setTimeout(() => {
      if (input.files && input.files.length > 1) {
        const transfer = new DataTransfer();
        transfer.items.add(input.files[0]);
        input.files = transfer.files;
      }
      input.dispatchEvent(new Event('change', { bubbles: true }));
    }, 0);
  }, true);

  document.addEventListener('click', (event) => {
    if (!event.target.closest?.('[data-verify-form] [data-upload-clear], [data-verify-form] [data-upload-remove]')) return;
    window.setTimeout(syncSelection, 0);
  });

  document.addEventListener('htmx:after:swap', (event) => {
    if (event.detail?.ctx?.target?.id === 'verify-result' || document.querySelector('#verify-result[data-verify-status]')) {
      applyResult();
    }
  });
})();
