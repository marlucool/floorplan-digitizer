# Desktop application and static preview

Planline has **one browser UI source**, served in two runtime environments. The separate HTML files are workspace entry points, not independent applications.

## Runtime map

| Entry point | Source file | Live FastAPI route | Static Pages route |
| --- | --- | --- | --- |
| Dashboard | `web/dashboard.html` | `/` and `/dashboard` | `index.html` |
| Drawing | `web/index.html` | `/drawing` | `drawing.html` |
| OCR Studio | `web/ocr.html` | `/ocr` | `ocr.html` |
| Settings | `web/settings.html` | `/settings` | `settings.html` |

Current workspace pages and generated documentation share `web/planline-ui.css` and `web/theme.js`. Each workspace loads its own application script (`dashboard.js`, `app.js`, `ocr-studio.js` or `settings.js`); Projects also loads `recent-projects.js`. The older `web/styles.css`, `web/product-shell.css` and `web/planline-studio.css` files are legacy experiments retained in the repository, not part of the current page shell, and must not be loaded by active entry points.

## Installed desktop application

The native desktop launcher in `planline/desktop.py` starts the same FastAPI application in a loopback-only local server and opens its root route in a native WebView. The application therefore has a real local backend: uploads, detection, OCR capabilities, project operations and exports are handled by the local API routes in `planline/api.py`.

The desktop app does **not** load `preview.js`. It does not show the static-preview banner or substitute fixture detections for the real API.

## GitHub Pages and PR previews

GitHub Pages is deliberately a static, backend-free demonstration. `scripts/build_ui_preview.py` copies the same workspace HTML, JavaScript and stylesheets into a static site, rewrites route links for Pages, and injects `preview.js` into each workspace page. The preview shim:

- displays a prominent **STATIC DESKTOP PREVIEW** banner;
- provides a fixed illustrative drawing and sample detections;
- intercepts API calls instead of sending drawings to a server;
- disables upload, OCR, training and export actions.

The **STATIC DESKTOP PREVIEW** banner is the only user-facing explanation of the Pages backend limitation. It is placed at the top of each preview page, including generated Documentation and Architecture pages. Keep preview restrictions in the controls themselves; do not repeat “no backend”, “static preview” or disabled-feature explanations in dashboard cards, workspace panels or inline notes. The preview tests enforce the single-banner rule.

A PR preview is built from the PR's `web/` and `docs/` files by the trusted Pages workflow. The build script itself is taken from `main` so untrusted PR Python code is not executed with the Pages deployment permissions. The preview is refreshed only after the `Desktop UI preview` workflow successfully builds and deploys the Pages artifact. Its PR link is under `/pr-preview/<number>/`.

**A change visible in the static preview is not proof that the installed app has changed.** The preview and installed app use the same UI source files, but only the installed app runs the local backend. To verify an installed-app change, test the relevant FastAPI route and launch the native desktop app from the updated build.

## Change checklist

1. Change the shared source in `web/` or the backend in `planline/`; do not edit generated Pages output.
2. Keep preview-only behavior in `web/preview.js`. Never put preview guards or demo data into the live API.
3. Add or update route/API tests for the live app and static-builder tests for preview behavior.
4. Confirm the PR preview workflow has deployed the current PR head before judging the preview.
5. Test the native desktop build separately before claiming the installed app is updated.
