# Planline changelog

This file is the source for the narrative in published GitHub Releases and in-app Settings update notes. Keep entries focused on user-visible behaviour, explain why a change matters, and use ordinary paragraphs rather than a list of pull request titles.

## [0.1.2] - 2026-11-29

Planline now opens into a Projects dashboard and provides a clearer route into the Drawing workspace, OCR Studio, Settings and its documentation library. The interface uses a shared dark-first application shell and a more consistent responsive layout. Projects history stores file metadata only; opening a saved project still requires the user to select their local project file.

The Drawing workspace can analyse raster plans and selected PDF pages, show candidate wall and dimension regions, and support manual review of complete dimension text. Optional local PaddleOCR can suggest readings from dimension crops, while unit interpretation, line-to-span association and dimension checks retain ambiguous results for human confirmation. Verified measurements can feed the constrained wall-edge draft workflow, but the application does not silently turn OCR suggestions or uncertain geometry into trusted CAD output.

OCR Studio provides a local crop editor and verified-label dataset workflow, including import/export, quality checks, source- and writer-aware splits, fine-tuning job orchestration and held-out benchmarking. These tools make the data workflow usable; they do not claim that a recogniser has been validated on representative customer drawings. The Windows desktop installer provisions Planline's private Python runtime, and Settings can check stable GitHub Releases and prepare a checksum-verified installer update.

The application exports supported editable geometry to SVG and DXF, with optional DWG conversion when the separate ODA File Converter is installed. Automatic full-plan reconstruction, complete wall topology, reliable diagonal-wall handling and construction-certified measured output remain outside this release. GitHub Pages provides a static interface preview only; real drawing processing, OCR, training and exports run through the installed local application.
