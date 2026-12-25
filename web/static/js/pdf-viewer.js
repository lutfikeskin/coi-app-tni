(() => {
  // Evidence buttons navigate the browser's native PDF viewer.
  const wirePdfPageJumpButtons = () => {
    document.querySelectorAll('[data-pdf-jump]:not([data-pdf-jump-wired])').forEach((button) => {
      button.dataset.pdfJumpWired = '1';
      button.addEventListener('click', () => {
        const targetId = button.getAttribute('data-pdf-jump-target');
        const page = parseInt(button.getAttribute('data-pdf-jump'), 10);
        const frame = targetId ? document.getElementById(targetId) : null;
        if (!frame || !page) return;
        const fallback = frame.querySelector('iframe[src], object[data]');
        if (fallback) {
          const attribute = fallback.matches('iframe') ? 'src' : 'data';
          const base = (fallback.getAttribute(attribute) || '').split('#')[0];
          fallback.setAttribute(attribute, `${base}#navpanes=0&page=${page}`);
        }
      });
    });
  };

  // Load the vendored viewer only on pages with a corpus document. A boosted
  // navigation can replace the canvas while the library or the PDF is loading.
  const libraryURL = new URL('../vendor/pdfjs/pdf.min.js', document.currentScript.src);
  let library;
  const loadPdfLibrary = () => {
    if (window.pdfjsLib) return Promise.resolve(window.pdfjsLib);
    if (!library) {
      library = new Promise((resolve, reject) => {
        const script = document.createElement('script');
        script.src = libraryURL.href;
        script.onload = () => resolve(window.pdfjsLib);
        script.onerror = reject;
        document.head.append(script);
      });
    }
    return library;
  };

  let activeCanvas;
  let task;
  const wireCorpusPreview = () => {
    const canvas = document.querySelector('[data-corpus-pdf]');
    if (canvas === activeCanvas) return;
    if (task) {
      task.destroy();
      task = null;
    }
    activeCanvas = canvas;
    if (!canvas) return;
    const frame = canvas.parentElement;
    const status = frame.querySelector('[role="status"]');
    const tools = frame.previousElementSibling;
    const steps = tools.querySelectorAll('[data-page-step]');
    const zoom = tools.querySelector('[data-zoom]');
    let current = 1;

    const unavailable = () => {
      canvas.hidden = true;
      tools.hidden = true;
      status.hidden = false;
      status.textContent = 'Preview unavailable. Use Open PDF to view the original.';
    };

    async function load() {
      const pdfjs = await loadPdfLibrary();
      if (!canvas.isConnected) return;
      pdfjs.GlobalWorkerOptions.workerSrc = canvas.dataset.worker;
      task = pdfjs.getDocument({
        url: canvas.dataset.corpusPdf,
        isEvalSupported: false,
        useSystemFonts: true,
        maxImageSize: 32000000,
      });
      const pdf = await task.promise;
      const render = async (pageNumber) => {
        steps.forEach(button => { button.disabled = true; });
        const page = await pdf.getPage(pageNumber);
        const size = page.getViewport({ scale: 1 });
        const viewport = page.getViewport({ scale: Math.min(1750 / size.width, 2600 / size.height) });
        canvas.width = Math.round(viewport.width);
        canvas.height = Math.round(viewport.height);
        await page.render({ canvasContext: canvas.getContext('2d'), viewport }).promise;
        current = pageNumber;
        frame.scrollTo(0, 0);
        status.hidden = true;
        canvas.hidden = false;
        tools.hidden = false;
        tools.querySelector('output').textContent = 'Page ' + current + ' of ' + pdf.numPages;
        steps.forEach(button => {
          const next = current + Number(button.dataset.pageStep);
          button.disabled = next < 1 || next > pdf.numPages;
        });
      };
      steps.forEach(button => {
        button.addEventListener('click', () => {
          render(current + Number(button.dataset.pageStep)).catch(unavailable);
        });
      });
      zoom.addEventListener('click', () => {
        const enlarged = canvas.classList.toggle('is-zoomed');
        zoom.setAttribute('aria-pressed', String(enlarged));
        zoom.textContent = enlarged ? 'Fit width' : 'Zoom in';
      });
      await render(current);
    }

    load().catch(unavailable);
  };

  const wire = () => {
    wirePdfPageJumpButtons();
    wireCorpusPreview();
  };
  wire();
  document.addEventListener('htmx:after:swap', wire);
})();
