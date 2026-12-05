# Frontend/backend integration contract

This document records the live desktop application's HTTP boundary. It is intended to be checked whenever a frontend route, payload, response field or backend endpoint changes.

## Runtime

`planline/desktop.py` chooses a free loopback port, starts Uvicorn on `127.0.0.1`, waits for the server to start, and opens the root route in WebView2. The Windows launcher sets `PLANLINE_DATA_DIR`, `PLANLINE_INSTALL_DIR` and `PLANLINE_LAUNCHER_PID` for the child process. OCR datasets and job data use the configured local data directory. The browser UI uses same-origin paths, so it does not need a hard-coded port or CORS configuration.

The static GitHub Pages preview is intentionally different: `web/preview.js` intercepts API requests and returns HTTP 503 JSON responses explaining that the operation requires the installed app. It does not fabricate sample-drawing detections or fixture responses, and it disables controls that require a real backend.

## Core API

| Method and route | Frontend caller | Request contract | Response/use |
| --- | --- | --- | --- |
| `GET /api/health` | `dashboard.js`, `app.js`, `settings.js` | No body | API process status, version and separate detector/OCR/capability flags |
| `POST /api/analyze` | `app.js` | Multipart: `file`, `confidence_threshold`, `page_index`, `brightness`, `contrast` | Source/page metadata, image size, preview data URL, detections, dimension regions, association candidates, counts, inference strategy and notes |
| `POST /api/interpret-dimension` | `app.js` | JSON: `text`, optional `default_unit` | Parsed candidate and ambiguity/unit status |
| `POST /api/validate-wall-dimension` | `app.js` | `WallDimensionCheckRequest` JSON | Compares a manually drawn wall with a supplied verified dimension; does not move geometry |
| `POST /api/validate-dimension-chain` | `app.js` | `DimensionChainRequest` JSON | Segment/overall arithmetic and unresolved/conflict information |
| `POST /api/solve-dimension-constraints` | `app.js` | `DimensionConstraintGraphRequest` JSON | Coordinates, components, conflicts and confirmation-gated missing-span proposals |
| `POST /api/reconstruct-wall-draft` | `app.js` | `WallReconstructionRequest` JSON | Reviewable axis-aligned wall-face draft and skipped/ambiguous candidates |
| `GET /api/dwg-capability` | `app.js` | No body | Whether the optional ODA converter is available |
| `POST /api/export-dxf` | `app.js` | `ManualGeometryDXFRequest` JSON | DXF bytes with an attachment filename |
| `POST /api/export-dwg` | `app.js` | `ManualGeometryDXFRequest` JSON | DWG bytes, or a clear 503 when ODA is unavailable |
| `GET /api/updates/check` | `settings.js` | No body | Current/latest version, release URL/body, installer availability and status |
| `POST /api/updates/install` | `settings.js` | No body | Handoff state and version, or a structured error |

The `/api/analyze` request uses a zero-based PDF `page_index`; the PDF page picker shown to a person is one-based, and `app.js` subtracts one before submitting. Brightness is bounded to -100..100 and contrast to 0.5..2.0. The backend enforces these limits independently.

The analysis response's `detections` are candidate boxes. The `dimension_regions` include association state and, for the bounded crop count, a PNG data URL. The optional OCR request is a separate call; no OCR result is fabricated by `/api/analyze`.

## OCR API

All OCR endpoints are mounted by `planline/ocr_studio_api.py` under `/api/ocr`.

| Method and route | Frontend caller | Purpose |
| --- | --- | --- |
| `GET /status` | `app.js`, `ocr-studio.js` | Paddle/PaddleOCR availability, supported Python range and GPU capability |
| `GET /training-assets`, `POST /training-assets/prepare` | `ocr-studio.js` | Inspect or prepare pinned training source/checkpoint assets |
| `GET /models` | `app.js`, `ocr-studio.js` | List base recognisers and local fine-tuned models |
| `POST /recognize-review` | `app.js` | Multipart source file, review JSON, model ID and device; returns unverified crop predictions |
| `GET /datasets`, `POST /datasets` | `app.js`, `ocr-studio.js` | List or create local datasets |
| `GET /datasets/{id}` | `ocr-studio.js` | Dataset samples and summary |
| `GET /datasets/{id}/export` | `ocr-studio.js` | Download verified crop dataset archive |
| `POST /datasets/{id}/import-archive` | `ocr-studio.js` | Import manifest and crop-image ZIP |
| `POST /datasets/{id}/import-review` | `ocr-studio.js` | Import verified crops from a Drawing review |
| `GET /datasets/{id}/samples/{crop}/image` | `ocr-studio.js` | Retrieve a local crop image |
| `POST /datasets/{id}/samples`, `PATCH /datasets/{id}/samples/{crop}`, `DELETE /datasets/{id}/samples/{crop}` | `app.js`, `ocr-studio.js` | Create, edit or remove a crop label |
| `POST /datasets/{id}/splits`, `GET /datasets/{id}/quality` | `ocr-studio.js` | Build source-/writer-aware splits and audit dataset quality |
| `POST /datasets/{id}/train`, `POST /datasets/{id}/benchmark` | `ocr-studio.js` | Start asynchronous local jobs (HTTP 202) |
| `GET /jobs`, `GET /jobs/{job}`, `POST /jobs/{job}/cancel` | `ocr-studio.js` | List, poll or cancel OCR jobs |

The OCR Studio page and Drawing workspace intentionally share the same dataset and recognition API. The OCR API validates dataset IDs, confines dataset paths to the configured OCR data root, limits uploads, validates manifests and returns structured errors. Dataset files and training runs are local application data, not static preview content.

## UI state and error handling

- The OCR Studio shared `api()` helper checks `response.ok` and surfaces the FastAPI `detail` text. Drawing and Settings handlers also check status on their state-changing or data-critical requests before applying results; health/status indicators are lightweight capability probes, not a substitute for checking action responses.
- Binary exports use response blobs and the server's content-disposition filenames, rather than attempting to parse them as JSON.
- Optional PaddleOCR and ODA capabilities are discovered through status/capability routes. A missing optional component should disable only the dependent action, not the complete Drawing or Settings page.
- `/api/health` returns `status: "ok"` when the API process is answering. The frontend must also inspect `detector_weights_present` and `ocr_available`; API health alone is not proof that detection/OCR can run.
- Update notes come from the GitHub Release body. The Settings UI displays the returned text with preserved paragraph breaks; the API does not synthesize release notes.

## Verification

The repository's checks cover different boundaries:

- `tests/test_api.py` and the other `tests/test_*.py` files exercise FastAPI routes and domain contracts. Detection tests use a fake detector unless the opt-in real-weight test is explicitly run.
- `tests/e2e/test_web_ui.py` drives the Drawing UI against controlled API fixtures and checks form fields, response rendering, geometry actions and exports.
- `tests/e2e/test_ocr_studio.py` and `tests/test_ocr_studio_api.py` cover OCR page interactions and OCR service contracts.
- `tests/e2e/test_navigation_ux.py` checks Settings navigation/layout, page shell and narrow viewports. The Settings section index has been removed; the test should assert that none is rendered.
- `tests/e2e/test_every_static_page.py` and the Pages workflow audit stylesheet and generated-page links.
- The Windows installer workflow builds and exercises installer recovery on a Windows runner. A clean-machine desktop launch and real detector/OCR accuracy check still require separate validation.

A passing static preview test is not a live backend test: GitHub Pages deliberately has no FastAPI service.
