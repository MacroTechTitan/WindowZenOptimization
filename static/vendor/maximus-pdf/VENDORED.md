# Maximus PDF (vendored viewer)

The PDF Viewer page in WindowZen embeds Maximus PDF's own viewer, unmodified.

- Source: the Maximus repo, `pdf/` (Maximus PDF 0.1.0, https://maximus.macrotechtitan.com)
- Source commit: `db73cc73b2290e0f9209c1d3548f4f9ba482502d`
- Build used: `npm run build:extension` output (`dist-extension/`). That build has
  no service worker and no web-app manifest, so it runs as plain local files.
  The extension-only files (`manifest.json`, `background.js`) are left out.
- What it does: view, search, zoom, print, save a copy. No editing or annotation.
- Files never leave the PC: WindowZen hands it a PDF through a one-time local
  URL on 127.0.0.1 (routes/pdfviewer.py); the viewer renders it with PDF.js in
  the page.
- License: MIT (LICENSE). Bundles PDF.js (Apache 2.0, THIRD_PARTY_NOTICES.md).

To update: rebuild the extension in the Maximus repo, then replace `assets/`,
`icons/` and `index.html` here and record the new commit above.
