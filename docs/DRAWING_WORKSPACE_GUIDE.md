# Drawing workspace guide

Planline is a local-first 2D floor-plan workspace. It helps you inspect a scanned plan, verify written dimensions and create editable geometry. A detected region is only a candidate; it is not a confirmed measurement or finished CAD wall.

## 1. Start a drawing

Open **Projects** and choose **New drawing**, or open **Drawing** from the workspace navigation.

In the source panel, drop an image or PDF onto the import area, or browse for a file. Supported inputs include PNG, JPG/JPEG, WEBP, TIFF and PDF. PDFs can be analysed one page at a time.

To reopen a saved project, use **Open project…** and select a **.planline** file. A project restores its source drawing, analysis, review state, dimension associations, scale and editable geometry.

## 2. Analyse the plan

Choose **Analyse drawing** after selecting a source. Planline displays candidate wall regions, dimension lines and dimension-value regions on the drawing.

The detector score describes the detector's candidate confidence. It is not a probability that a wall or measurement is correct.

Use the class filter, search and sort controls to find a candidate. Selecting a row locates that region on the canvas. The source drawing remains the reference for every decision.

## 3. Read and verify dimensions

Open **Read and verify dimensions** below the candidate list. Check each OCR suggestion against the drawing and correct the transcription where necessary.

A dimension is not verified just because OCR produced text. Confirm the characters, units and dimension-line association yourself. Then inspect the proposed wall-span pair and confirm only the geometry that matches the source drawing.

Dimensions without a written unit need an explicit drawing-unit choice and review. Ambiguous number formats are not silently converted.

## 4. Create editable geometry

Use **Scale & geometry tools** when you are ready to draft. It is the full-width panel **below the drawing canvas and candidate review**, not inside the narrow import sidebar. Select **Draft geometry** in the four-step strip at the top of Drawing to jump there and open it.

Open it once: calibration, wall editing, room outlines, dimension comparisons and export controls are all shown together in the expanded section. You do not need to find a second disclosure inside it.

A dimension-scaled wall draft requires confirmed horizontal and vertical measurements with confirmed wall matches. Generated wall edges remain editable draft geometry. Review the draft against the source plan before using it.

Manual tools are available for drawing and selecting wall segments, moving endpoints, creating room outlines and removing incorrect geometry. Room area is only shown in square metres when a scale is available. A geometric wall length based on a manually supplied scale is labelled as unverified.

## 5. Save and export

Choose **Save project** in the drawing toolbar to create a local **.planline** file. It contains the source drawing, analysis and review state, dimension information and editable geometry. Choose a location you can find again.

Planline does not automatically save drawing changes. The **Recent files** list on Projects stores filenames and opening times; it does not store a second copy of the project or automatically reopen the original file. Use **Locate file…** to select the original project again.

Use the geometry export tools for SVG or DXF. DXF contains editable entities on separate layers. DWG export requires the optional local ODA File Converter. Review exported CAD geometry in a CAD application before relying on it for downstream work.

## Keyboard shortcuts

| Shortcut | Action |
| --- | --- |
| **Ctrl+O / Cmd+O** | Import an image or PDF |
| **Ctrl+Shift+O / Cmd+Shift+O** | Open a saved .planline project |
| **Ctrl+S / Cmd+S** | Save the analysed project |
| **Ctrl+Enter / Cmd+Enter** | Analyse the selected source |

Application shortcuts are ignored while typing in a form field. Disabled actions remain unavailable until their prerequisites are met.

## A careful review workflow

1. Keep the source scan visible while checking candidates.
2. Correct OCR text and units before confirming a dimension.
3. Confirm the dimension line and wall-span association against the drawing.
4. Check scale and generated geometry before export.
5. Save the .planline project after meaningful review or geometry changes.
6. Treat every automated suggestion as a draft until you have checked it.
