"use strict";
/* Typed Projects dashboard controller. Keep dashboard.js as the browser runtime asset. */
const $ = (selector) => document.querySelector(selector);
function errorMessage(error, fallback) {
    if (error instanceof Error && error.message)
        return error.message;
    if (typeof error === "string" && error)
        return error;
    return fallback;
}
async function refreshHealth() {
    const card = $("#healthCard");
    const dot = $("#healthDot");
    const headerDot = $("#headerHealthDot");
    const label = $("#healthLabel");
    const title = $("#healthTitle");
    const details = $("#healthDetails");
    if (!card || !title || !details)
        return;
    if (window.PLANLINE_PREVIEW === true) {
        // The banner is the sole explanation of the backend-free Pages preview.
        // Remove the local-service status row instead of replacing it with a second preview badge.
        const statusRow = $(".projects-status-row");
        if (statusRow)
            statusRow.hidden = true;
        if (headerDot)
            headerDot.hidden = true;
        if (label)
            label.hidden = true;
        $(".top-meta .divider")?.setAttribute("hidden", "");
        return;
    }
    title.textContent = "Connecting to local API";
    details.textContent = "Checking application readiness…";
    try {
        const response = await fetch("/api/health", { headers: { Accept: "application/json" } });
        if (!response.ok)
            throw new Error(`Local API returned HTTP ${response.status}`);
        const health = await response.json();
        if (health.status !== "ok")
            throw new Error("Local API is not ready");
        const detectorReady = health.detector_weights_present === true;
        const detector = detectorReady ? "detector ready" : "detector missing";
        const ocr = health.ocr_available ? "OCR ready" : "OCR runtime missing";
        const matching = health.dimension_association_available ? "dimension matching ready" : "dimension matching unavailable";
        const geometry = health.manual_geometry_available ? "manual geometry ready" : "manual geometry unavailable";
        title.textContent = "Local API is online";
        details.textContent = [health.version ? `Version ${health.version}` : "", detector, ocr, matching, geometry]
            .filter(Boolean)
            .join(" · ");
        card.dataset.state = detectorReady ? "ok" : "warning";
        if (dot)
            dot.style.background = detectorReady ? "var(--app-success)" : "var(--app-warning)";
        if (headerDot)
            headerDot.style.background = detectorReady ? "var(--app-success)" : "var(--app-warning)";
        if (label)
            label.textContent = detectorReady ? "Local services online" : "Detector model missing";
    }
    catch (error) {
        title.textContent = "Local API unavailable";
        details.textContent = `${errorMessage(error, "The local API could not be reached.")} · Start Planline again or check the installation.`;
        card.dataset.state = "error";
        if (dot)
            dot.style.background = "var(--app-danger)";
        if (headerDot)
            headerDot.style.background = "var(--app-danger)";
        if (label)
            label.textContent = "API unavailable";
    }
}
$("#refreshHealth")?.addEventListener("click", refreshHealth);
void refreshHealth();
function renderRecentProjects() {
    const list = $("#recentProjectsList");
    if (!list)
        return;
    const clearButton = $("#clearRecentProjects");
    const recent = window.PlanlineRecentProjects?.read() ?? [];
    list.replaceChildren();
    if (clearButton)
        clearButton.hidden = recent.length === 0;
    if (!recent.length) {
        const empty = document.createElement("div");
        empty.className = "recent-projects-empty";
        const icon = document.createElement("span");
        icon.className = "recent-empty-icon";
        icon.setAttribute("aria-hidden", "true");
        icon.textContent = "＋";
        const copy = document.createElement("div");
        copy.className = "recent-empty-copy";
        const title = document.createElement("strong");
        title.textContent = "No drawings yet";
        const hint = document.createElement("span");
        hint.textContent = "Start a drawing or open a saved project.";
        copy.append(title, hint);
        const action = document.createElement("a");
        action.className = "primary-button";
        action.href = window.PLANLINE_PREVIEW === true ? "drawing.html" : "/drawing";
        action.textContent = "New drawing";
        empty.append(icon, copy, action);
        list.append(empty);
        return;
    }
    recent.forEach(project => {
        const row = document.createElement("article");
        row.className = "recent-project-row";
        const cover = document.createElement("div");
        cover.className = "recent-project-cover";
        cover.setAttribute("aria-hidden", "true");
        cover.innerHTML = '<span class="cover-label">PLANLINE FILE</span><svg viewBox="0 0 180 112" focusable="false"><path d="M22 18H158V94H22Z M22 52H78V94 M78 18V52H158 M108 52V94 M78 72H108 M42 18V34H64 M124 18V36H142" /><path d="M28 24H72V46H28Z M84 58H102V88H84Z" class="cover-detail"/></svg>';
        const copy = document.createElement("div");
        copy.className = "recent-project-copy";
        const title = document.createElement("strong");
        title.textContent = project.sourceName;
        const meta = document.createElement("span");
        const date = new Date(project.openedAt);
        meta.textContent = Number.isNaN(date.getTime())
            ? project.fileName
            : new Intl.DateTimeFormat(undefined, { dateStyle: "medium" }).format(date);
        copy.append(title, meta);
        const footer = document.createElement("div");
        footer.className = "recent-project-footer";
        const fileName = document.createElement("span");
        fileName.className = "recent-project-filename";
        fileName.textContent = project.fileName;
        const open = document.createElement("button");
        open.type = "button";
        open.className = "toolbar-button recent-project-open";
        const previewMode = window.PLANLINE_PREVIEW === true;
        open.textContent = previewMode ? "Open in Drawing" : "Find file";
        open.setAttribute("aria-label", previewMode
            ? `Open ${project.fileName} in Drawing to reselect it`
            : `Find ${project.fileName} to reopen`);
        open.addEventListener("click", () => {
            if (previewMode) {
                window.location.href = "drawing.html?openProject=1";
                return;
            }
            const input = $("#recentProjectInput");
            if (input) {
                input.value = "";
                input.click();
            }
        });
        footer.append(fileName, open);
        row.append(cover, copy, footer);
        list.append(row);
    });
}
const recentInput = $("#recentProjectInput");
const openProjectButton = $("#dashboardOpenProject");
if (openProjectButton) {
    if (window.PLANLINE_PREVIEW === true) {
        openProjectButton.textContent = "Open in Drawing…";
    }
    openProjectButton.addEventListener("click", () => {
        if (window.PLANLINE_PREVIEW === true) {
            window.location.href = "drawing.html?openProject=1";
            return;
        }
        if (!recentInput)
            return;
        recentInput.value = "";
        recentInput.click();
    });
}
recentInput?.addEventListener("change", async () => {
    const file = recentInput.files?.[0];
    if (!file)
        return;
    const status = $("#recentProjectStatus");
    if (window.PLANLINE_PREVIEW === true) {
        if (status) {
            status.textContent = "The static preview does not transfer project files between pages. Open Drawing and select the project file there.";
        }
        recentInput.value = "";
        return;
    }
    if (!/\.(planline|json)$/i.test(file.name)) {
        if (status)
            status.textContent = "Choose a Planline .planline project file or its JSON export.";
        recentInput.value = "";
        return;
    }
    if (file.size > 100 * 1024 * 1024) {
        if (status)
            status.textContent = "That project exceeds Planline’s 100 MB project-file limit.";
        recentInput.value = "";
        return;
    }
    try {
        const recentProjects = window.PlanlineRecentProjects;
        if (!recentProjects)
            throw new Error("The project handoff service is unavailable. Reload Planline and try again.");
        const handoffId = await recentProjects.queueFile(file);
        const drawingPage = window.PLANLINE_PREVIEW === true ? "drawing.html" : "/drawing";
        window.location.href = `${drawingPage}?handoff=${encodeURIComponent(handoffId)}`;
    }
    catch (error) {
        if (status)
            status.textContent = errorMessage(error, "Could not prepare that project file.");
        recentInput.value = "";
    }
});
$("#clearRecentProjects")?.addEventListener("click", () => {
    window.PlanlineRecentProjects?.clear();
    renderRecentProjects();
});
renderRecentProjects();
