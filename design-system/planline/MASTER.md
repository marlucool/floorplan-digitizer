# Planline design system

Status: active specification for the PR #80 workspace redesign.
Product: local-first desktop application for 2D floor-plan digitising, review and OCR dataset curation.
Platform: desktop-first web UI embedded in the desktop application, with responsive browser layouts.

## Design direction

**Technical editorial / drafting console.** Combine Swiss-style hierarchy and restrained technical typography with a calm CAD workspace. The application should feel like a purpose-built desktop tool, not a generic SaaS admin dashboard.

- Dark-first, low-glare working surfaces; light mode remains fully supported.
- Flat, precise surfaces with subtle elevation only where it communicates grouping.
- Strong typographic hierarchy; use generous headline scale and readable body copy.
- Compact persistent workspace navigation on desktop; accessible collapsible navigation on narrow screens.
- Functional density: prioritize the drawing, current task, review state and next action. Avoid decorative KPI cards and filler copy.
- Use drafting-grid imagery only inside actual canvas/preview contexts, not as a page-wide texture.
- Preserve local-first privacy and never imply that static GitHub Pages previews perform real processing.

## Tokens

The canonical implementation lives in `web/styles.css`. Do not introduce a competing token file or page-specific palette.

| Role | Dark | Light |
| --- | --- | --- |
| App background | `#101713` | `#f3f5f1` |
| Primary surface | `#171f1a` | `#ffffff` |
| Raised surface | `#202a23` | `#fafcf9` |
| Primary text | `#edf2ed` | `#202a22` |
| Secondary text | `#a6b3a8` | `#5f6d61` |
| Accent | `#a9cda3` | `#527c55` |
| Accent strong | `#8fbd88` | `#3f6944` |
| Borders | `#2d3b31` | `#dce4dc` |

- Typography: Manrope for interface and headings; DM Mono only for technical identifiers, statuses and compact metadata.
- Spacing: 4px base rhythm; common steps 8, 12, 16, 24, 32, 40.
- Corners: 6–9px for controls and workspace panels; avoid excessive pill shapes.
- Motion: 120–180ms state transitions; honor `prefers-reduced-motion`.
- Controls: minimum 38px visual height, 44px preferred for primary touch targets.

## Application shell

- Desktop: fixed 232px navigation rail; brand and local-service context at top, workspace links grouped in the rail, theme control anchored at the bottom. Main content occupies the remaining viewport without being obscured.
- Tablet: compact rail with reduced gutters; navigation labels remain readable.
- Mobile: 58px top bar and an explicit menu button; the navigation opens as a vertical panel. No page-level horizontal scrolling.
- Every primary page shares the same active navigation state, theme control, focus treatment and surface tokens.
- Keep Documentation and Architecture inside the same application shell and typography system.

## Page hierarchy

### Dashboard
1. One clear primary action: start/open a drawing.
2. Local application health and model readiness, with a useful refresh action.
3. Recent projects, clearly distinguishing file metadata from project contents.
4. Secondary links to OCR Studio, Settings and documentation.
5. Remove duplicate descriptions and explanatory filler.

### Drawing workspace
1. The source plan and drafting canvas are the visual centre.
2. Import, clean-up and detection controls belong in a compact task panel.
3. Dimension associations and geometry are reviewed as explicit, reversible steps.
4. Keep advanced controls available but subordinate; never hide essential drawing/review state.
5. Make zoom, pan, selection, undo and keyboard focus discoverable.

### OCR Studio
1. Dataset selection and verified crop annotation are primary.
2. Sample queue, crop canvas and transcription should be visible together on wide screens.
3. Training is optional and secondary; running or interrupted jobs automatically reveal their status and controls.
4. Distinguish saved, verified and unverified samples using both text and visual state.

### Settings and documentation
- Group settings by purpose; make current values and status obvious.
- Theme changes apply immediately and persist across workspaces.
- Updates show source, current version, release state and integrity verification.
- Documentation uses readable line lengths, a real navigation index and in-page anchors.

## Interaction and accessibility

- Semantic links for navigation; buttons for actions; every icon-only control has an accessible name.
- Visible keyboard focus, logical tab order, Escape support for dismissible menus, and no keyboard traps.
- Normal text contrast target: WCAG AA (4.5:1); large text and controls must remain distinguishable in both themes.
- Never use color alone to communicate status.
- Respect reduced motion; preserve browser zoom and text resizing.
- Test at 320, 360, 390, 520, 760, 900, 1024, 1280 and 1440px.
- Test all primary routes in both themes and verify there is no clipped content or page-level overflow.

## Anti-patterns

- Generic dashboard metric tiles with no user decision attached.
- Large hero paragraphs that push the real workspace below the fold.
- Tiny all-caps labels used for essential instructions.
- Page-specific hard-coded palettes or a second token system.
- Unnecessary gradients, glass effects, glow, excessive shadows or rounded pill controls.
- Decorative icons replacing meaningful labels.
- Fake preview interactions that imply backend functionality.
- Appending cascade overrides instead of correcting shared component rules.
