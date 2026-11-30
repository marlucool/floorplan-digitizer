# Planline UI system

Status: active implementation specification for the current Planline interface.
Product: local-first desktop application for reviewing scanned 2D residential floor plans and creating editable CAD geometry.
Primary surface: desktop WebView backed by the local FastAPI application.

## Product interaction model

Planline is a drafting instrument. The drawing is the main work surface; the interface should never make the user navigate an admin dashboard before reaching it.

- **Projects** is a launch point for starting a drawing or reopening a selected `.planline` file. Recent history is metadata-only until a durable project library exists; the interface must not imply that Planline has copied or stored those projects for the user.
- **Drawing** keeps the source controls, canvas, and review context in one workbench. The canvas gets the largest available area. Saving, zoom, and fit controls remain near the canvas. Advanced calibration, geometry, and image cleanup stay available but secondary until needed. The Advanced tools disclosure sits below the drawing canvas and candidate review, spans the full workspace width, and must reveal its complete content in normal page flow. Do not put it inside the narrow import sidebar, a second nested accordion or a fixed-height nested scroller. The four-step Drawing strip and Projects workflow links must open any ancestor disclosure and scroll the destination into view.
- **OCR Studio** is for verified crop annotation and dataset work. It must clearly communicate that model training is optional.
- **Settings** contains application preferences, local runtime state, and update controls.
- **Documentation** is user-facing help. Engineering architecture notes belong in the documentation catalogue, not the primary workspace navigation.

## Copy and information density

- Prefer action labels, status, and compact field labels over explanatory paragraphs.
- Do not repeat the same workflow in the page title, a banner, a card, and a second set of instructions.
- Keep helper text only where it changes a user's decision or prevents a consequential mistake.
- Put longer explanations, caveats, and examples inside a disclosure or Documentation.
- Empty states should offer one clear next action and occupy only the space their content needs.
- Use one short sentence at most for first-run guidance; avoid multi-card tutorials on the Projects page.

## Visual system

The canonical application shell, design tokens, responsive rules, feature-control styles, and page layouts are consolidated in `web/planline-ui.css`. The shell uses a compact horizontal gallery-style header; Projects uses a responsive visual tile grid with clearly identified file metadata rather than pretending to show stored drawing thumbnails. `web/styles.css`, `web/product-shell.css` and `web/planline-studio.css` remain as legacy assets only; current pages and generated documentation must not load them. Do not add another stylesheet layer.

- Dark is the default theme. Light mode remains fully supported.
- Use restrained technical styling: graphite surfaces, warm paper canvas, clear borders, and a limited orange action accent with teal focus/progress.
- Interface text uses system font stacks so the desktop application does not require an external font service.
- Use semantic button and link elements. Every icon-only control must have an accessible name.
- Controls should have clear labels, visible focus, and comfortable hit areas.
- State is conveyed with text as well as colour.
- Respect reduced-motion settings and browser zoom.
- Keep horizontal scrolling inside specific data tables or code blocks, never on the page.

## Layout rules

- Compact horizontal top navigation with a responsive menu on narrow screens.
- Drawing layout: compact source/task panel beside a dominant canvas; review content stays attached to the drawing workbench.
- Projects hierarchy: New drawing and Open project first, a compact local-service indicator, then a responsive gallery of recently opened file tiles. Tile artwork is a generic drafting motif, not a preview of the actual file.
- OCR layout: dataset and annotation actions in the left column, crop editor and sample list in the main column; optional training below.
- Narrow screens: compact top navigation, vertical workspaces, no page-level horizontal overflow. In Drawing, keep source selection and Analyse first, then the canvas and detection review, with advanced tools after the work surface.

## Product integrity

- A static Pages preview is illustrative only. It must disclose that uploads, OCR, training, local files, and exports are disabled.
- Detector scores are not measurement confidence.
- OCR suggestions are not verified until the user confirms them.
- Generated wall edges remain editable drafts; do not describe them as a finished wall network.
- DWG support is dependent on the local ODA File Converter.
- Never claim project autosave, recovery, or a persistent project library until those operations have been implemented and tested.

## Drawing shortcuts

- `Ctrl/Cmd+O`: import a drawing image or PDF.
- `Ctrl/Cmd+Shift+O`: open a saved `.planline` project.
- `Ctrl/Cmd+S`: save the current analysed project.
- `Ctrl/Cmd+Enter`: analyse the selected source.
- Ignore application shortcuts while the user is typing in a form field.

## Settings navigation

Settings uses a persistent section index for General, Appearance, Updates, and Workspaces. The index tracks the current section, stays below the compact app header on mobile, and must not create page-level horizontal overflow.

## Verification

Run the complete API and browser suites. Browser checks should cover the Projects, Drawing, OCR Studio, Settings, generated documentation, both themes, desktop navigation, mobile navigation, canvas visibility, save placement, keyboard focus, and horizontal overflow. Validate the installed desktop WebView separately from the static Pages preview.
