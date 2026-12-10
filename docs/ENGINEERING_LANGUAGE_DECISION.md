# Engineering language decision

**Status:** Accepted for the current architecture  
**Decision date:** 2026-12-05  
**Scope:** Planline desktop application, local API, computer-vision pipeline and browser UI

## Decision

Keep **Python as the application and computer-vision backend**, keep the existing browser interface in **JavaScript for now**, and adopt **TypeScript incrementally for new or substantially refactored browser modules** once a repeatable build/type-check step is in place.

Do not rewrite the application wholesale in Rust, C++, Go, Java or C#.

This is a deliberate hybrid architecture, not a language contest. The best language is the one that fits each boundary and can be shipped, tested and maintained reliably.

## Why a full Rust rewrite is the wrong move today

Planline's high-risk and technically specialised work is image processing, model inference, OCR training/evaluation and geometric constraint solving. The current application already depends on Python-native libraries including PyTorch, torchvision, OpenCV, NumPy, Ultralytics, PaddlePaddle/PaddleOCR and PyMuPDF.

Replacing that stack with Rust would not remove the need for the model runtimes. It would add bindings, duplicated data models, packaging work and another failure boundary while providing no demonstrated end-user speed improvement. The current bottleneck has not been established by profiling.

Rust remains a strong option for a future, isolated CPU-bound component if profiling shows a meaningful bottleneck and a stable interface can be defined. It should not own model inference or become a second application backend by default.

## Language comparison

| Option | Where it fits | Advantages | Costs / risks | Decision |
|---|---|---|---|---|
| Python | API, image processing, OCR, model integration, evaluation and geometry orchestration | Direct compatibility with the existing ML/CV ecosystem; rapid iteration; strong scientific tooling | Dynamic typing; packaging and runtime size need discipline | **Keep as the core backend** |
| TypeScript | Browser UI, API contracts and complex interaction state | Static checking, safer refactors, strong browser tooling, no new runtime language in the browser | Requires a compiler/build step and a staged conversion of the large existing UI | **Adopt incrementally** |
| JavaScript | Existing browser UI and small standalone scripts | No compile step; works directly in the static preview and FastAPI-served app | Weaker guarantees in a large stateful UI | **Keep existing modules working; avoid a risky one-shot rewrite** |
| Rust | A measured, isolated CPU-intensive library | High performance, memory safety, good native-library potential | FFI, cross-platform builds, packaging and maintenance overhead | **Only after profiling proves the need** |
| C/C++ | Native image-processing or model-runtime internals | Mature CV and native-performance ecosystem | Memory-safety risk, ABI/build complexity, harder distribution | Do not introduce as an application rewrite |
| Go | Network services and deployment utilities | Simple static binaries, concurrency and operational tooling | Less direct fit for the current ML stack; would duplicate API/backend responsibilities | Not selected |
| Java / C# | Large enterprise desktop/service applications | Mature application frameworks and tooling | Would require replacing or bridging the existing Python ML runtime and desktop shell | Not selected |

## Architecture boundaries

1. **Python owns domain and ML operations.** Detection, OCR, dimension parsing, association, constraint solving, backend DXF export and the local FastAPI API remain in Python.
2. **The browser owns presentation and local project interaction.** Drawing overlays, review controls, navigation, settings, OCR Studio UI, `.planline` save/open and SVG export remain browser code. Browser modules must call documented API contracts rather than reimplement backend domain decisions.
3. **TypeScript is the target for new UI modules.** Introduce it alongside JavaScript, not through a flag-day conversion of the 235 KB drawing-workspace script. Migrate modules when they are extracted into cohesive units and can be checked independently. The shared theme/navigation controller, recent-project handoff, Projects dashboard and Settings controller are now migrated: `web/theme.ts`, `web/recent-projects.ts`, `web/dashboard.ts` and `web/settings.ts` are the typed sources; their `.js` counterparts remain the browser runtime assets. Shared browser/API response contracts live in declaration-only `web/api-types.d.ts`. CI uses pinned TypeScript 5.9.3 with `tsconfig.json` to type-check all four runtime modules against those shared contracts and verify generated output parity.
4. **Python schemas remain authoritative at the API boundary.** Keep request/response validation in Pydantic and publish or test matching browser-side types so API drift is caught.
5. **Native acceleration is evidence-driven.** Profile representative real drawings first. If a hot path is found, isolate it behind a narrow interface and compare an optimised Python/OpenCV implementation with a Rust or native alternative before adopting it.

## Migration sequence

- [x] Record the language decision and the reasons against a wholesale Rust rewrite.
- [ ] Split the drawing-workspace JavaScript into cohesive modules before attempting a broad TypeScript conversion.
- [ ] Define explicit request/response types for the drawing, OCR Studio, project and export APIs.
- [x] Add a pinned TypeScript compiler and a CI type-check step; keep the static GitHub Pages preview and desktop packaging outputs reproducible.
- [x] Migrate the shared theme/navigation controller, recent-project handoff, Projects dashboard and Settings controller incrementally; keep generated `.js` files as runtime assets consumed by the desktop app and static preview.
- [ ] Convert new/refactored UI modules to TypeScript incrementally, with browser regression coverage for each migrated module.
- [ ] Profile representative scans and real model workloads before considering Rust/native acceleration.

## Acceptance criteria

A language change is successful only if it improves maintainability or measured performance without degrading:

- Windows installer reliability and offline/local operation;
- the static Pages preview and pull-request previews;
- Python model and OCR compatibility;
- project-file compatibility and user data preservation;
- browser accessibility, responsive behaviour and test coverage.

A rewrite that merely changes syntax or adds another runtime is not an improvement.
