# Planline UI/UX workflow

Planline includes a repository-level UI review skill and an automated design-guidance job.

## Repository skill

`.agents/skills/planline-ui-review/SKILL.md` contains the Planline-specific review rules. Compatible coding agents that support Agent Skills can load it directly from the repository.

## UI/UX Pro Max design intelligence

The upstream [UI/UX Pro Max skill](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill) provides searchable design-system, product, typography, color and UX guidance. Install its current pinned CLI output into this repository with:

- Linux/macOS: `bash scripts/setup_ui_ux_skill.sh`
- Windows PowerShell: `./scripts/setup_ui_ux_skill.ps1`

The setup scripts install version 2.15.0 into `.agents/skills/ui-ux-pro-max/`. Review generated files and commit them if you want the complete searchable skill checked into the repository. The Planline-specific skill remains available even when the upstream skill has not been installed.

Useful searches:

```bash
python .agents/skills/ui-ux-pro-max/scripts/search.py "desktop floorplan drafting application" --design-system -p "Planline"
python .agents/skills/ui-ux-pro-max/scripts/search.py "responsive navigation no horizontal overflow" --domain ux
python .agents/skills/ui-ux-pro-max/scripts/search.py "readable technical dashboard typography" --domain typography
```

## Planline product design system

`design-system/planline/MASTER.md` is the product-wide source of truth for the current desktop-app direction: technical editorial/drafting-console styling, the shared dark/light palette, desktop navigation rail, page hierarchy, accessibility requirements and anti-patterns. Read it before changing shared components. Keep implementation tokens in `web/styles.css`; the Markdown file is the design contract, not a second runtime token source.

The current PR applies that direction as a persistent desktop workspace rail, a compact mobile header/menu, and a more restrained drafting-console hierarchy. Playwright tests assert the desktop rail geometry and mobile navigation behavior.

## Automated review

The **UI/UX suggestions** GitHub Actions workflow runs for changes to UI, documentation and the review skill. It publishes design-system and responsive-UX recommendations in the Actions job summary.

The existing Playwright browser suite is the enforcement layer: it checks rendered pages and responsive navigation. Recommendations are advisory; browser regressions should be fixed before merging.

## Design principles for Planline

- One coherent app shell and shared design tokens across Dashboard, Drawing, OCR Studio, Settings and Documentation.
- Clear next actions; avoid overloading screens with explanatory text or tiny labels.
- Dark mode by default, with a working saved preference.
- Responsive navigation with a real mobile menu, not a squeezed row of links.
- No page-level horizontal overflow. Long tables and code blocks may scroll inside their own containers.
- Accessible contrast, visible focus, semantic controls and reduced-motion support.

## Current implementation guardrails

- The canonical dark-first and light theme tokens live at the top of `web/styles.css`: one `:root` block and one `html[data-theme="light"]` block. Do not add page-specific token blocks or append another competing palette.
- `web/theme.js` is the shared theme controller for every workspace. Keep its saved preference, accessible icon labels and browser `theme-color` metadata aligned with the CSS tokens.
- Dashboard recent-project history stores file names and timestamps only. Project contents remain in the user's saved `.planline` file; the short-lived Dashboard-to-Drawing handoff uses IndexedDB rather than putting drawing data in localStorage.
- OCR dataset creation, crop annotation and verification are the normal OCR Studio workflow. Model training is optional and collapsed by default; running or interrupted jobs must automatically reveal their status and controls.
- The GitHub Pages preview is intentionally static. It may demonstrate navigation, theme changes and layout, but must not imply that upload, OCR, training, project opening or backend operations work there.
- Preserve the Playwright checks for desktop/mobile layout, theme transitions, recent-project privacy and handoff, OCR training disclosure and job recovery. Update tests when intentional interactions change; do not make real controls pass by removing meaningful assertions.
