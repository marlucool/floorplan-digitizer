# Desktop application and static preview

Planline has **one browser UI source**, served in two runtime environments. The separate HTML files are workspace entry points, not independent applications.

## Runtime map

| Entry point | Source file | Live FastAPI route | Static Pages route |
| --- | --- | --- | --- |
| Dashboard | `web/dashboard.html` | `/` and `/dashboard` | `index.html` |
| Drawing | `web/index.html` | `/drawing` | `drawing.html` |
| OCR Studio | `web/ocr.html` | `/ocr` | `ocr.html` |
| Settings | `web/settings.html` | `/settings` | `settings.html` |
| Documentation | Generated from `docs/` by `planline/documentation.py` | `/documentation` | `documentation/index.html` |

Current workspace pages and generated documentation share `web/planline-ui.css` and `web/theme.js`. Each workspace loads its own application script (`dashboard.js`, `app.js`, `ocr-studio.js` or `settings.js`); Projects also loads `recent-projects.js`. The older `web/styles.css`, `web/product-shell.css` and `web/planline-studio.css` files are legacy experiments retained in the repository, not part of the current page shell, and must not be loaded by active entry points.

## Installed desktop application

The native desktop launcher in `planline/desktop.py` starts the same FastAPI application in a loopback-only local server and opens its root route in a native WebView. The application therefore has a real local backend: uploads, detection, OCR capabilities, project operations and exports are handled by the local API routes in `planline/api.py`.

The desktop app does **not** load `preview.js`. It does not show the static-preview banner or substitute fixture detections for the real API.

## GitHub Pages and PR previews

GitHub Pages is deliberately a static, backend-free UI preview. `scripts/build_ui_preview.py` copies the same workspace HTML, JavaScript and stylesheets into a static site, rewrites route links for Pages, generates the Documentation library, and injects `preview.js` into every preview page. The preview shim:

- displays one **STATIC DESKTOP PREVIEW** banner;
- does not load a sample drawing or fabricate detection results;
- blocks API calls instead of sending drawings to a server;
- allows raster images to be opened locally in the browser, without uploading them;
- provides manual wall and room drawing, two-point scale references, local .planline open/save, review JSON and SVG linework export;
- keeps AI analysis, OCR, training, automatic wall reconstruction, DXF/DWG conversion and update actions disabled.

The `/architecture` route is retained only as a redirect to `Documentation → Architecture overview`; there is no second architecture viewer. The concise system overview lives in `docs/ARCHITECTURE.md`, while `docs/ENGINEERING_ROADMAP.md` contains implementation details and remaining work.

The **STATIC DESKTOP PREVIEW** banner is the only user-facing explanation of the Pages runtime boundary. It is placed at the top of each preview page, including generated Documentation and Architecture pages. Local manual editing must be labelled as user-created work, never as AI output or verified geometry. Keep unavailable backend actions disabled in the controls; do not repeat “no backend”, “static preview” or disabled-feature explanations in dashboard cards, workspace panels or inline notes. The preview tests enforce the single-banner rule.

A PR preview is built from the PR's `web/` and `docs/` files by the trusted Pages workflow. The build script itself is taken from `main` so untrusted PR Python code is not executed with the Pages deployment permissions. The preview is refreshed only after the `Desktop UI preview` workflow successfully builds and deploys the Pages artifact. Its PR link is under `/pr-preview/<number>/`.

**A change visible in the static preview is not proof that the installed app has changed.** The preview and installed app use the same UI source files, but only the installed app runs the local backend. To verify an installed-app change, test the relevant FastAPI route and launch the native desktop app from the updated build.

## Change checklist

1. Change the shared source in `web/` or the backend in `planline/`; do not edit generated Pages output.
2. Keep preview-only behavior in `web/preview.js`. Never put preview guards or sample data into the live API.
3. Add or update route/API tests for the live app and static-builder tests for preview behavior.
4. Confirm the PR preview workflow has deployed the current PR head before judging the preview.
5. Test the native desktop build separately before claiming the installed app is updated.


## Release notes and Settings updates

The Settings page is deliberately a single-column page. Its sections are read in normal document flow; there is no sticky secondary section navigator. The global app navigation remains available, and the page itself keeps only the application, appearance, update and workspace sections.

The Windows release workflow attaches `Planline-Setup.exe` and `checksums.txt`. It also replaces GitHub's autogenerated PR-title notes with a versioned narrative from the repository's `CHANGELOG.md`. Before creating a `planline-vX.Y.Z` tag or publishing a release, add a matching heading such as `## [X.Y.Z] - YYYY-MM-DD` and write at least two explanatory paragraphs about user-visible changes. The workflow runs `scripts/build_release_notes.py`; it fails rather than silently falling back to a list of PR titles when a suitable section is missing.

The updater returns the release body through `GET /api/updates/check`, and `web/settings.js` displays those notes under “What's in this release”. This makes the published narrative the same source of truth for GitHub Releases and the in-app updater.

The already-published `planline-v0.1.2` release retains its original generated PR-title notes. The curated changelog entry is prepared for `planline-v0.1.3`; it does not rewrite a published release retroactively.
