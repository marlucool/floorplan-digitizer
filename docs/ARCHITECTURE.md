# Planline architecture

**Review date:** 1 December 2026

## Product boundary

Planline is a **local-first 2D scanned floor-plan digitisation and review application**. Its intended output is editable 2D vector/CAD geometry, not a 3D model. A detector box is a candidate region, an OCR result is a suggested transcription, and a geometric association is a hypothesis. None becomes a trusted measurement until a person reviews it.

Pixel coordinates describe the scan. They are not physical measurements unless a reviewer explicitly supplies a calibration. Written dimensions become metric authority only after the text, unit, dimension line and measured span have been checked. Ambiguous, conflicting or under-constrained information must remain unresolved.

## Application structure

| Layer | Source | Responsibility |
| --- | --- | --- |
| Desktop shell | `planline/desktop.py`, `packaging/windows/Program.cs` | Starts the loopback-only FastAPI service and hosts it in WebView2. The Windows setup program provisions the private Python runtime and application files. |
| HTTP API | `planline/api.py` | Serves workspace pages, health and update endpoints, drawing analysis, dimension checks, constraint solving, reconstruction and exports. |
| OCR API | `planline/ocr_studio_api.py` | Provides OCR status/recognition, local datasets, crop management, quality reports, training assets, jobs and benchmarks under `/api/ocr`. |
| Browser UI | `web/dashboard.html`, `web/index.html`, `web/ocr.html`, `web/settings.html` and their page scripts | Provides Projects, Drawing, OCR Studio and Settings. The active pages share `web/planline-ui.css` and `web/theme.js`. |
| Documentation | `planline/documentation.py`, `docs/` | Provides one Documentation library. `ARCHITECTURE.md` is the canonical system overview; `ENGINEERING_ROADMAP.md` records implementation detail and remaining work. |
| Static preview | `scripts/build_ui_preview.py`, `web/preview.js` | Builds a UI-only GitHub Pages preview. API requests are blocked; no sample drawing or fabricated detections are injected. |

The older `web/styles.css`, `web/product-shell.css` and `web/planline-studio.css` files are legacy experiments; the active pages should load only the canonical `planline-ui.css` stylesheet. The older root-level digit-only command-line experiment is separate from the supported Planline API.

## Current capabilities

| Area | Implemented behaviour | Boundary |
| --- | --- | --- |
| Ingestion | PNG, JPG/JPEG, WEBP, TIFF and selected PDF pages; bounded image dimensions and upload reads | Multipart parsing occurs before the endpoint-level size check and can spool to temporary storage. |
| Detection | Bundled YOLO proposes wall, dimension-line and dimension-value regions | Boxes are candidates, not verified walls or measurements. |
| OCR | Optional local PaddleOCR reads detected dimension crops | Results remain unverified; real-scan accuracy is not established by CI. |
| Association | Ranks dimension text, dimension lines and possible wall spans | Scores are relative rankings, not probabilities. Every link needs review. |
| Dimensions | Explicit-unit parsing, chain checks, wall-dimension comparison and an X/Y constraint graph | Missing units and ambiguous readings are not silently inferred. Only verified constraints solve. |
| Geometry | Manual walls/rooms/opening markers and a limited review-gated axis-aligned wall-face draft | This is not complete automatic topology reconstruction or construction-ready CAD. |
| Projects | User-controlled portable `.planline` save/open and local project handoff | Project contents are not uploaded to a server or stored in a cloud project database. |
| Export | SVG/DXF for supported editable geometry; optional DWG via a separately installed ODA File Converter | Exports are not certified survey or construction documents. |
| OCR Studio | Verified crop datasets, grouped splits, quality audit, local training and held-out benchmark orchestration | Training controls do not imply a model has been trained or validated on representative plans. |
| Updates | Settings checks stable GitHub Releases; installer verifies the published SHA-256 manifest | Updates are Windows desktop releases, not GitHub Pages preview updates. |

## Frontend/backend contract

The live desktop UI and local service communicate through same-origin HTTP requests. There is no separate hosted API and no CORS dependency in the installed desktop flow.

| UI | Browser script | Backend routes used |
| --- | --- | --- |
| Projects | `web/dashboard.js` | `GET /api/health` |
| Drawing | `web/app.js` | `GET /api/health`; `POST /api/analyze`; dimension interpretation/checks; constraint solve; wall-draft reconstruction; DXF/DWG capability and export; OCR status, models, datasets and recognition |
| OCR Studio | `web/ocr-studio.js` | `/api/ocr/status`, `/training-assets`, `/models`, `/datasets`, `/jobs` and their dataset/job subroutes |
| Settings | `web/settings.js` | `GET /api/health`; `GET /api/updates/check`; `POST /api/updates/install` |
| Documentation | Generated by Python | `/documentation`, `/documentation/{path}`, `/docs/{path}` |

The legacy `/architecture` URL redirects to `/documentation/ARCHITECTURE.md`. The detailed request/response inventory and verification checklist are in [Frontend/backend integration contract](FRONTEND_BACKEND_CONTRACT.md). The main Drawing analysis request is multipart form data containing `file`, `confidence_threshold`, zero-based `page_index`, `brightness` and `contrast`. The response includes source and image metadata, a preview data URL, detections, dimension crops, association candidates, inference metadata and review notes.

`GET /api/health` reports process health separately from capability flags. A successful HTTP health response means the API is answering; it does not guarantee that detector weights or optional PaddleOCR dependencies are installed. The UI must read those individual flags before describing a capability as ready.

## Data flow

```mermaid
flowchart TD
  A[Local scan or PDF] --> B[FastAPI upload and bounded decode]
  B --> C[YOLO candidate detections]
  C --> D[Dimension crops and association candidates]
  D --> E[Optional local PaddleOCR suggestions]
  D --> F[Human transcription and review]
  E --> F
  F --> G[Verified dimensions and associations]
  G --> H[Dimension checks and X/Y constraints]
  H --> I[Review-gated wall-face draft]
  I --> J[Manual geometry correction]
  J --> K[SVG or DXF export]
  K --> L[Optional ODA DWG conversion]
  F --> M[Verified OCR dataset]
  M --> N[Grouped split, training and held-out benchmark]
```

The app keeps source-image coordinates and provenance attached to reviewable results. The backend does not silently promote OCR predictions or unconfirmed associations into editable CAD geometry.

## Verification boundaries

The repository contains API tests, OCR/dataset tests, browser tests, static-preview tests, and a Windows installer workflow. API tests use a fake detector, so a green test suite establishes software behaviour and serialization—not real YOLO precision/recall or OCR accuracy. Browser tests exercise the UI with controlled API fixtures and verify request payloads; they do not replace a real Windows desktop smoke test.

GitHub Pages previews block API requests and do not load sample drawings or fabricate detections. A successful Pages build verifies the static site and preview contract, not live backend operation. The installed desktop app must be verified through the local FastAPI routes and the packaged Windows runtime.

## Release notes and updater

The updater reads the published GitHub Release body and displays it in Settings. The Windows release workflow obtains that body from a versioned section in `CHANGELOG.md` through `scripts/build_release_notes.py`. It does not use GitHub's automatically generated pull-request title list. Before publishing `planline-vX.Y.Z`, add a matching `## [X.Y.Z]` section with at least two explanatory prose paragraphs of 45 characters or more each, and at least 140 characters in total. The release workflow fails if the matching narrative is missing or too short.

## Future work

Real-scan detector and OCR evaluation, rotated/diagonal annotations, reversible deskew/dewarp, complete wall-junction topology, room/opening reconstruction, CAD-reader validation and clean-machine installer/updater exercises remain engineering work. The detailed implementation record, research notes and priorities are in [Engineering implementation roadmap](ENGINEERING_ROADMAP.md).
