# Planline Studio — Design System

Status: active visual direction for the Planline Studio redesign.
Product: local-first desktop application for turning scanned 2D floor plans into reviewable and editable CAD geometry.
Primary platform: desktop WebView backed by the local FastAPI application; responsive browser layout is a secondary surface.
Design process: UI UX Pro Max workflow, adapted to the detected stack (semantic HTML, shared CSS, vanilla JavaScript) and the product's drafting-first use case.

## Product thesis

Planline should feel like a focused architectural drafting instrument, not an admin dashboard and not an AI chatbot. The drawing is the product. Every screen should help the user move from a source plan to evidence-backed, editable geometry without implying that uncertain detections are already measurements.

## Visual direction

**Drafting studio / technical editorial.**

- Graphite application chrome with warm, paper-like drawing surfaces.
- A warm orange action accent paired with teal for focus and progress, following the productivity-tool palette; success, warning and danger remain semantically distinct.
- A restrained, high-contrast interface with precise borders and small amounts of elevation.
- Space Grotesk for headings, DM Sans for readable interface copy, and IBM Plex Mono for dimensions, file metadata, identifiers and technical state.
- The source drawing canvas is the lightest and most visually dominant surface in the Drawing workspace.
- Use floor-plan linework as a real product visual, not as decorative page wallpaper.
- The Dashboard is a project launchpad, not a metrics dashboard. Avoid empty KPI cards, oversized paragraphs and generic SaaS card grids.
- OCR Studio prioritises the crop queue, annotation canvas and transcription. Training is clearly secondary.
- Settings is grouped by task and state, not presented as a long undifferentiated form.

## Tokens

Implemented in web/planline-studio.css. The existing styles.css remains the compatibility layer for legacy interaction components while the visual migration proceeds.

| Role | Dark | Light |
| --- | --- | --- |
| App background | #111820 | #f1f0eb |
| Primary surface | #19232c | #fffefa |
| Secondary surface | #202d37 | #f7f5ef |
| Raised surface | #263540 | #eeece4 |
| Primary text | #f2f0e9 | #202a31 |
| Secondary text | #a5b2b8 | #5d6b72 |
| Action accent | #f2a365 | #ea580c |
| Focus / progress teal | #43cbb8 | #0d9488 |
| Drawing canvas | #e9e6dc | #e8e5db |
| Drawing linework | #293943 | #293943 |
| Success | #a8d6b4 | #286b46 |
| Warning | #e9c17e | #94601b |
| Danger | #e58e82 | #a64036 |

## Layout and density

- Desktop workspace rail: 248px, fixed and persistent.
- Main content: fluid width, maximum 1600px, 24–64px gutters.
- Drawing workbench: source and tool panel around 290–340px; drawing canvas takes the remaining width.
- Dashboard: clear primary action, compact local-service state, one prominent drawing launch surface, then recent projects.
- OCR Studio: dataset controls remain discoverable; crop editor gets the dominant working area.
- Mobile: 64px compact header, expandable navigation, one-column workspaces and no page-level horizontal scrolling.
- Spacing follows a 4px base rhythm; use 8/12/16/24/32/40px as the main steps.
- Controls have visible labels, minimum 38px visual height and 44px preferred touch targets.
- Motion is restrained (roughly 140–180ms), with reduced-motion support.

## Interaction and accessibility

- Maintain semantic anchors for navigation and buttons for actions.
- All icon-only controls require accessible names.
- Keyboard focus must remain visible and high contrast.
- Primary action and active navigation state must be unambiguous.
- Status is never conveyed by colour alone.
- Inputs have visible labels and inline validation/status.
- Keep zoom and text resizing available; avoid fixed page widths.
- Test 320, 360, 390, 520, 760, 900, 1024, 1280 and 1440px in both themes.
- Test the actual FastAPI-backed desktop routes and the static GitHub Pages preview separately. The preview must clearly disclose that it is static and must not imply that local OCR, training, upload or export works there.

## Anti-patterns to avoid

- Generic SaaS dashboard metrics or decorative statistic tiles.
- Olive-on-charcoal low-contrast styling and small all-caps essential instructions.
- Multiple competing navigation systems or inconsistent page shells.
- Oversized hero copy that pushes the drawing below the fold.
- Excessive pill shapes, gradients, glass effects, glow or decorative shadows.
- Emoji in place of icons.
- Tiny body text, hidden focus rings, hover-only actions or ambiguous disabled states.
- Fake preview interactions that imply a connected backend.
- Treating detector scores or unverified OCR output as measured geometry.

## Migration plan

1. Establish the shared visual tokens, shell and typography without changing application behavior.
2. Migrate Dashboard, Drawing, OCR Studio and Settings, retaining their existing DOM IDs and JavaScript contracts.
3. Bring generated Documentation and Architecture pages into the same shell.
4. Add browser regression coverage for route parity, responsive overflow, keyboard access, both themes and static-preview disclosure.
5. Validate the native desktop WebView against the FastAPI server before considering the previous UI branch superseded.
