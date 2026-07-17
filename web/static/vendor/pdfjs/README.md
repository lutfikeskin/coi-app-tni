# Vendoring PDF.js (optional, manual)

The Create COI live preview, download job page, and COI history reopen views render a
working `<object data="...">` / `<embed>` PDF viewer with no JavaScript dependency. PDF.js
is an **optional** progressive enhancement for zoom and page navigation controls; the app
is fully functional without it.

This repository does not fetch third-party binaries automatically as part of routine
app changes (see `AGENTS.md` / `CLAUDE.md` secrets/runtime constraints and standard PR
hygiene for vendored assets). To enable the enhanced viewer, vendor a stable PDF.js
release locally:

1. Download a release build (e.g. from `https://github.com/mozilla/pdf.js/releases` or
   `https://unpkg.com/pdfjs-dist@<version>/build/`) after reviewing its contents.
2. Place these two files directly in this directory:
   - `pdf.min.js`
   - `pdf.worker.min.js`
3. Add a `LICENSE` file for the vendored release (Apache-2.0) and a short `NOTES.md`
   recording the exact version, source URL, and SHA-256, matching the pattern used for
   `web/static/vendor/htmx/README.md`.

Once both files are present, `web.pdfjs.pdfjs_available()` returns `True` and the
templates automatically load `/static/vendor/pdfjs/pdf.min.js` plus the minimal bootstrap
in `web/static/js/app.js` to render zoomable, paginated previews. Until then, every PDF
surface keeps using the `<object>`/`<embed>` fallback — no template changes are required
either way.
