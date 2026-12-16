# Planline v0.1.3 — A more complete workspace for turning plans into CAD-ready geometry

Planline is a local-first desktop application for working with scanned and hand-drawn floor plans. It brings drawing review, dimension interpretation, geometry editing and OCR dataset work into one place—while keeping important decisions visible and under your control.

This release brings the **Planline Studio redesign** onto the main application and consolidates the latest drawing, project, OCR and installer improvements. It is intended to be installed and tried as a real Windows desktop application, not just viewed as a static website preview.

**[Download Planline for Windows](https://github.com/marlucool/floorplan-digitizer/releases/tag/planline-v0.1.3)** · **[Open the interactive UI preview](https://marlucool.github.io/floorplan-digitizer/)** · **[Browse the documentation](https://marlucool.github.io/floorplan-digitizer/documentation/)**

---

## From a scanned plan to editable work

Planline starts with the drawing you already have. It helps you inspect detected regions, read and verify dimensions, relate those dimensions to wall spans, and build editable geometry from reviewed information.

| Example drawing | Example processed output |
| --- | --- |
| ![Example floor-plan input](https://raw.githubusercontent.com/marlucool/floorplan-digitizer/main/docs/input.jpg) | ![Example floor-plan output](https://raw.githubusercontent.com/marlucool/floorplan-digitizer/main/docs/output.png) |

The examples illustrate the drawing-processing workflow. They are not a claim that every plan can be converted automatically or without review.

## What's new in v0.1.3

### Planline Studio

The desktop application now opens into a redesigned workspace rather than dropping you into a single-purpose tool.

- **Dashboard:** a clearer starting point for projects and the main workspaces.
- **Drawing:** a dedicated workspace for opening plans, inspecting detections, reviewing dimensions and editing geometry.
- **OCR Studio:** a separate workspace for managing dimension crops, verified labels, datasets and training jobs.
- **Settings:** a consolidated place for application preferences and update information.
- **Documentation:** a browsable in-app documentation library, with the engineering roadmap and workflow guides easier to find.
- **Responsive navigation:** updated navigation, keyboard order, canvas scrolling and layout behaviour across desktop and smaller screens.
- **Theme support:** dark mode by default, with theme-aware controls and contrast.

### Drawing review and geometry

The drawing workflow is designed around reviewable suggestions—not silent guesses.

- Inspect wall, dimension-line and dimension-value detection regions on the source drawing.
- Review OCR suggestions and correct dimension text before treating it as verified.
- Associate dimension values with candidate wall spans, with explicit reviewer confirmation.
- Use drawing-wide units when a dimension has no written unit, while keeping that assumption visible.
- Check dimension chains and review a proposed remainder when exactly one segment is missing.
- Build and inspect a global network of reviewed dimension constraints, including disconnected groups and contradictions.
- Generate editable wall-edge drafts from confirmed axis-aligned wall detections and reviewed horizontal/vertical dimensions.
- Review possible endpoint joins individually, with undo, before using joined geometry to create room polygons.
- Draw and edit walls and room boundaries manually, then export supported geometry to DXF.

### OCR Studio and local training

Planline includes tools for building and evaluating a project-specific collection of handwritten dimension samples.

- Create and curate dimension crops from drawings.
- Maintain verified labels and correct saved samples.
- Import and export crop datasets.
- Create source-, writer- and image-aware dataset splits to reduce leakage between training and evaluation.
- Audit dataset quality, duplicate images, conflicting labels and character coverage.
- Run local PaddleOCR recognition when the runtime is available.
- Fine-tune supported PP-OCRv5 models and evaluate them against a held-out test split.

OCR predictions remain suggestions until checked. A detector score is not a measurement-confidence score.

### Windows installation and recovery

The Windows installer packages the application into a single installer executable and provisions Planline's private runtime. It includes installation recovery checks and keeps OCR data outside the application directory so normal application updates do not overwrite a user's crop collection.

## What Planline can—and cannot—do today

Planline is a review-assisted digitisation workbench. It is not yet a one-click, unattended floor-plan-to-certified-CAD converter.

**Available now**
- Import common raster drawings and multi-page PDFs.
- Inspect detection regions and dimension crops.
- Review OCR text and dimension-to-wall associations.
- Calibrate scale manually or derive candidate axis scales from confirmed dimensions.
- Edit walls and room polygons.
- Save and restore portable Planline projects.
- Export supported manual and reviewed geometry to DXF.
- Curate OCR datasets and run local recognition/training workflows.

**Still in development**
- Fully automatic and reliable dimension-to-wall association for arbitrary drawings.
- Robust handling of rotated and diagonal geometry.
- Complete automatic wall topology and room reconstruction.
- Automatic door/window classification and full opening geometry.
- Certified measured output without human verification.

Treat generated geometry as a draft. Check dimensions, units, wall relationships and exported CAD in your normal review process before relying on it for downstream work.

## Install on Windows

1. Download **Planline-Setup.exe** from the Assets section below.
2. Run the installer and follow the setup steps.
3. Choose the available runtime option and install Planline.
4. Launch Planline from the Start menu or desktop shortcut.

The installer provisions the application's private runtime; a separate system Python installation is not required. OCR recognition depends on the local runtime and model assets being available. If GPU acceleration is unavailable, use the CPU runtime option.

**Your OCR crop and label data is stored separately from the application installation.** Review the installer prompts before choosing to remove application data during uninstall.

## Release details

- **Version:** 0.1.3
- **Tag:** `planline-v0.1.3`
- **Platform:** Windows x64
- **Installer:** `Planline-Setup.exe`
- **Source commit:** the main-branch release commit for this version

### Verification

The Windows installer workflow runs the installer recovery self-tests, checks that the packaged source contains the required Planline application files, and publishes a SHA-256 checksum manifest alongside the installer. Verify the downloaded installer against `checksums.txt` if you need to confirm file integrity.

---

Planline is evolving toward a workflow where the drawing, dimensions and resulting geometry stay connected and reviewable. This release makes that workflow substantially easier to navigate and test in the desktop application.
