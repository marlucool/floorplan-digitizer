# Planline changelog

This file is the source for the narrative in published GitHub Releases and in-app Settings update notes. Keep entries focused on user-visible behaviour, explain why a change matters, and use ordinary paragraphs rather than a list of pull request titles.

## [0.1.3] - 2026-12-01

Planline now opens into a clearer Projects workspace with a compact horizontal application header instead of a persistent desktop sidebar. Projects provides direct entry points to Drawing and to saved local project files, while recent history remains metadata-only. The same layout direction carries through Drawing, OCR Studio and Documentation, with responsive navigation on smaller screens. Settings is now a straightforward single-column page without a second sticky section navigator.

The Documentation library has been reorganised around user guides and engineering references. Its architecture overview now describes the actual application layers, the boundary between pixel coordinates and verified dimensions, and the limits of automated reconstruction. A separate frontend/backend integration contract maps the Drawing, OCR Studio, Projects and Settings interfaces to their local FastAPI endpoints, request payloads, response data and verification tests.

The Drawing workspace continues to support scan and selected-PDF ingestion, candidate wall and dimension detection, manual transcription, explicit unit handling, dimension-line association and review-gated geometry. Optional local OCR remains a suggestion rather than an authority: dimensions and associations require human confirmation before they can affect a wall draft. OCR Studio provides verified crop datasets, source- and writer-aware splits, quality audits, local fine-tuning jobs and held-out benchmarks; these tools do not claim validated accuracy on representative customer plans.

The Windows desktop updater continues to check stable GitHub Releases and verify installer checksums before installation. Release notes are now sourced from this versioned changelog and shown in Settings with paragraph breaks preserved. GitHub's automatically generated list of pull-request titles is disabled for Planline releases; the release workflow requires at least two explanatory prose paragraphs for the tag being published. GitHub Pages remains a static UI preview: local image/project editing, manual geometry and SVG export work in-browser; live analysis, OCR, training and backend DXF/DWG exports require the installed local application.
