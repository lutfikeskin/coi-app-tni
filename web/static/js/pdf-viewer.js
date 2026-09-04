// Wave 2 split of app.js + Wave 3 hardening. Load order in
// web/templates/shell/base.html (all `defer`, document order) is the contract:
// form-serialize -> upload -> combobox -> dirty-leave -> pdf-viewer -> app.
(() => {
  // Optional PDF.js progressive enhancement: zoom + page navigation for PDF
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
      canvas.setAttribute('role', 'img');
      canvas.setAttribute('aria-label', 'Rendered document page');
      const toolbar = buildPdfToolbar();

      let pdfDoc = null;
      let pageNum = 1;
      let scale = 1.0;

      const renderPage = () => {
        if (!pdfDoc) return;
        pdfDoc.getPage(pageNum).then((page) => {
          // Render at device pixels, display at CSS pixels: crisp on retina.
          const dpr = window.devicePixelRatio || 1;
          const viewport = page.getViewport({ scale: scale * dpr });
          canvas.width = Math.floor(viewport.width);
          canvas.height = Math.floor(viewport.height);
          canvas.style.width = `${Math.floor(viewport.width / dpr)}px`;
          canvas.style.height = `${Math.floor(viewport.height / dpr)}px`;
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

  // DOM-built toolbar (no innerHTML): keeps CSP happy and labels localizable.
  const buildPdfToolbar = () => {
    const toolbar = document.createElement('div');
    toolbar.className = 'coi-pdf-toolbar';
    const button = (attr, text, label) => {
      const el = document.createElement('button');
      el.type = 'button';
      el.setAttribute(attr, '');
      el.setAttribute('aria-label', label);
      el.textContent = text;
      return el;
    };
    const pageLabel = document.createElement('span');
    pageLabel.setAttribute('data-pdf-page-label', '');
    pageLabel.textContent = 'Page 1';
    toolbar.append(
      button('data-pdf-prev', '‹ Prev', 'Previous page'),
      pageLabel,
      button('data-pdf-next', 'Next ›', 'Next page'),
      button('data-pdf-zoom-out', '−', 'Zoom out'),
      button('data-pdf-zoom-in', '+', 'Zoom in'),
    );
    return toolbar;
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
  // Deferred scripts run post-parse but pre-resources; re-run at load for
  // late-arriving nodes (idempotent via data-pdf-enhanced / wired flags).
  if (document.readyState === 'complete') {
    enhancePdfViewers();
  } else {
    window.addEventListener('load', enhancePdfViewers, { once: true });
  }
  document.body.addEventListener('htmx:afterSwap', () => {
    enhancePdfViewers();
    wirePdfPageJumpButtons();
  });
})();
