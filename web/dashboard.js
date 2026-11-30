const $ = (selector) => document.querySelector(selector);
async function refreshHealth() {
  const card = $("#healthCard");
  const dot = $("#healthDot");
  const headerDot = $("#headerHealthDot");
  const label = $("#healthLabel");
  if (window.PLANLINE_PREVIEW === true) {
    $("#healthTitle").textContent = "Static preview";
    $("#healthDetails").textContent = "Backend services are disabled in this preview. Run Planline locally for live application health.";
    card.dataset.state = "preview";
    if (dot) dot.style.background = "var(--app-muted)";
    if (headerDot) headerDot.style.background = "var(--app-muted)";
    if (label) label.textContent = "Static UI preview";
    $("#refreshHealth").hidden = true;
    return;
  }
  $("#healthTitle").textContent = "Connecting to local API";
  $("#healthDetails").textContent = "Checking application readiness…";
  try {
    const response = await fetch("/api/health", { headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error("Local API returned HTTP " + response.status);
    const health = await response.json();
    if (health.status !== "ok") throw new Error("Local API is not ready");
    const detector = health.detector_weights_present ? "detector ready" : "detector missing";
    const ocr = health.ocr_available ? "OCR ready" : "OCR runtime missing";
    const matching = health.dimension_association_available ? "dimension matching ready" : "dimension matching unavailable";
    const geometry = health.manual_geometry_available ? "manual geometry ready" : "manual geometry unavailable";
    $("#healthTitle").textContent = "Local API is online";
    $("#healthDetails").textContent = [health.version ? "Version " + health.version : "", detector, ocr, matching, geometry].filter(Boolean).join(" · ");
    card.dataset.state = health.detector_weights_present ? "ok" : "warning";
    if (dot) dot.style.background = health.detector_weights_present ? "var(--app-success)" : "var(--app-warning)";
    if (headerDot) headerDot.style.background = health.detector_weights_present ? "var(--app-success)" : "var(--app-warning)";
    if (label) label.textContent = health.detector_weights_present ? "Local services online" : "Detector model missing";
  } catch (error) {
    $("#healthTitle").textContent = "Local API unavailable";
    $("#healthDetails").textContent = error.message + " · Start Planline again or check the installation.";
    card.dataset.state = "error";
    if (dot) dot.style.background = "var(--app-danger)";
    if (headerDot) headerDot.style.background = "var(--app-danger)";
    if (label) label.textContent = "API unavailable";
  }
}
$("#refreshHealth").addEventListener("click", refreshHealth);
refreshHealth();


function renderRecentProjects() {
  const list = $("#recentProjectsList");
  const clearButton = $("#clearRecentProjects");
  if (!list) return;
  const recent = window.PlanlineRecentProjects?.read?.() || [];
  list.replaceChildren();
  clearButton.hidden = recent.length === 0;
  if (!recent.length) {
    const empty = document.createElement("p");
    empty.className = "recent-projects-empty";
    empty.textContent = "No recent files yet. Start a drawing or open an existing .planline project.";
    list.append(empty);
    return;
  }
  recent.forEach((project) => {
    const row = document.createElement("article");
    row.className = "recent-project-row";
    const copy = document.createElement("div");
    copy.className = "recent-project-copy";
    const title = document.createElement("strong");
    title.textContent = project.sourceName;
    const meta = document.createElement("span");
    const date = new Date(project.openedAt);
    meta.textContent = Number.isNaN(date.getTime())
      ? project.fileName
      : project.fileName + " · " + new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(date);
    copy.append(title, meta);
    const open = document.createElement("button");
    open.type = "button";
    open.className = "toolbar-button recent-project-open";
    open.textContent = "Locate file…";
    open.setAttribute("aria-label", "Locate " + project.fileName + " to reopen");
    open.addEventListener("click", () => {
      if (window.PLANLINE_PREVIEW === true) {
        const note = $("#recentProjectStatus");
        if (note) note.textContent = "Opening project files is disabled in this static preview. Run Planline locally to open a saved project.";
        return;
      }
      const input = $("#recentProjectInput");
      if (input) {
        input.value = "";
        input.click();
      }
    });
    row.append(copy, open);
    list.append(row);
  });
}

const recentInput = $("#recentProjectInput");
const openProjectButton = $("#dashboardOpenProject");
if (openProjectButton) {
  if (window.PLANLINE_PREVIEW === true) {
    openProjectButton.disabled = true;
    openProjectButton.title = "Open project files in the installed desktop application.";
  } else {
    openProjectButton.addEventListener("click", () => {
      if (!recentInput) return;
      recentInput.value = "";
      recentInput.click();
    });
  }
}
recentInput?.addEventListener("change", async () => {
  const file = recentInput.files?.[0];
  if (!file) return;
  const status = $("#recentProjectStatus");
  if (!/\.(planline|json)$/i.test(file.name)) {
    if (status) status.textContent = "Choose a Planline .planline project file or its JSON export.";
    return;
  }
  if (file.size > 100 * 1024 * 1024) {
    if (status) status.textContent = "That project exceeds Planline’s 100 MB project-file limit.";
    return;
  }
  try {
    const handoffId = await window.PlanlineRecentProjects.queueFile(file);
    window.location.href = "/drawing?handoff=" + encodeURIComponent(handoffId);
  } catch (error) {
    if (status) status.textContent = error.message || "Could not prepare that project file.";
  }
});
$("#clearRecentProjects")?.addEventListener("click", () => {
  window.PlanlineRecentProjects?.clear?.();
  renderRecentProjects();
});
renderRecentProjects();
