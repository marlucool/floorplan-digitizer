/* Static Planline UI preview. Included only in the GitHub Pages build. */
window.PLANLINE_PREVIEW = true;
document.documentElement.dataset.planlinePreview = "true";

(() => {
  const nativeFetch = window.fetch.bind(window);

  // The Pages site has no backend. Never return fabricated analysis results.
  window.fetch = async (input, init = {}) => {
    // fetch() accepts strings, Request objects and URL objects.
    // URL instances expose href (not Request.url), so handle each explicitly.
    const rawUrl = input instanceof URL
      ? input.href
      : input instanceof Request
        ? input.url
        : input;
    const url = new URL(rawUrl, window.location.href);
    if (!url.pathname.startsWith("/api/")) return nativeFetch(input, init);
    return new Response(JSON.stringify({
      detail: "This operation is available in the installed Planline app."
    }), {
      status: 503,
      headers: {
        "Content-Type": "application/json",
        "X-Planline-Preview": "static-preview"
      }
    });
  };

  window.addEventListener("DOMContentLoaded", () => {
    // The static preview banner is the only backend/runtime notice. Remove
    // local-service indicators from every shared header without hiding the
    // page-context label (Projects, Drawing, OCR Studio, Settings or Docs).
    const headerMeta = document.querySelector(".top-meta");
    if (headerMeta) {
      headerMeta.querySelector(".local-dot")?.setAttribute("hidden", "");
      headerMeta.querySelector(".local-dot")?.nextElementSibling?.setAttribute("hidden", "");
      headerMeta.querySelector(".divider")?.setAttribute("hidden", "");
    }

    // Older cached/generated documentation shells may still contain the old
    // Architecture workspace link. Architecture is a document, not a workspace.
    document.querySelectorAll(".top-links a").forEach((link) => {
      const label = (link.textContent || "").trim().replace(/\s+/g, " ").toLowerCase();
      const href = link.getAttribute("href") || "";
      if (label === "architecture" || /(?:^|\/)architecture(?:\.html|\/?(?:[?#]|$))/.test(href)) {
        link.remove();
      }
    });

    // Older trusted Pages builds still emit these routes. Make them aliases of
    // the canonical Documentation article, never independent Architecture pages.
    const legacySuffixes = [
      "architecture.html",
      "architecture.md/index.html",
      "documentation/PLANLINE_ARCHITECTURE.md.html"
    ];
    const legacySuffix = legacySuffixes.find((suffix) =>
      window.location.pathname.endsWith(suffix)
    );
    if (legacySuffix) {
      const siteRoot = window.location.pathname.slice(0, -legacySuffix.length);
      window.location.replace(
        siteRoot + "documentation/ARCHITECTURE.md.html" +
        window.location.search + window.location.hash
      );
      return;
    }

    // The trusted legacy builder needs the compatibility source file to exist,
    // but its catalogue entry is not a second Architecture page.
    document.querySelectorAll(
      'a.documentation-file[href*="PLANLINE_ARCHITECTURE.md.html"]'
    ).forEach((item) => {
      const group = item.closest(".documentation-group");
      item.remove();
      if (!group) return;
      const remaining = group.querySelectorAll(".documentation-file").length;
      const count = group.querySelector(".documentation-group-heading span");
      if (count) count.textContent = remaining + " files";
      if (!remaining) group.remove();
    });

    const banner = document.createElement("aside");
    banner.className = "planline-preview-banner";
    banner.setAttribute("role", "status");
    banner.setAttribute("aria-label", "Static preview notice");
    const label = document.createElement("strong");
    label.textContent = "STATIC DESKTOP PREVIEW";
    const message = document.createElement("span");
    message.textContent =
      "GitHub Pages · local editor only. No backend is connected. Manual drawing, scale references and SVG export work in your browser; AI analysis, OCR, training, backend CAD exports and live updates require the installed app.";
    banner.append(label, message);
    document.body.prepend(banner);

    const syncPreviewOffset = () => {
      document.documentElement.style.setProperty(
        "--preview-banner-height",
        Math.ceil(banner.getBoundingClientRect().height) + "px"
      );
    };
    syncPreviewOffset();
    if ("ResizeObserver" in window) new ResizeObserver(syncPreviewOffset).observe(banner);
    window.addEventListener("resize", syncPreviewOffset, { passive: true });

    // The preview supports browser-local editing only. These controls never
    // call the backend: open/save .planline, image selection, manual geometry,
    // two-point scale references and SVG linework export. API-backed actions
    // (analysis, OCR, training, DXF/DWG conversion and updates) stay disabled.
    const localImageInput = document.querySelector("#fileInput");
    if (localImageInput) localImageInput.accept = ".png,.jpg,.jpeg,.webp,.tif,.tiff";

    const localEditorControls = new Set([
      "fileInput", "projectInput", "openProject", "saveProject",
      "dashboardOpenProject", "recentProjectInput",
      "exportReview", "exportGeometry",
      "drawWallTool", "drawRoomTool", "finishRoom", "cancelRoom",
      "deleteRoom", "clearRooms", "selectWallTool", "undoWall",
      "deleteWall", "clearWalls",
      "startCalibration", "applyCalibration", "clearCalibration",
      "calibrationDistance", "calibrationUnit",
      "overlayToggle", "zoomIn", "zoomOut", "fitView",
      "removeFile", "geometrySnap", "clearRecentProjects"
    ]);
    document.querySelectorAll("input, select, textarea, button").forEach((control) => {
      if (
        control.id === "themeToggle" ||
        control.id === "documentationSearch" ||
        control.id === "documentationSearchClear" ||
        control.id === "documentationSidebarSearch" ||
        localEditorControls.has(control.id) ||
        control.classList.contains("nav-menu-toggle") ||
        control.classList.contains("view-nav-button") ||
        control.classList.contains("recent-project-open")
      ) return;
      control.disabled = true;
    });

    const dropzone = document.querySelector("#dropzone");
    if (dropzone) {
      dropzone.style.pointerEvents = "";
      dropzone.removeAttribute("aria-disabled");
      if (!dropzone.hasAttribute("tabindex")) dropzone.setAttribute("tabindex", "0");
    }
    document.querySelector(".privacy-note")?.setAttribute("hidden", "");
  });
})();
