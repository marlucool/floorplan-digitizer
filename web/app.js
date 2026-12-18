const $ = (selector) => document.querySelector(selector);
const PREVIEW_MODE = window.PLANLINE_PREVIEW === true;
const state = { file: null, objectUrl: null, result: null, previewUrl: null, detections: [], selectedId: null, activeFilter: "all", searchQuery: "", sortMode: "original", overlayVisible: true, detectionOverrides: {}, resizeObserver: null, resizeHandler: null, controller: null, ocrReady: false, ocrModels: [], ocrDatasets: [], ocrPredictions: {}, staleDimensionIds: new Set(), ocrRunning: false, ocrRequestId: 0, ocrModelId: null, ocrDevice: null, ocrCapabilitiesLoaded: false, ocrCapabilitiesPromise: null, unitContextRequestId: 0, dwgAvailable: false, dwgCapabilitiesPromise: null, dimensionGraph: { nodes: [], constraints: [] }, dimensionGraphResult: null, dimensionGraphSolvedGeometrySignature: null, dimensionGraphAdjustmentUndo: null, zoom: 1, calibration: { points: [], picking: false, applied: null }, reconstruction: null, geometry: { segments: [], rooms: [], openings: [], mode: "select", pendingPoint: null, pendingRoom: [], selectedId: null, selectedRoomId: null, nextId: 1, nextRoomId: 1, nextOpeningId: 1, drag: null, suppressClickUntil: 0, suppressClickPoint: null, lastSnap: null } };

// A direct workflow link takes priority over asynchronous demo/API progress updates.
let workflowNavigationStage = null;
let projectOpenGeneration = 0;

function updateProjectSaveControl() {
  const button = $("#saveProject");
  if (!button) return;
  const blocked = state.staleDimensionIds.size > 0;
  button.disabled = !state.file || !state.result || blocked;
  button.title = blocked
    ? "Re-interpret and manually verify the affected saved dimensions before saving."
    : state.result
      ? "Save a consistent local project snapshot (Ctrl/Cmd+S)"
      : "Analyse a drawing before saving (Ctrl/Cmd+S)";
}

function discardPendingProjectHandoff() {
  const currentUrl = new URL(window.location.href);
  const handoffId = currentUrl.searchParams.get("handoff");
  if (!handoffId) return;
  window.PlanlineRecentProjects?.ackQueuedFile?.(handoffId)?.catch(() => {});
  currentUrl.searchParams.delete("handoff");
  window.history.replaceState({}, "", currentUrl.pathname + currentUrl.search + currentUrl.hash);
}

function revealDrawingTarget(href, requestedStage) {
  if (!href || !href.startsWith("#")) return;
  const target = document.getElementById(href.slice(1));
  if (!target) return;

  const stageByTarget = {
    sourceDrawing: "upload",
    analyzeButton: "analyse",
    candidateReview: "review",
    dimensionTextReview: "review",
    geometryDetails: "draw",
    manualGeometry: "draw"
  };
  const stage = requestedStage || stageByTarget[target.id];
  const needsAnalysis = stage === "review" || stage === "draw";
  let destination = target;
  let destinationStage = stage;
  let blocked = false;

  // A deep link should lead to the next available action, not a hidden panel
  // or a disabled control. Keep the original hash so it can be honoured once
  // the missing prerequisites are complete.
  if (stage && stage !== "upload" && !state.file && !PREVIEW_MODE) {
    // The live app requires the user to provide a drawing. The static preview
    // instead loads its sample asynchronously, so it must not show an import error.
    destination = $("#dropzone") || $("#sourceDrawing") || target;
    destinationStage = "upload";
    blocked = true;
    const requestedStep = stage === "analyse" ? "analysis" : stage === "review" ? "dimension review" : "geometry tools";
    showNotice(
      "Import a drawing first",
      `Import a floor plan before opening ${requestedStep}. Analyse it to unlock the review and geometry tools.`
    );
  } else if (needsAnalysis && !state.result && PREVIEW_MODE) {
    // Keep the link useful while the static sample is loading/being analysed.
    // renderResults() will then reveal the originally requested section.
    destination = $("#analyzeButton") || target;
    destinationStage = "analyse";
    blocked = true;
  } else if (needsAnalysis && !state.result) {
    destination = $("#analyzeButton") || target;
    destinationStage = "analyse";
    blocked = true;
    showNotice(
      "Analyse this drawing first",
      "Run detection to unlock dimension review and geometry tools. Your requested step will open after analysis."
    );
  }

  // Open disclosures around the visible destination, not around a locked target.
  let ancestor = destination;
  while (ancestor && ancestor !== document.body) {
    if (ancestor instanceof HTMLDetailsElement) ancestor.open = true;
    ancestor = ancestor.parentElement;
  }

  if (!blocked && (target.id === "manualGeometry" || target.id === "geometryDetails" || stage === "draw")) {
    const advancedTools = $("#advancedGeometryTools");
    if (advancedTools) advancedTools.open = true;
  }
  if (stage) {
    // Do not pin the workflow to a prerequisite stage: selecting a file or
    // completing analysis must be able to advance it naturally.
    workflowNavigationStage = blocked ? null : stage;
    updateWorkflow(destinationStage);
  }

  window.requestAnimationFrame(() => {
    destination.scrollIntoView({
      behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
      block: "center"
    });
  });
}

document.querySelectorAll('.workflow-step, a[href="#manualGeometry"]').forEach((link) => {
  if (link.dataset.revealsDrawingTools === "true") return;
  link.dataset.revealsDrawingTools = "true";
  link.addEventListener("click", () => revealDrawingTarget(link.getAttribute("href"), link.dataset.step));
});

// Honour Projects and documentation deep links on first load, including targets inside disclosures.
if (window.location.hash) {
  revealDrawingTarget(window.location.hash);
}

function updateWorkflow(stage) {
  if (workflowNavigationStage) stage = workflowNavigationStage;
  const advancedTools = $("#advancedGeometryTools");
  if (advancedTools && stage === "draw") advancedTools.open = true;
  const order = ["upload", "analyse", "review", "draw"];
  const activeIndex = Math.max(0, order.indexOf(stage));
  const labels = {
    upload: "Choose a plan.",
    analyse: "Run detection.",
    review: "Check dimensions.",
    draw: "Draw walls and rooms."
  };
  document.querySelectorAll(".workflow-step").forEach((step) => {
    const index = order.indexOf(step.dataset.step);
    const previous = index < activeIndex;
    const active = index === activeIndex;
    step.classList.toggle("is-previous", previous);
    step.classList.toggle("is-active", active);
    if (active) step.setAttribute("aria-current", "step");
    else step.removeAttribute("aria-current");
    const stateLabel = step.querySelector(".workflow-step-state");
    if (stateLabel) stateLabel.textContent = previous ? "Earlier" : active ? "Current" : "Next";
  });
  const next = $("#workflowNext");
  if (next) next.textContent = labels[stage] || labels.upload;
}

function formatBytes(bytes) {
  if (bytes < 1024) return bytes + " B";
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
  return (bytes / (1024 * 1024)).toFixed(1) + " MB";
}

function invalidateOcrRequest() {
  state.ocrRequestId += 1;
  state.ocrRunning = false;
  state.ocrPredictions = {};
}

function resetWorkspace() {
  projectOpenGeneration += 1;
  discardPendingProjectHandoff();
  invalidateOcrRequest();
  workflowNavigationStage = null;
  updateWorkflow("upload");
  if (state.controller) { state.controller.abort(); state.controller = null; }
  if (state.objectUrl) URL.revokeObjectURL(state.objectUrl);
  if (state.resizeObserver) state.resizeObserver.disconnect();
  if (state.resizeHandler) window.removeEventListener("resize", state.resizeHandler);
  document.body.dataset.planlineStage = "upload";
  state.file = null; state.objectUrl = null; state.result = null; state.previewUrl = null;
  state.staleDimensionIds.clear();
  updateProjectSaveControl();
  updateOcrControls();
  state.reconstruction = null;
  $("#reconstructionStatus").textContent = "Verify one horizontal and one vertical wall match.";
  $("#reconstructionStatus").dataset.state = "";
  state.detections = []; state.selectedId = null; state.detectionOverrides = {}; state.activeFilter = "all";
  state.overlayVisible = true; state.resizeObserver = null; state.resizeHandler = null; state.zoom = 1;
  state.searchQuery = ""; state.sortMode = "original";
  state.geometry = { segments: [], rooms: [], openings: [], mode: "select", pendingPoint: null, pendingRoom: [], selectedId: null, selectedRoomId: null, nextId: 1, nextRoomId: 1, nextOpeningId: 1 };
  state.dimensionGraph = { nodes: [], constraints: [] };
  state.dimensionGraphResult = null;
  state.dimensionGraphSolvedGeometrySignature = null;
  state.dimensionGraphAdjustmentUndo = null;
  restoreDimensionGraphForm(state.dimensionGraph);
  const networkResult = $("#dimensionNetworkResult");
  networkResult.replaceChildren();
  networkResult.classList.add("hidden");
  networkResult.removeAttribute("data-status");
  clearCalibration();
  renderGeometryControls();
  if ($("#detectionSearch")) $("#detectionSearch").value = "";
  if ($("#detectionSort")) $("#detectionSort").value = "original";
  $("#fileInput").value = "";
  $("#drawingDimensionUnit").value = "";
  $("#drawingDimensionUnit").value = "";
  $("#brightnessControl").value = "0";
  $("#contrastControl").value = "1";
  $("#brightnessValue").textContent = "0";
  $("#contrastValue").textContent = "1.00×";
  $("#fileCard").classList.add("hidden");
  $("#pdfPageControl").classList.add("hidden");
  $("#pdfPageNumber").value = "1";
  $("#pdfPageNumber").removeAttribute("max");
  $("#pdfPageCount").textContent = "Page count will be confirmed after analysis.";
  $("#dropzone").classList.remove("hidden");
  $("#analyzeButton").disabled = true;
  $("#exportReview").disabled = true;
  $("#saveProject").disabled = true;
  $("#saveProject").title = "Analyse a drawing before saving (Ctrl/Cmd+S)";
  $("#analyzeButton").innerHTML = 'Analyse drawing <span>→</span>';
  $("#sourceStep").classList.remove("complete");
  $("#sourceStep i").textContent = "○";
  $("#sourceStep i").setAttribute("aria-label", "Not started");
  $("#detectStep").classList.remove("complete");
  $("#sourceState").textContent = "Waiting";
  $("#drawingTitle").textContent = "No drawing loaded";
  $("#viewTag").textContent = "EMPTY CANVAS";
  $("#previewImage").onload = null;
  $("#previewImage").onerror = null;
  $("#previewImage").classList.add("hidden");
  $("#previewImage").removeAttribute("src");
  $("#loader").classList.add("hidden");
  $("#overlay").classList.add("hidden");
  $("#overlayToggle").textContent = "Hide boxes";
  $("#zoomLevel").textContent = "100%";
  $("#canvasWrap").classList.remove("zoomed");
  $("#previewImage").style.width = "";
  $("#previewImage").style.height = "";
  $("#previewImage").style.maxWidth = "";
  $("#previewImage").style.maxHeight = "";
  $("#classFilter").value = "all";
  $("#emptyState").classList.remove("hidden");
  $("#emptyState").querySelector("strong").textContent = "Your drawing will appear here";
  $("#emptyState").querySelector("p").textContent = "Upload a scan or PDF to begin detection.";
  $("#imageDimensions").textContent = "No source dimensions";
  $("#detectionCount").textContent = "0 detected regions";
  $("#summary").classList.add("hidden");
  $("#detectionList").innerHTML = "";
  $("#selectedDetection").classList.add("hidden");
  $("#noDetectionMatches").classList.add("hidden");
  clearDimensionTextReview();
  $("#resultStatus").textContent = "NOT ANALYSED";
}

function setFile(file, options = {}) {
  if (!file) return;
  if (!options.projectSource) {
    projectOpenGeneration += 1;
    discardPendingProjectHandoff();
  }
  state.staleDimensionIds.clear();
  updateProjectSaveControl();
  const isRasterImage = /\.(png|jpe?g|webp|tiff?)$/i.test(file.name);
  const isPdfFile = /\.pdf$/i.test(file.name);
  const allowed = isRasterImage || (isPdfFile && (!PREVIEW_MODE || options.projectSource));
  if (!allowed) {
    resetWorkspace();
    return showNotice("Unsupported file type", PREVIEW_MODE
      ? "Choose a PNG, JPG, WEBP or TIFF image. PDFs can be reopened from an existing .planline project."
      : "Choose a PNG, JPG, WEBP, TIFF or PDF drawing.");
  }
  if (file.size > 25 * 1024 * 1024) {
    resetWorkspace();
    return showNotice("File is too large", "The maximum upload size is 25 MB.");
  }
  if (state.controller) { state.controller.abort(); state.controller = null; }
  $("#loader").classList.add("hidden");
  $("#analyzeButton").innerHTML = 'Analyse drawing <span>→</span>';
  if (state.objectUrl) URL.revokeObjectURL(state.objectUrl);
  if (state.resizeObserver) state.resizeObserver.disconnect();
  if (state.resizeHandler) window.removeEventListener("resize", state.resizeHandler);
  state.resizeObserver = null; state.resizeHandler = null;
  $("#previewImage").onload = null;
  $("#previewImage").onerror = null;
  state.file = file;
  document.body.dataset.planlineStage = "selected";
  state.reconstruction = null;
  $("#reconstructionStatus").textContent = "Analyse a drawing, verify horizontal and vertical dimensions, and confirm their wall pairs.";
  $("#reconstructionStatus").dataset.state = "";
  updateWorkflow("analyse");
  if ($("#drawingSourceId")) $("#drawingSourceId").value = (file.name.replace(/\.[^.]+$/, "") || "drawing").slice(0, 128);
  updateDatasetCaptureButtons();
  $("#brightnessControl").value = "0";
  $("#contrastControl").value = "1";
  $("#brightnessValue").textContent = "0";
  $("#contrastValue").textContent = "1.00×";
  state.objectUrl = URL.createObjectURL(file);
  state.result = null;
  state.previewUrl = null;
  invalidateOcrRequest();
  updateOcrControls();
  clearCalibration();
  state.geometry = { segments: [], rooms: [], openings: [], mode: "select", pendingPoint: null, pendingRoom: [], selectedId: null, selectedRoomId: null, nextId: 1, nextRoomId: 1, nextOpeningId: 1 };
  state.dimensionGraph = { nodes: [], constraints: [] };
  state.dimensionGraphResult = null;
  state.dimensionGraphSolvedGeometrySignature = null;
  state.dimensionGraphAdjustmentUndo = null;
  restoreDimensionGraphForm(state.dimensionGraph);
  const networkResult = $("#dimensionNetworkResult");
  networkResult.replaceChildren();
  networkResult.classList.add("hidden");
  networkResult.removeAttribute("data-status");
  renderGeometryControls();
  state.selectedId = null;
  state.detections = [];
  state.detectionOverrides = {};
  state.overlayVisible = true;
  state.zoom = 1;
  $("#exportReview").disabled = true;
  $("#overlayToggle").textContent = "Hide boxes";
  $("#zoomLevel").textContent = "100%";
  $("#canvasWrap").classList.remove("zoomed");
  $("#previewImage").style.width = "";
  $("#previewImage").style.height = "";
  $("#fileName").textContent = file.name;
  $("#fileMeta").textContent = formatBytes(file.size) + " · selected locally";
  const isPdf = /\.pdf$/i.test(file.name);
  $("#pdfPageControl").classList.toggle("hidden", !isPdf);
  $("#pdfPageNumber").value = "1";
  $("#pdfPageCount").textContent = "Page count will be confirmed after analysis.";
  $("#fileCard").classList.remove("hidden");
  $("#dropzone").classList.add("hidden");
  $("#analyzeButton").disabled = PREVIEW_MODE;
  if (PREVIEW_MODE) $("#analyzeButton").title = "AI analysis requires the installed Planline app.";
  $("#sourceState").textContent = "Selected";
  $("#sourceStep").classList.add("complete");
  $("#sourceStep i").textContent = "●";
  $("#sourceStep i").setAttribute("aria-label", "Complete");
  $("#drawingTitle").textContent = file.name;
  $("#viewTag").textContent = "READY TO ANALYSE";
  $("#emptyState").classList.add("hidden");
  $("#previewImage").classList.add("hidden");
  $("#previewImage").removeAttribute("src");
  $("#overlay").classList.add("hidden");
  $("#classFilter").value = "all"; state.activeFilter = "all";
  state.searchQuery = ""; state.sortMode = "original";
  $("#detectionSearch").value = ""; $("#detectionSort").value = "original";
  $("#imageDimensions").textContent = "Waiting for analysis";
  $("#detectionCount").textContent = "0 detected regions";
  $("#resultStatus").textContent = "NOT ANALYSED";
  $("#summary").classList.add("hidden");
  $("#detectionList").innerHTML = "";
  $("#selectedDetection").classList.add("hidden");
  $("#noDetectionMatches").classList.add("hidden");
  clearDimensionTextReview();
  showNotice("Drawing ready", "Run detection to find walls and dimensions.");
  if (file.type.startsWith("image/")) {
    const img = $("#previewImage");
    img.onload = async () => {
      applyImageScale();
      if (!PREVIEW_MODE || options.projectSource) return;
      try {
        const previewDataUrl = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => typeof reader.result === "string"
            ? resolve(reader.result)
            : reject(new Error("The browser could not read this image."));
          reader.onerror = () => reject(new Error("The browser could not read this image."));
          reader.readAsDataURL(file);
        });
        if (state.file !== file || !img.naturalWidth || !img.naturalHeight) return;
        const localResult = {
          analysis_mode: "manual_geometry_only",
          source: { source_type: "image", page_index: 0, filename: file.name },
          image: { width: img.naturalWidth, height: img.naturalHeight },
          detections: [],
          dimension_regions: [],
          counts: { wall: 0, dimension_line: 0, dimension_value: 0 },
          preprocessing: { brightness: 0, contrast: 1, method: "linear_intensity_only" },
          confidence_threshold: 0.25,
          preview_data_url: previewDataUrl,
          notes: []
        };
        state.result = localResult;
        renderResults(localResult);
        $("#viewTag").textContent = "LOCAL MANUAL EDITOR";
        $("#sourceState").textContent = "Loaded locally";
        $("#detectionCount").textContent = "AI analysis not run";
        $("#candidateReview h2").textContent = "Manual editing";
        $("#candidateReview .eyebrow").textContent = "03 / MANUAL EDITING";
        $("#summary").classList.add("hidden");
        $("#detectionList").classList.add("hidden");
        $("#noDetectionMatches").classList.add("hidden");
        $("#selectedDetection").classList.add("hidden");
        $("#dimensionTextReview").classList.add("hidden");
        $("#dimensionTextReview").open = false;
        $(".limitations")?.classList.add("hidden");
        showNotice("Manual editing ready", "This image has not been analysed. Wall and room geometry created here is user-drawn and unverified.");
        updateWorkflow("draw");
      } catch (error) {
        showNotice("Local editing unavailable", error.message || "The browser could not prepare this image for manual editing.");
      }
    };
    img.src = state.objectUrl;
    img.classList.remove("hidden");
    img.onerror = () => {
      img.classList.add("hidden");
      $("#emptyState").classList.remove("hidden");
      $("#emptyState").querySelector("strong").textContent = "Preview unavailable";
      const message = PREVIEW_MODE
        ? "This browser cannot display this image format. Try PNG, JPG or WEBP, or remove it to choose another file."
        : "The local API can still analyse this image format.";
      $("#emptyState").querySelector("p").textContent = message;
      $("#sourceState").textContent = "Preview unavailable";
      $("#detectionCount").textContent = "Image preview unavailable";
      showNotice("Preview unavailable", message);
    };
  }
}

function showNotice(title, message) {
  $("#notice").innerHTML = "";
  const strong = document.createElement("b");
  strong.textContent = title;
  const span = document.createElement("span");
  span.textContent = message;
  $("#notice").append(strong, span);
  $("#notice").classList.remove("hidden");
}

function applyImageScale() {
  const img = $("#previewImage");
  const wrap = $("#canvasWrap");
  $("#zoomLevel").textContent = Math.round(state.zoom * 100) + "%";
  if (!img.naturalWidth || !img.naturalHeight) return;
  const availableWidth = Math.max(120, wrap.clientWidth - 48);
  const fitScale = Math.min(1, availableWidth / img.naturalWidth, 590 / img.naturalHeight);
  const scale = fitScale * state.zoom;
  img.style.width = Math.max(1, Math.round(img.naturalWidth * scale)) + "px";
  img.style.height = Math.max(1, Math.round(img.naturalHeight * scale)) + "px";
  img.style.maxWidth = "none";
  img.style.maxHeight = "none";
  img.style.margin = state.zoom > 1 ? "0" : "0 auto";
  wrap.classList.toggle("zoomed", state.zoom > 1);
}

function drawDetections(previewUrl, detections, imageSize) {
  const img = $("#previewImage");
  const canvas = $("#overlay");
  const wrap = $("#canvasWrap");
  state.previewUrl = previewUrl;
  state.detections = detections;
  state.imageSize = imageSize;
  const paint = () => {
    if (!img.complete || !img.naturalWidth || img.classList.contains("hidden")) return;
    applyImageScale();
    const imageRect = img.getBoundingClientRect();
    const wrapRect = wrap.getBoundingClientRect();
    canvas.width = img.naturalWidth;
    canvas.height = img.naturalHeight;
    canvas.style.width = imageRect.width + "px";
    canvas.style.height = imageRect.height + "px";
    canvas.style.maxWidth = "none";
    canvas.style.maxHeight = "none";
    canvas.style.left = (imageRect.left - wrapRect.left + wrap.scrollLeft) + "px";
    canvas.style.top = (imageRect.top - wrapRect.top + wrap.scrollTop) + "px";
    const ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    const sx = img.naturalWidth / imageSize.width;
    const sy = img.naturalHeight / imageSize.height;
    detections.forEach((d) => {
      if (state.activeFilter !== "all" && d.class_name !== state.activeFilter) return;
      const display = state.detectionOverrides[d.id] || {};
      if (display.visible === false) return;
      const box = d.bbox;
      const selected = state.selectedId === d.id;
      const emphasis = Math.max(0.5, Math.min(3, Number(display.lineScale) || 1));
      const boxScale = Math.max(0.5, Math.min(2, Number(display.boxScale) || 1));
      const centerX = box.x1 + box.width / 2;
      const centerY = box.y1 + box.height / 2;
      const displayWidth = box.width * boxScale;
      const displayHeight = box.height * boxScale;
      ctx.strokeStyle = selected ? "#d34e3e" : d.class_name === "wall" ? "#287c56" : d.class_name === "dimension_value" ? "#c47734" : "#4778a8";
      ctx.lineWidth = (selected ? Math.max(4, canvas.width / 450) : Math.max(2, canvas.width / 700)) * emphasis;
      ctx.strokeRect((centerX - displayWidth / 2) * sx, (centerY - displayHeight / 2) * sy, displayWidth * sx, displayHeight * sy);
    });
    if (state.calibration.points.length) {
      const points = state.calibration.points.map((point) => ({ x: point.x * sx, y: point.y * sy }));
      if (points.length === 2) {
        ctx.strokeStyle = "#0b8f67";
        ctx.lineWidth = Math.max(3, canvas.width / 500);
        ctx.setLineDash([10, 6]);
        ctx.beginPath();
        ctx.moveTo(points[0].x, points[0].y);
        ctx.lineTo(points[1].x, points[1].y);
        ctx.stroke();
        ctx.setLineDash([]);
      }
      points.forEach((point, index) => {
        ctx.beginPath();
        ctx.fillStyle = "#0b8f67";
        ctx.strokeStyle = "#ffffff";
        ctx.lineWidth = Math.max(2, canvas.width / 700);
        ctx.arc(point.x, point.y, Math.max(7, canvas.width / 250), 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
        ctx.fillStyle = "#ffffff";
        ctx.font = "bold " + Math.max(12, canvas.width / 90) + "px sans-serif";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(String(index + 1), point.x, point.y);
      });
    }
    (state.geometry.segments || []).forEach((segment) => {
      const selected = segment.id === state.geometry.selectedId;
      ctx.beginPath();
      ctx.strokeStyle = selected ? "#d34e3e" : "#172b4d";
      ctx.lineWidth = selected ? Math.max(6, canvas.width / 300) : Math.max(4, canvas.width / 420);
      ctx.lineCap = "round";
      ctx.moveTo(segment.start_px.x * sx, segment.start_px.y * sy);
      ctx.lineTo(segment.end_px.x * sx, segment.end_px.y * sy);
      ctx.stroke();
      [segment.start_px, segment.end_px].forEach((point) => {
        ctx.beginPath();
        ctx.fillStyle = selected ? "#d34e3e" : "#172b4d";
        ctx.arc(point.x * sx, point.y * sy, Math.max(4, canvas.width / 450), 0, Math.PI * 2);
        ctx.fill();
      });
    });
    (state.geometry.openings || []).forEach((opening) => {
      const start = { x: opening.start_px.x * sx, y: opening.start_px.y * sy };
      const end = { x: opening.end_px.x * sx, y: opening.end_px.y * sy };
      const dx = end.x - start.x;
      const dy = end.y - start.y;
      const length = Math.hypot(dx, dy) || 1;
      const normal = { x: -dy / length * 3, y: dx / length * 3 };
      ctx.strokeStyle = opening.opening_type === "door" ? "#c47734" :
        opening.opening_type === "window" ? "#4778a8" : "#7a6b91";
      ctx.lineWidth = Math.max(4, canvas.width / 450);
      ctx.lineCap = "butt";
      ctx.beginPath();
      ctx.moveTo(start.x, start.y);
      ctx.lineTo(end.x, end.y);
      if (opening.opening_type === "window") {
        ctx.moveTo(start.x + normal.x, start.y + normal.y);
        ctx.lineTo(end.x + normal.x, end.y + normal.y);
      }
      ctx.stroke();
      ctx.fillStyle = ctx.strokeStyle;
      ctx.font = "bold " + Math.max(11, canvas.width / 100) + "px sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "bottom";
      ctx.fillText(opening.opening_type === "door" ? "D" :
        opening.opening_type === "window" ? "W" : "O",
        (start.x + end.x) / 2, (start.y + end.y) / 2 - 5);
    });
    (state.geometry.rooms || []).forEach((room) => {
      const selected = room.id === state.geometry.selectedRoomId;
      const vertices = room.vertices_px.map((point) => ({ x: point.x * sx, y: point.y * sy }));
      if (vertices.length < 3) return;
      ctx.beginPath();
      ctx.moveTo(vertices[0].x, vertices[0].y);
      vertices.slice(1).forEach((point) => ctx.lineTo(point.x, point.y));
      ctx.closePath();
      ctx.fillStyle = selected ? "rgba(211, 78, 62, 0.16)" : "rgba(36, 132, 100, 0.12)";
      ctx.strokeStyle = selected ? "#d34e3e" : "#248464";
      ctx.lineWidth = selected ? Math.max(5, canvas.width / 350) : Math.max(3, canvas.width / 500);
      ctx.fill();
      ctx.stroke();
      vertices.forEach((point) => {
        ctx.beginPath();
        ctx.fillStyle = selected ? "#d34e3e" : "#248464";
        ctx.arc(point.x, point.y, Math.max(4, canvas.width / 450), 0, Math.PI * 2);
        ctx.fill();
      });
    });
    if (state.geometry.pendingRoom?.length) {
      const vertices = state.geometry.pendingRoom.map((point) => ({ x: point.x * sx, y: point.y * sy }));
      ctx.beginPath();
      ctx.strokeStyle = "#c47734";
      ctx.lineWidth = Math.max(3, canvas.width / 500);
      ctx.setLineDash([9, 6]);
      ctx.moveTo(vertices[0].x, vertices[0].y);
      vertices.slice(1).forEach((point) => ctx.lineTo(point.x, point.y));
      ctx.stroke();
      ctx.setLineDash([]);
      vertices.forEach((point) => {
        ctx.beginPath();
        ctx.fillStyle = "#c47734";
        ctx.arc(point.x, point.y, Math.max(5, canvas.width / 350), 0, Math.PI * 2);
        ctx.fill();
      });
    }
    if (state.geometry.pendingPoint) {
      ctx.beginPath();
      ctx.fillStyle = "#c47734";
      ctx.arc(state.geometry.pendingPoint.x * sx, state.geometry.pendingPoint.y * sy, Math.max(6, canvas.width / 300), 0, Math.PI * 2);
      ctx.fill();
    }
    canvas.classList.toggle("hidden", !state.overlayVisible);
  };
  img.onload = paint;
  if (img.src !== previewUrl) img.src = previewUrl;
  img.classList.remove("hidden");
  $("#emptyState").classList.add("hidden");
  if (img.complete) paint();
  if (state.resizeObserver) state.resizeObserver.disconnect();
  state.resizeObserver = new ResizeObserver(paint);
  state.resizeObserver.observe(img);
  if (state.resizeHandler) window.removeEventListener("resize", state.resizeHandler);
  state.resizeHandler = paint;
  window.addEventListener("resize", state.resizeHandler, { passive: true });
}
const CALIBRATION_UNIT_TO_MM = { mm: 1, cm: 10, m: 1000, in: 25.4, ft: 304.8 };

function clearCalibration() {
  state.calibration = { points: [], picking: false, applied: null };
  if (!$("#calibrationState")) return;
  $("#previewImage").classList.remove("calibration-picking");
  renderCalibrationStatus();
  if (state.result && state.previewUrl) drawDetections(state.previewUrl, state.detections, state.result.image);
  if (state.geometry) renderGeometryControls();
}

function renderCalibrationStatus() {
  const points = state.calibration.points;
  if (state.reconstruction?.scale?.pixels_per_mm_x && state.reconstruction?.scale?.pixels_per_mm_y) {
    $("#calibrationPoints").textContent =
      "Confirmed dimensions · X " + state.reconstruction.scale.pixels_per_mm_x.toFixed(6) +
      " px/mm · Y " + state.reconstruction.scale.pixels_per_mm_y.toFixed(6) + " px/mm";
    $("#calibrationResult").textContent =
      "Separate horizontal and vertical scales derived from confirmed dimension-to-wall matches. Draft geometry only; inspect for scan distortion.";
  } else {
    $("#calibrationPoints").textContent = state.calibration.applied?.method === "verified_dimension_association"
      ? "Derived from a confirmed dimension-to-wall match."
      : "Point 1: " +
        (points[0] ? Math.round(points[0].x) + ", " + Math.round(points[0].y) + " px" : "not set") +
        " · Point 2: " +
        (points[1] ? Math.round(points[1].x) + ", " + Math.round(points[1].y) + " px" : "not set");
  }
  $("#startCalibration").disabled = !state.result;
  $("#startCalibration").textContent = state.calibration.picking ? "Click the drawing…" : "Pick two points";
  $("#applyCalibration").disabled = points.length !== 2;
  $("#clearCalibration").disabled = points.length === 0 && !state.calibration.applied && !state.reconstruction;
  $("#calibrationState").textContent = state.reconstruction ? "X/Y scales" : state.calibration.applied ? "Applied" :
    state.calibration.picking ? "Picking points" : points.length ? "2 points ready" : "Not set";
  $("#previewImage").classList.toggle("calibration-picking", state.calibration.picking);
}

function applyAssociatedDimensionScale(reference) {
  if (state.reconstruction && state.geometry.segments.some((segment) => segment.created_by_reconstruction)) {
    $("#calibrationResult").textContent = "Clear the generated wall draft before applying a single-dimension scale.";
    return;
  }
  const distanceMm = Number(reference?.valueMm);
  const pixelDistance = Number(reference?.spanPx);
  if (!state.result || !(distanceMm > 0) || !(pixelDistance > 0) ||
      !Number.isFinite(distanceMm) || !Number.isFinite(pixelDistance)) return;
  const pixelsPerMm = pixelDistance / distanceMm;
  if (!Number.isFinite(pixelsPerMm) || pixelsPerMm <= 0) {
    $("#calibrationResult").textContent = "The matched dimension cannot produce a valid scale.";
    return;
  }
  state.reconstruction = null;
  state.calibration = {
    points: [],
    picking: false,
    applied: {
      method: "verified_dimension_association",
      points_px: [],
      pixel_distance: Number(pixelDistance.toFixed(3)),
      known_distance: distanceMm,
      input_unit: "mm",
      known_distance_mm: Number(distanceMm.toFixed(6)),
      reference_dimension_text: reference.text || null,
      reference_dimension_id: reference.id || null,
      reference_dimension_line_id: reference.lineId || null,
      reference_wall_ids: Array.isArray(reference.wallIds) ? reference.wallIds : [],
      pixels_per_mm: Number(pixelsPerMm.toFixed(9)),
      source_filename: state.file?.name || null,
      source_page_index: state.result?.source?.page_index ?? 0,
      status: "user_verified_association_reference_not_geometry_validation"
    }
  };
  $("#calibrationResult").textContent = "Scale derived from confirmed match: " +
    reference.text + " · " + pixelDistance.toFixed(1) + " px / " +
    distanceMm.toLocaleString(undefined, { maximumFractionDigits: 3 }) +
    " mm = " + pixelsPerMm.toFixed(6) + " px/mm. Check against other dimensions.";
  renderCalibrationStatus();
  renderGeometryControls();
}

function startCalibration() {
  if (!state.result) return;
  state.geometry.mode = "select";
  state.geometry.pendingPoint = null;
  state.geometry.pendingRoom = [];
  renderGeometryControls();
  state.calibration = { points: [], picking: true, applied: null };
  $("#calibrationResult").textContent = "Click the first point, then the second point on the drawing.";
  renderCalibrationStatus();
  if (state.previewUrl) drawDetections(state.previewUrl, state.detections, state.result.image);
}

function addCalibrationPoint(event) {
  if (!state.calibration.picking || !state.result) return;
  const image = $("#previewImage");
  const rect = image.getBoundingClientRect();
  if (!rect.width || !rect.height) return;
  const x = Math.max(0, Math.min(state.result.image.width,
    ((event.clientX - rect.left) / rect.width) * state.result.image.width));
  const y = Math.max(0, Math.min(state.result.image.height,
    ((event.clientY - rect.top) / rect.height) * state.result.image.height));
  state.calibration.points.push({ x, y });
  if (state.calibration.points.length >= 2) state.calibration.picking = false;
  renderCalibrationStatus();
  if (state.previewUrl) drawDetections(state.previewUrl, state.detections, state.result.image);
  if (state.calibration.points.length === 2) {
    $("#calibrationResult").textContent = "Two points selected. Enter their known distance and apply the scale.";
  }
}

function applyCalibration() {
  if (state.reconstruction && state.geometry.segments.some((segment) => segment.created_by_reconstruction)) {
    $("#calibrationResult").textContent = "Clear the generated wall draft before replacing its confirmed X/Y scales with one manual scale.";
    return;
  }
  const points = state.calibration.points;
  const distance = Number($("#calibrationDistance").value);
  const unit = $("#calibrationUnit").value;
  if (points.length !== 2) return;
  if (!Number.isFinite(distance) || distance <= 0 || !CALIBRATION_UNIT_TO_MM[unit]) {
    $("#calibrationResult").textContent = "Enter a positive distance and choose a supported unit.";
    $("#calibrationDistance").focus();
    return;
  }
  const pixelDistance = Math.hypot(points[1].x - points[0].x, points[1].y - points[0].y);
  if (!Number.isFinite(pixelDistance) || pixelDistance < 1) {
    $("#calibrationResult").textContent = "The selected points are too close together. Pick two distinct points.";
    return;
  }
  const distanceMm = distance * CALIBRATION_UNIT_TO_MM[unit];
  if (!Number.isFinite(distanceMm) || distanceMm <= 0) {
    $("#calibrationResult").textContent = "That distance is outside the supported numeric range.";
    return;
  }
  state.reconstruction = null;
  state.calibration.applied = {
    method: "user_two_point_reference",
    points_px: points.map((point) => ({ x: Number(point.x.toFixed(2)), y: Number(point.y.toFixed(2)) })),
    pixel_distance: Number(pixelDistance.toFixed(3)),
    known_distance: distance,
    input_unit: unit,
    known_distance_mm: Number(distanceMm.toFixed(6)),
    reference_dimension_text: null,
    reference_dimension_id: null,
    pixels_per_mm: Number((pixelDistance / distanceMm).toFixed(9)),
    source_filename: state.file?.name || null,
    source_page_index: state.result?.source?.page_index ?? 0,
    status: "user_supplied_reference_not_geometry_validation"
  };
  $("#calibrationResult").textContent = pixelDistance.toFixed(1) + " px / " +
    distanceMm.toLocaleString(undefined, { maximumFractionDigits: 3 }) +
    " mm = " + state.calibration.applied.pixels_per_mm.toFixed(6) +
    " px/mm. Manual reference.";
  renderCalibrationStatus();
  renderGeometryControls();
}
$("#startCalibration").addEventListener("click", startCalibration);
$("#applyCalibration").addEventListener("click", () => applyCalibration());
$("#clearCalibration").addEventListener("click", clearCalibration);
function getSourcePoint(event) {
  if (!state.result) return null;
  const rect = $("#previewImage").getBoundingClientRect();
  if (!rect.width || !rect.height) return null;
  return {
    x: Math.max(0, Math.min(state.result.image.width, ((event.clientX - rect.left) / rect.width) * state.result.image.width)),
    y: Math.max(0, Math.min(state.result.image.height, ((event.clientY - rect.top) / rect.height) * state.result.image.height))
  };
}

function pointToSegmentDistance(point, start, end) {
  const dx = end.x - start.x;
  const dy = end.y - start.y;
  const lengthSquared = dx * dx + dy * dy;
  if (!lengthSquared) return Math.hypot(point.x - start.x, point.y - start.y);
  const t = Math.max(0, Math.min(1, ((point.x - start.x) * dx + (point.y - start.y) * dy) / lengthSquared));
  return Math.hypot(point.x - (start.x + t * dx), point.y - (start.y + t * dy));
}

function refreshWallDimensionOptions() {
  const select = $("#wallDimensionSelect");
  if (!select) return;
  const previous = select.value;
  select.replaceChildren();
  const placeholder = document.createElement("option");
  placeholder.value = "";
  placeholder.textContent = "Choose a verified dimension…";
  select.append(placeholder);
  document.querySelectorAll(".dimension-text-item").forEach((row) => {
    const verified = row.querySelector(".dimension-text-verified-input")?.checked;
    const valueMm = row.dataset.parsedValueMm;
    if (!verified || !valueMm || row.dataset.dimensionType !== "linear") return;
    const option = document.createElement("option");
    option.value = row.dataset.detectionId || "";
    option.dataset.valueMm = valueMm;
    const raw = row.querySelector(".dimension-text-value")?.value.trim() || "Dimension";
    option.textContent = raw + " → " + valueMm + " mm";
    select.append(option);
  });
  select.disabled = select.options.length <= 1;
  if ([...select.options].some((option) => option.value === previous)) select.value = previous;
  updateWallDimensionCheckControls();
}

function getSegmentLengthMm(segment) {
  if (!segment) return null;
  const dx = segment.end_px.x - segment.start_px.x;
  const dy = segment.end_px.y - segment.start_px.y;
  // Confirmed dimension matches remain a valid scale reference even when the
  // user clears generated wall geometry and continues with manual linework.
  const derivedScales = getVerifiedDimensionAxisScales();
  const scaleX = state.reconstruction?.scale?.pixels_per_mm_x || derivedScales.x;
  const scaleY = state.reconstruction?.scale?.pixels_per_mm_y || derivedScales.y;
  if (Number.isFinite(scaleX) && scaleX > 0 && Number.isFinite(scaleY) && scaleY > 0) {
    // Apply the independent axis transforms before measuring diagonal geometry.
    return Math.hypot(dx / scaleX, dy / scaleY);
  }
  const uniform = state.calibration.applied?.pixels_per_mm;
  return Number.isFinite(uniform) && uniform > 0 ? Math.hypot(dx, dy) / uniform : null;
}

function updateWallDimensionCheckControls() {
  const select = $("#wallDimensionSelect");
  const selectedWall = state.geometry?.segments?.find((segment) => segment.id === state.geometry.selectedId);
  const hasCalibration = getSegmentLengthMm(selectedWall) > 0;
  const hasDimension = Boolean(select?.selectedOptions?.[0]?.dataset.valueMm);
  const toleranceText = $("#wallDimensionTolerance").value.trim();
  const tolerance = Number(toleranceText);
  const validTolerance = toleranceText !== "" && Number.isFinite(tolerance) && tolerance >= 0 && tolerance <= 10;
  $("#checkWallDimension").disabled = !selectedWall || !hasDimension || !hasCalibration || !validTolerance;
  if (!hasCalibration) {
    $("#wallDimensionResult").textContent = "Apply a two-point scale reference before comparing metric dimensions.";
  } else if (!selectedWall) {
    $("#wallDimensionResult").textContent = "Select a manual wall segment on the drawing.";
  } else if (!hasDimension) {
    $("#wallDimensionResult").textContent = "Interpret a dimension with an explicit unit, verify it, then choose it above.";
  }
}

async function compareSelectedWallToDimension() {
  const selectedWall = state.geometry.segments.find((segment) => segment.id === state.geometry.selectedId);
  const option = $("#wallDimensionSelect").selectedOptions[0];
  const dimensionMm = option?.dataset.valueMm;
  const lengthMm = getSegmentLengthMm(selectedWall);
  const tolerance = Number($("#wallDimensionTolerance").value);
  if (!selectedWall || !dimensionMm || !(lengthMm > 0)) {
    updateWallDimensionCheckControls();
    return;
  }
  const button = $("#checkWallDimension");
  button.disabled = true;
  button.textContent = "Comparing…";
  try {
    const response = await fetch("/api/validate-wall-dimension", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        // Send the already axis-corrected physical length through the API's
        // comparison contract using a neutral 1 px/mm scale.
        wall_length_px: lengthMm,
        pixels_per_mm: 1,
        dimension_mm: dimensionMm,
        tolerance_percent: tolerance,
        calibration_method: state.reconstruction
          ? "verified_dimension_association"
          : state.calibration.applied?.method === "verified_dimension_association"
            ? "verified_dimension_association"
            : "user_two_point_reference"
      })
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.detail || "Wall comparison failed.");
    const summary = "Wall " + selectedWall.id + ": " + result.measured_length_mm +
      " mm vs " + result.dimension_value_mm + " mm. Difference " +
      result.delta_mm + " mm (" + result.difference_percent + "%). ";
    $("#wallDimensionResult").textContent = result.status === "within_tolerance"
      ? summary + "Within the selected tolerance. Confirm the association against the drawing; geometry was not changed."
      : summary + "Outside tolerance. Check the scale reference and dimension-to-wall association; geometry was not changed.";
    $("#wallDimensionResult").dataset.status = result.status;
  } catch (error) {
    $("#wallDimensionResult").textContent = "Comparison failed: " + (error.message || "Local API unavailable.");
    $("#wallDimensionResult").dataset.status = "error";
  } finally {
    button.textContent = "Compare selected wall";
    updateWallDimensionCheckControls();
  }
}

function junctionEndpointKey(reference) {
  return reference?.segment_id + ":" + reference?.endpoint;
}

function syncReconstructionSegmentCopies() {
  if (!state.reconstruction || !Array.isArray(state.reconstruction.segments)) return;
  const live = new Map(
    state.geometry.segments
      .filter((segment) => segment.created_by_reconstruction)
      .map((segment) => [segment.id, segment])
  );
  const staleIds = new Set(
    state.reconstruction.segments
      .filter((segment) => !live.has(segment.id))
      .map((segment) => segment.id)
  );

  if (staleIds.size) {
    state.reconstruction.junction_candidates = (
      state.reconstruction.junction_candidates || []
    ).filter((candidate) => {
      const references = Array.isArray(candidate.endpoints) ? candidate.endpoints : [];
      const referencedIds = new Set([
        ...(Array.isArray(candidate.segment_ids) ? candidate.segment_ids : []),
        ...references.map((reference) => reference?.segment_id)
      ]);
      const touchesDeletedSegment = [...referencedIds].some((id) => staleIds.has(id));
      if (!touchesDeletedSegment) return true;

      // If a joined pair loses one edge, restore the surviving edge's endpoint
      // only when it is still at the join coordinate. Never overwrite a later
      // manual adjustment made after the join.
      if (candidate.review_status === "joined" &&
          Number.isFinite(candidate.point_px?.x) &&
          Number.isFinite(candidate.point_px?.y)) {
        references.forEach((reference) => {
          if (!reference || staleIds.has(reference.segment_id) ||
              !["start_px", "end_px"].includes(reference.endpoint)) return;
          const segment = live.get(reference.segment_id);
          const current = segment?.[reference.endpoint];
          const original = reference.original_point_px;
          if (!current || !Number.isFinite(original?.x) || !Number.isFinite(original?.y)) return;
          if (Math.hypot(
            current.x - candidate.point_px.x,
            current.y - candidate.point_px.y
          ) <= 0.05) {
            segment[reference.endpoint] = { ...original };
          }
        });
      }
      return false;
    });
  }

  // A user can drag a joined endpoint after approving it. Convert that join
  // back into a pending candidate and make the edited positions the new undo
  // baseline. This keeps the project valid and prevents Undo join overwriting
  // the user's subsequent geometry edit.
  for (const candidate of state.reconstruction.junction_candidates || []) {
    if (candidate.review_status !== "joined" ||
        !Array.isArray(candidate.endpoints) || candidate.endpoints.length !== 2 ||
        !Number.isFinite(candidate.point_px?.x) ||
        !Number.isFinite(candidate.point_px?.y)) continue;
    const resolved = candidate.endpoints.map((reference) => {
      const segment = live.get(reference.segment_id);
      const point = segment?.[reference.endpoint];
      return { reference, point };
    });
    if (resolved.some(({ reference, point }) =>
      !point || !["start_px", "end_px"].includes(reference.endpoint) ||
      !Number.isFinite(point.x) || !Number.isFinite(point.y)
    )) continue;
    const stillJoined = resolved.every(({ point }) =>
      Math.hypot(
        point.x - candidate.point_px.x,
        point.y - candidate.point_px.y
      ) <= 0.05
    );
    if (!stillJoined) {
      candidate.review_status = "pending";
      resolved.forEach(({ reference, point }) => {
        reference.original_point_px = { ...point };
      });
    }
  }

  state.reconstruction.segments = state.reconstruction.segments
    .filter((segment) => live.has(segment.id))
    .map((segment) => {
      const current = live.get(segment.id);
      return {
        ...segment,
        start_px: { ...current.start_px },
        end_px: { ...current.end_px }
      };
    });
}

function invalidateDimensionNetworkGeometryState() {
  state.dimensionGraphResult = null;
  state.dimensionGraphSolvedGeometrySignature = null;
  state.dimensionGraphAdjustmentUndo = null;
  const box = $("#dimensionNetworkResult");
  if (box) {
    box.replaceChildren();
    box.classList.add("hidden");
    box.removeAttribute("data-status");
  }
}


function junctionCandidateHasConflict(candidate, candidateIndex) {
  const keys = new Set((candidate.endpoints || []).map(junctionEndpointKey));
  return (state.reconstruction?.junction_candidates || []).some((other, index) =>
    index !== candidateIndex && other.review_status === "joined" &&
    (other.endpoints || []).some((reference) => keys.has(junctionEndpointKey(reference)))
  );
}

function renderJunctionReview() {
  const panel = $("#junctionReview");
  if (!panel) return;
  const candidates = state.reconstruction?.junction_candidates || [];
  panel.classList.toggle("hidden", candidates.length === 0);
  $("#junctionReviewSummary").textContent = candidates.length
    ? candidates.filter((item) => item.review_status === "joined").length + " joined · " +
      candidates.filter((item) => item.review_status !== "joined").length + " to review"
    : "No candidates";
  const list = $("#junctionCandidateList");
  list.replaceChildren();
  candidates.forEach((candidate, index) => {
    const card = document.createElement("article");
    const joined = candidate.review_status === "joined";
    const conflict = !joined && junctionCandidateHasConflict(candidate, index);
    const actionable = Array.isArray(candidate.endpoints) && candidate.endpoints.length === 2 &&
      candidate.endpoints.every((item) => item && typeof item.segment_id === "string" &&
        ["start_px", "end_px"].includes(item.endpoint) && item.original_point_px);
    card.className = "junction-candidate";
    card.dataset.state = joined ? "joined" : conflict || !actionable ? "blocked" : "pending";

    const copy = document.createElement("div");
    copy.className = "junction-candidate-copy";
    const title = document.createElement("strong");
    title.textContent = "Possible connection " + (index + 1) + " · " +
      (candidate.source_detection_ids || []).join(" ↔ ");
    const detail = document.createElement("small");
    detail.textContent = actionable
      ? candidate.endpoints.map((item) =>
          item.segment_id + " " + (item.endpoint === "start_px" ? "start" : "end")
        ).join(" ↔ ") + " · " +
        Number(candidate.point_px?.x || 0).toFixed(1) + ", " +
        Number(candidate.point_px?.y || 0).toFixed(1) + " px"
      : "Endpoint references unavailable in this saved project; inspect manually.";
    copy.append(title, detail);

    const button = document.createElement("button");
    button.type = "button";
    button.className = "toolbar-button";
    button.textContent = joined ? "Undo join" :
      conflict ? "Endpoint already joined" : actionable ? "Join endpoints" : "Manual review";
    button.disabled = PREVIEW_MODE || (!joined && (!actionable || conflict));
    button.addEventListener("click", () => {
      if (joined) undoJunctionCandidate(index);
      else applyJunctionCandidate(index);
    });
    card.append(copy, button);
    list.append(card);
  });
}

function applyJunctionCandidate(index) {
  const candidate = state.reconstruction?.junction_candidates?.[index];
  if (!candidate || candidate.review_status === "joined") return;
  if (junctionCandidateHasConflict(candidate, index)) {
    showNotice("Endpoint already joined", "Undo the existing join before using this endpoint in another candidate.");
    return;
  }
  const references = candidate.endpoints || [];
  if (references.length !== 2 || !Number.isFinite(candidate.point_px?.x) ||
      !Number.isFinite(candidate.point_px?.y)) {
    showNotice("Junction cannot be applied", "This candidate does not contain two valid endpoint references.");
    return;
  }
  const resolved = references.map((reference) => {
    const segment = state.geometry.segments.find((item) =>
      item.id === reference.segment_id && item.created_by_reconstruction === true
    );
    const property = reference.endpoint;
    const current = segment && ["start_px", "end_px"].includes(property) ? segment[property] : null;
    return { reference, segment, property, current };
  });
  if (resolved.some((item) => !item.segment || !item.current ||
      !Number.isFinite(item.reference.original_point_px?.x) ||
      !Number.isFinite(item.reference.original_point_px?.y) ||
      Math.hypot(
        item.current.x - item.reference.original_point_px.x,
        item.current.y - item.reference.original_point_px.y
      ) > 0.05)) {
    showNotice("Junction candidate is stale", "One or both wall endpoints have changed since detection. Regenerate the wall draft or inspect this connection manually.");
    return;
  }
  const point = { x: candidate.point_px.x, y: candidate.point_px.y };
  resolved.forEach(({ segment, property }) => {
    segment[property] = { ...point };
  });
  candidate.review_status = "joined";
  syncReconstructionSegmentCopies();
  invalidateDimensionNetworkGeometryState();
  renderGeometryControls();
  if (state.previewUrl) drawDetections(state.previewUrl, state.detections, state.result.image);
  showNotice("Wall endpoints joined", "The two reviewed endpoints now share one coordinate. Inspect the connection and undo it if it does not match the drawing.");
}


function undoJunctionCandidate(index) {
  const candidate = state.reconstruction?.junction_candidates?.[index];
  if (!candidate || candidate.review_status !== "joined") return;
  const references = candidate.endpoints || [];
  if (references.length !== 2 ||
      !Number.isFinite(candidate.point_px?.x) ||
      !Number.isFinite(candidate.point_px?.y)) {
    showNotice("Could not undo junction", "This saved candidate has no complete endpoint references. Leave the geometry unchanged and inspect it manually.");
    return;
  }
  const resolved = references.map((reference) => {
    const segment = state.geometry.segments.find((item) =>
      item.id === reference.segment_id && item.created_by_reconstruction === true
    );
    const point = segment && ["start_px", "end_px"].includes(reference.endpoint)
      ? segment[reference.endpoint] : null;
    return { reference, segment, point };
  });
  if (resolved.some(({ reference, segment, point }) =>
    !segment || !point ||
    !Number.isFinite(reference.original_point_px?.x) ||
    !Number.isFinite(reference.original_point_px?.y) ||
    Math.hypot(
      point.x - candidate.point_px.x,
      point.y - candidate.point_px.y
    ) > 0.05
  )) {
    showNotice(
      "Junction undo is no longer safe",
      "At least one endpoint has changed since it was joined. No geometry was changed; review the current endpoints and adjust them manually."
    );
    return;
  }
  resolved.forEach(({ reference, segment }) => {
    segment[reference.endpoint] = { ...reference.original_point_px };
  });
  candidate.review_status = "pending";
  syncReconstructionSegmentCopies();
  invalidateDimensionNetworkGeometryState();
  renderGeometryControls();
  if (state.previewUrl) drawDetections(state.previewUrl, state.detections, state.result.image);
  showNotice("Wall endpoint join undone", "The original endpoint coordinates have been restored.");
}


function getReviewableRoomLoops() {
  const segments = (state.geometry.segments || []).filter((segment) =>
    segment.created_by_reconstruction === true
  );
  const candidates = (state.reconstruction?.junction_candidates || [])
    .filter((candidate) => candidate.review_status === "joined" &&
      Array.isArray(candidate.endpoints) && candidate.endpoints.length === 2);
  if (segments.length < 3 || candidates.length < 3) return [];

  const parent = new Map();
  const find = (key) => {
    if (!parent.has(key)) parent.set(key, key);
    const value = parent.get(key);
    if (value !== key) parent.set(key, find(value));
    return parent.get(key);
  };
  const union = (left, right) => {
    const a = find(left);
    const b = find(right);
    if (a < b) parent.set(b, a);
    else if (b < a) parent.set(a, b);
  };
  for (const candidate of candidates) {
    union(
      junctionEndpointKey(candidate.endpoints[0]),
      junctionEndpointKey(candidate.endpoints[1])
    );
  }

  const edges = [];
  const nodePoints = new Map();
  const nodePointCounts = new Map();
  for (const segment of segments) {
    const startKey = junctionEndpointKey({ segment_id: segment.id, endpoint: "start_px" });
    const endKey = junctionEndpointKey({ segment_id: segment.id, endpoint: "end_px" });
    const startNode = find(startKey);
    const endNode = find(endKey);
    if (startNode === endNode) continue;
    edges.push({ segmentId: segment.id, startNode, endNode });
    for (const [node, point] of [[startNode, segment.start_px], [endNode, segment.end_px]]) {
      const current = nodePoints.get(node) || { x: 0, y: 0 };
      nodePoints.set(node, { x: current.x + point.x, y: current.y + point.y });
      nodePointCounts.set(node, (nodePointCounts.get(node) || 0) + 1);
    }
  }
  for (const [node, point] of nodePoints) {
    const count = nodePointCounts.get(node) || 1;
    nodePoints.set(node, { x: point.x / count, y: point.y / count });
  }

  const adjacency = new Map();
  const addEdge = (node, edge) => {
    if (!adjacency.has(node)) adjacency.set(node, []);
    adjacency.get(node).push(edge);
  };
  for (const edge of edges) {
    addEdge(edge.startNode, edge);
    addEdge(edge.endNode, edge);
  }
  adjacency.forEach((items) => items.sort((a, b) => a.segmentId.localeCompare(b.segmentId)));

  const visitedNodes = new Set();
  const loops = [];
  for (const startNode of adjacency.keys()) {
    if (visitedNodes.has(startNode)) continue;
    const stack = [startNode];
    const componentNodes = new Set();
    const componentEdges = new Map();
    while (stack.length) {
      const node = stack.pop();
      if (componentNodes.has(node)) continue;
      componentNodes.add(node);
      visitedNodes.add(node);
      for (const edge of adjacency.get(node) || []) {
        componentEdges.set(edge.segmentId, edge);
        const next = edge.startNode === node ? edge.endNode : edge.startNode;
        if (!componentNodes.has(next)) stack.push(next);
      }
    }
    const cycleEdges = [...componentEdges.values()];
    if (cycleEdges.length < 3 || componentNodes.size !== cycleEdges.length ||
        [...componentNodes].some((node) => (adjacency.get(node) || []).length !== 2)) continue;

    const orderedPoints = [];
    const usedEdges = new Set();
    let currentNode = [...componentNodes].sort()[0];
    let previousEdge = null;
    for (let step = 0; step <= cycleEdges.length; step++) {
      if (currentNode === [...componentNodes].sort()[0] && step > 0) break;
      const point = nodePoints.get(currentNode);
      if (!point) break;
      orderedPoints.push({ x: Number(point.x.toFixed(2)), y: Number(point.y.toFixed(2)) });
      const nextEdge = (adjacency.get(currentNode) || []).find((edge) =>
        edge.segmentId !== previousEdge && !usedEdges.has(edge.segmentId)
      );
      if (!nextEdge) break;
      usedEdges.add(nextEdge.segmentId);
      previousEdge = nextEdge.segmentId;
      currentNode = nextEdge.startNode === currentNode ? nextEdge.endNode : nextEdge.startNode;
    }
    if (currentNode !== [...componentNodes].sort()[0] ||
        usedEdges.size !== cycleEdges.length || orderedPoints.length < 3 ||
        !isSimplePolygon(orderedPoints) || polygonAreaPx2(orderedPoints) < 9) continue;
    loops.push({
      id: cycleEdges.map((edge) => edge.segmentId).sort().join("|"),
      segment_ids: cycleEdges.map((edge) => edge.segmentId).sort(),
      vertices_px: orderedPoints,
      area_px2: polygonAreaPx2(orderedPoints)
    });
  }
  return loops.sort((a, b) =>
    a.vertices_px[0].y - b.vertices_px[0].y ||
    a.vertices_px[0].x - b.vertices_px[0].x ||
    a.id.localeCompare(b.id)
  );
}

function roomLoopAlreadyAdded(candidate) {
  const key = candidate.vertices_px
    .map((point) => point.x.toFixed(2) + "," + point.y.toFixed(2))
    .sort().join("|");
  return state.geometry.rooms.some((room) =>
    room.vertices_px.map((point) => point.x.toFixed(2) + "," + point.y.toFixed(2))
      .sort().join("|") === key
  );
}

function renderRoomLoopReview() {
  const panel = $("#roomLoopReview");
  if (!panel) return;
  const loops = getReviewableRoomLoops();
  panel.classList.toggle("hidden", loops.length === 0);
  const addedCount = loops.filter(roomLoopAlreadyAdded).length;
  $("#roomLoopReviewSummary").textContent = loops.length
    ? loops.length + " closed loop" + (loops.length === 1 ? "" : "s") +
      " found · " + addedCount + " already added"
    : "No closed loops";
  const list = $("#roomLoopCandidateList");
  list.replaceChildren();
  loops.forEach((candidate, index) => {
    const card = document.createElement("article");
    card.className = "junction-candidate";
    const added = roomLoopAlreadyAdded(candidate);
    card.dataset.state = added ? "joined" : "pending";
    const copy = document.createElement("div");
    copy.className = "junction-candidate-copy";
    const title = document.createElement("strong");
    title.textContent = "Closed outline " + (index + 1) + " · " +
      candidate.segment_ids.length + " wall edges";
    const detail = document.createElement("small");
    const scaleX = state.reconstruction?.scale?.pixels_per_mm_x;
    const scaleY = state.reconstruction?.scale?.pixels_per_mm_y;
    const areaM2 = scaleX > 0 && scaleY > 0
      ? candidate.area_px2 / (scaleX * scaleY) / 1000000
      : null;
    detail.textContent = areaM2 === null
      ? Math.round(candidate.area_px2) + " px²"
      : areaM2.toFixed(2) + " m² · dimension-scaled draft";
    copy.append(title, detail);
    const button = document.createElement("button");
    button.type = "button";
    button.className = "toolbar-button";
    button.textContent = added ? "Already added" : "Add room outline";
    button.disabled = PREVIEW_MODE || added;
    button.addEventListener("click", () => addRoomLoopCandidate(candidate));
    card.append(copy, button);
    list.append(card);
  });
}

function addRoomLoopCandidate(candidate) {
  if (!candidate || roomLoopAlreadyAdded(candidate)) return;
  let nextId = Math.max(1, state.geometry.nextRoomId || 1);
  let id = "manual-room-" + String(nextId).padStart(3, "0");
  while (state.geometry.rooms.some((room) => room.id === id)) {
    nextId += 1;
    id = "manual-room-" + String(nextId).padStart(3, "0");
  }
  state.geometry.rooms.push({
    id,
    type: "room_polygon",
    source_page_index: state.result?.source?.page_index ?? 0,
    created_by_user: true,
    vertices_px: candidate.vertices_px.map((point) => ({ ...point }))
  });
  state.geometry.nextRoomId = nextId + 1;
  state.geometry.selectedRoomId = id;
  state.geometry.selectedId = null;
  renderGeometryControls();
  if (state.previewUrl) drawDetections(state.previewUrl, state.detections, state.result.image);
  showNotice("Room outline added", "The closed wall loop was added as an editable room polygon. Check its corners and area before exporting.");
}

function renderOpeningReview() {
  const panel = $("#openingReview");
  if (!panel) return;
  const candidates = state.reconstruction?.opening_candidates || [];
  const openings = state.geometry.openings || [];
  panel.classList.toggle("hidden", candidates.length === 0 && openings.length === 0);
  const added = openings.length;
  $("#openingReviewSummary").textContent = candidates.length
    ? added + " added · " + Math.max(0, candidates.length - added) + " to review"
    : added + " opening marker" + (added === 1 ? "" : "s");
  const list = $("#openingCandidateList");
  list.replaceChildren();

  candidates.forEach((candidate) => {
    const marker = openings.find((item) => item.candidate_id === candidate.id);
    const card = document.createElement("article");
    card.className = "junction-candidate";
    card.dataset.state = marker ? "joined" : "pending";
    const copy = document.createElement("div");
    copy.className = "junction-candidate-copy";
    const title = document.createElement("strong");
    title.textContent = "Possible opening · " + Number(candidate.width_mm).toFixed(0) + " mm";
    const detail = document.createElement("small");
    detail.textContent = (candidate.axis === "x" ? "Horizontal wall run" : "Vertical wall run") +
      " · " + candidate.wall_ids.join(" ↔ ");
    copy.append(title, detail);

    const actions = document.createElement("div");
    actions.className = "opening-candidate-actions";
    const select = document.createElement("select");
    select.className = "opening-type-select";
    select.setAttribute("aria-label", "Opening type for " + candidate.id);
    [
      ["door", "Door"],
      ["window", "Window"],
      ["unknown", "Unclassified"]
    ].forEach(([value, label]) => {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = label;
      select.append(option);
    });
    if (marker) select.value = marker.opening_type;
    select.disabled = PREVIEW_MODE || Boolean(marker);
    const button = document.createElement("button");
    button.type = "button";
    button.className = "toolbar-button";
    button.textContent = marker ? "Remove marker" : "Add marker";
    button.disabled = PREVIEW_MODE;
    button.addEventListener("click", () => {
      if (marker) removeOpeningMarker(marker.id);
      else addOpeningCandidate(candidate.id, select.value);
    });
    actions.append(select, button);
    card.append(copy, actions);
    list.append(card);
  });

  openings.filter((marker) => !candidates.some((candidate) => candidate.id === marker.candidate_id))
    .forEach((marker) => {
      const card = document.createElement("article");
      card.className = "junction-candidate";
      const copy = document.createElement("div");
      copy.className = "junction-candidate-copy";
      const title = document.createElement("strong");
      title.textContent = (marker.opening_type === "door" ? "Door" :
        marker.opening_type === "window" ? "Window" : "Opening") + " marker";
      const detail = document.createElement("small");
      detail.textContent = Number(marker.width_mm).toFixed(0) + " mm · " + marker.id;
      copy.append(title, detail);
      const button = document.createElement("button");
      button.type = "button";
      button.className = "toolbar-button";
      button.textContent = "Remove marker";
      button.disabled = PREVIEW_MODE;
      button.addEventListener("click", () => removeOpeningMarker(marker.id));
      card.append(copy, button);
      list.append(card);
    });
}

function addOpeningCandidate(candidateId, openingType) {
  if (PREVIEW_MODE) return;
  const candidate = state.reconstruction?.opening_candidates?.find((item) => item.id === candidateId);
  if (!candidate || state.geometry.openings.some((item) => item.candidate_id === candidateId)) return;
  let nextId = Math.max(1, state.geometry.nextOpeningId || 1);
  let id = "manual-opening-" + String(nextId).padStart(3, "0");
  while (state.geometry.openings.some((item) => item.id === id)) {
    nextId += 1;
    id = "manual-opening-" + String(nextId).padStart(3, "0");
  }
  state.geometry.openings.push({
    id,
    type: "opening_marker",
    opening_type: ["door", "window", "unknown"].includes(openingType) ? openingType : "unknown",
    candidate_id: candidate.id,
    source_detection_ids: [...candidate.wall_ids],
    axis: candidate.axis,
    start_px: { ...candidate.start_px },
    end_px: { ...candidate.end_px },
    width_mm: candidate.width_mm,
    source_page_index: state.result?.source?.page_index ?? 0,
    created_by_user: true
  });
  candidate.review_status = "added";
  state.geometry.nextOpeningId = nextId + 1;
  renderGeometryControls();
  if (state.previewUrl) drawDetections(state.previewUrl, state.detections, state.result.image);
  showNotice("Opening marker added", "The heuristic gap was added as a user-classified CAD marker. Check its position and classification before exporting.");
}

function removeOpeningMarker(openingId) {
  if (PREVIEW_MODE) return;
  const marker = state.geometry.openings.find((item) => item.id === openingId);
  if (!marker) return;
  state.geometry.openings = state.geometry.openings.filter((item) => item.id !== openingId);
  const candidate = state.reconstruction?.opening_candidates?.find((item) => item.id === marker.candidate_id);
  if (candidate) candidate.review_status = "pending";
  renderGeometryControls();
  if (state.previewUrl) drawDetections(state.previewUrl, state.detections, state.result.image);
  showNotice("Opening marker removed", "The source wall-gap suggestion remains available for review.");
}

function renderGeometryControls() {
  const geometry = state.geometry;
  const wallCount = geometry?.segments?.length || 0;
  const reconstructedCount = (geometry?.segments || []).filter((segment) => segment.created_by_reconstruction).length;
  const manualCount = wallCount - reconstructedCount;
  const roomCount = geometry?.rooms?.length || 0;
  const openingCount = geometry?.openings?.length || 0;
  const dimensionCount = collectReviewedDimensionAnnotations().length;
  if (!$("#geometryCount")) return;
  const geometryLabels = [];
  if (manualCount) geometryLabels.push(manualCount + " manual wall" + (manualCount === 1 ? "" : "s"));
  if (reconstructedCount) geometryLabels.push(reconstructedCount + " detected draft");
  if (openingCount) geometryLabels.push(openingCount + " opening marker" + (openingCount === 1 ? "" : "s"));
  $("#geometryCount").textContent = geometryLabels.join(" · ") || "No wall edges yet";
  $("#reconstructWalls").disabled = !state.result || PREVIEW_MODE;
  $("#roomCount").textContent = roomCount + (roomCount === 1 ? " room" : " rooms");
  $("#drawWallTool").disabled = !state.result;
  $("#selectWallTool").disabled = !state.result;
  $("#drawRoomTool").disabled = !state.result;
  $("#finishRoom").disabled = geometry.pendingRoom.length < 3;
  $("#cancelRoom").disabled = geometry.pendingRoom.length === 0;
  $("#undoWall").disabled = manualCount === 0;
  $("#deleteWall").disabled = !geometry.selectedId;
  $("#clearWalls").disabled = wallCount === 0;
  $("#deleteRoom").disabled = !geometry.selectedRoomId;
  $("#clearRooms").disabled = roomCount === 0;
  $("#exportGeometry").disabled = wallCount === 0 && roomCount === 0 && openingCount === 0;
  const noExportGeometry = wallCount === 0 && roomCount === 0 &&
    openingCount === 0 && dimensionCount === 0;
  $("#exportDxf").disabled = PREVIEW_MODE || noExportGeometry;
  $("#exportDwg").disabled = PREVIEW_MODE || noExportGeometry || !state.dwgAvailable;
  $("#drawWallTool").classList.toggle("active-tool", geometry.mode === "draw_wall");
  $("#drawRoomTool").classList.toggle("active-tool", geometry.mode === "draw_room");
  $("#selectWallTool").classList.toggle("active-tool", geometry.mode === "select");
  $("#previewImage").classList.toggle("geometry-drawing", geometry.mode === "draw_wall" || geometry.mode === "draw_room");
  const snapNote = geometry.lastSnap ? " Snapped to " + geometry.lastSnap.id + "." : "";
  if (geometry.mode === "draw_wall") {
    $("#geometryStatus").textContent = (geometry.pendingPoint ? "Start point set. Click the end point." : "Draw mode: click a wall start, then its end.") + snapNote;
  } else if (geometry.mode === "draw_room") {
    $("#geometryStatus").textContent = geometry.pendingRoom.length
      ? geometry.pendingRoom.length + " room vertices placed. Add more points, then Finish room." + snapNote
      : "Room mode: click at least three corners, then Finish room." + snapNote;
  } else if (geometry.selectedRoomId) {
    $("#geometryStatus").textContent = "Selected " + geometry.selectedRoomId + ". Area is shown below.";
  } else if (geometry.selectedId) {
    $("#geometryStatus").textContent = "Selected " + geometry.selectedId + ". Delete it or draw another wall.";
  } else if (state.reconstruction) {
    $("#geometryStatus").textContent = "Dimension-scaled wall-edge draft loaded. Inspect, delete or adjust every generated edge before exporting.";
  } else if (manualCount > 0) {
    $("#geometryStatus").textContent = "Manual wall linework is editable. Add more walls or generate a separate measured draft.";
  } else {
    $("#geometryStatus").textContent = "No wall geometry yet. Generate a measured draft from confirmed dimensions or draw walls manually.";
  }
  const selectedWall = geometry.segments.find((segment) => segment.id === geometry.selectedId);
  const derivedScales = getVerifiedDimensionAxisScales();
  const hasConfirmedAxisScale = Boolean(
    (state.reconstruction?.scale?.pixels_per_mm_x && state.reconstruction?.scale?.pixels_per_mm_y) ||
    (derivedScales.x && derivedScales.y)
  );
  if (selectedWall) {
    const dx = selectedWall.end_px.x - selectedWall.start_px.x;
    const dy = selectedWall.end_px.y - selectedWall.start_px.y;
    const lengthPx = Math.hypot(dx, dy);
    const lengthMm = getSegmentLengthMm(selectedWall);
    $("#wallLength").textContent = Number.isFinite(lengthMm)
      ? (lengthMm / 1000).toFixed(3) + " m (" +
        (hasConfirmedAxisScale ? "axis-corrected confirmed-dimension X/Y scales; review required" : "user-supplied scale; not verified") + ")"
      : lengthPx.toFixed(1) + " px · apply calibration for metric length";
  } else {
    $("#wallLength").textContent = "Select a wall to view its length.";
  }
  refreshWallDimensionOptions();
  const selectedRoom = geometry.rooms.find((room) => room.id === geometry.selectedRoomId);
  if (selectedRoom) {
    const areaPx = polygonAreaPx2(selectedRoom.vertices_px);
    const scaleX = state.reconstruction?.scale?.pixels_per_mm_x;
    const scaleY = state.reconstruction?.scale?.pixels_per_mm_y;
    const pixelsPerMm = state.calibration.applied?.pixels_per_mm;
    if (scaleX > 0 && scaleY > 0) {
      const areaM2 = areaPx / (scaleX * scaleY) / 1000000;
      $("#roomArea").textContent = areaM2.toFixed(3) + " m² (axis scales from confirmed dimensions; draft only)";
    } else if (pixelsPerMm) {
      const areaM2 = areaPx / (pixelsPerMm * pixelsPerMm) / 1000000;
      $("#roomArea").textContent = areaM2.toFixed(3) + " m² (using user-supplied scale; not verified)";
    } else {
      $("#roomArea").textContent = areaPx.toFixed(1) + " px² · apply scale calibration for area units";
    }
  } else {
    $("#roomArea").textContent = "Select a room to view its area.";
  }
  renderJunctionReview();
  renderRoomLoopReview();
  renderOpeningReview();
  updateDimensionNetworkGeometryActions();
}

function setGeometryMode(mode) {
  if (!state.result) return;
  if (state.calibration.picking) {
    state.calibration.picking = false;
    renderCalibrationStatus();
  }
  state.geometry.mode = mode;
  state.geometry.drag = null;
  state.geometry.lastSnap = null;
  if (mode !== "draw_wall") state.geometry.pendingPoint = null;
  if (mode !== "draw_room") state.geometry.pendingRoom = [];
  if (mode !== "select") { state.geometry.selectedId = null; state.geometry.selectedRoomId = null; }
  renderGeometryControls();
  if (state.previewUrl) drawDetections(state.previewUrl, state.detections, state.result.image);
}

function snapPointToGeometry(point) {
  if (!point || !$("#geometrySnap").checked) {
    state.geometry.lastSnap = null;
    return point;
  }
  const candidates = [];
  state.geometry.segments.forEach((segment) => {
    candidates.push({ id: segment.id, point: segment.start_px });
    candidates.push({ id: segment.id, point: segment.end_px });
  });
  state.geometry.rooms.forEach((room) => {
    room.vertices_px.forEach((vertex) => candidates.push({ id: room.id, point: vertex }));
  });
  let nearest = null;
  let nearestDistance = 10;
  candidates.forEach((candidate) => {
    const distance = Math.hypot(point.x - candidate.point.x, point.y - candidate.point.y);
    if (distance <= nearestDistance) {
      nearest = candidate;
      nearestDistance = distance;
    }
  });
  if (!nearest) {
    state.geometry.lastSnap = null;
    return point;
  }
  state.geometry.lastSnap = { id: nearest.id, distance: nearestDistance };
  return { x: nearest.point.x, y: nearest.point.y };
}

function addManualWallPoint(point) {
  if (!point) return;
  point = snapPointToGeometry(point);
  if (!state.geometry.pendingPoint) {
    state.geometry.pendingPoint = point;
  } else {
    const start = state.geometry.pendingPoint;
    const length = Math.hypot(point.x - start.x, point.y - start.y);
    if (length < 3) {
      $("#geometryStatus").textContent = "That segment is too short. Choose a more distant end point.";
      return;
    }
    const id = "manual-wall-" + String(state.geometry.nextId++).padStart(3, "0");
    state.geometry.segments.push({
      id,
      type: "wall_segment",
      start_px: { x: Number(start.x.toFixed(2)), y: Number(start.y.toFixed(2)) },
      end_px: { x: Number(point.x.toFixed(2)), y: Number(point.y.toFixed(2)) },
      source_page_index: state.result?.source?.page_index ?? 0,
      created_by_user: true
    });
    state.geometry.pendingPoint = null;
    state.geometry.selectedId = id;
  }
  renderGeometryControls();
  if (state.previewUrl) drawDetections(state.previewUrl, state.detections, state.result.image);
}

function polygonAreaPx2(vertices) {
  if (!Array.isArray(vertices) || vertices.length < 3) return 0;
  let sum = 0;
  vertices.forEach((point, index) => {
    const next = vertices[(index + 1) % vertices.length];
    sum += point.x * next.y - next.x * point.y;
  });
  return Math.abs(sum) / 2;
}

function pointInPolygon(point, vertices) {
  let inside = false;
  for (let i = 0, j = vertices.length - 1; i < vertices.length; j = i++) {
    const a = vertices[i];
    const b = vertices[j];
    const crosses = ((a.y > point.y) !== (b.y > point.y)) &&
      (point.x < ((b.x - a.x) * (point.y - a.y)) / ((b.y - a.y) || Number.EPSILON) + a.x);
    if (crosses) inside = !inside;
  }
  return inside;
}

function addManualRoomPoint(point) {
  if (!point) return;
  point = snapPointToGeometry(point);
  state.geometry.pendingRoom.push({ x: Number(point.x.toFixed(2)), y: Number(point.y.toFixed(2)) });
  renderGeometryControls();
  if (state.previewUrl) drawDetections(state.previewUrl, state.detections, state.result.image);
}

function segmentsIntersect(a, b, c, d) {
  const cross = (p, q, r) => (q.x - p.x) * (r.y - p.y) - (q.y - p.y) * (r.x - p.x);
  const abC = cross(a, b, c);
  const abD = cross(a, b, d);
  const cdA = cross(c, d, a);
  const cdB = cross(c, d, b);
  return ((abC > 0 && abD < 0) || (abC < 0 && abD > 0)) &&
    ((cdA > 0 && cdB < 0) || (cdA < 0 && cdB > 0));
}

function isSimplePolygon(vertices) {
  if (vertices.length < 3) return false;
  for (let i = 0; i < vertices.length; i += 1) {
    const a = vertices[i];
    const b = vertices[(i + 1) % vertices.length];
    for (let j = i + 1; j < vertices.length; j += 1) {
      if (j === i || j === i + 1 || (i === 0 && j === vertices.length - 1)) continue;
      const c = vertices[j];
      const d = vertices[(j + 1) % vertices.length];
      if (segmentsIntersect(a, b, c, d)) return false;
    }
  }
  return true;
}

function finishManualRoom() {
  const vertices = state.geometry.pendingRoom;
  if (vertices.length < 3) return;
  const area = polygonAreaPx2(vertices);
  const uniqueVertices = new Set(vertices.map((point) => point.x + "," + point.y));
  if (uniqueVertices.size < 3) {
    $("#geometryStatus").textContent = "A room needs at least three distinct corners.";
    return;
  }
  if (!isSimplePolygon(vertices)) {
    $("#geometryStatus").textContent = "This outline crosses itself. Cancel it and trace the room boundary without crossing edges.";
    return;
  }
  if (!Number.isFinite(area) || area < 9) {
    $("#geometryStatus").textContent = "That room outline is too small. Add more widely spaced corners.";
    return;
  }
  const id = "manual-room-" + String(state.geometry.nextRoomId++).padStart(3, "0");
  state.geometry.rooms.push({
    id,
    type: "room_polygon",
    vertices_px: vertices.map((point) => ({ ...point })),
    source_page_index: state.result?.source?.page_index ?? 0,
    created_by_user: true
  });
  state.geometry.pendingRoom = [];
  state.geometry.selectedRoomId = id;
  state.geometry.mode = "select";
  renderGeometryControls();
  if (state.previewUrl) drawDetections(state.previewUrl, state.detections, state.result.image);
}

function cancelManualRoom() {
  state.geometry.pendingRoom = [];
  state.geometry.mode = "select";
  renderGeometryControls();
  if (state.previewUrl) drawDetections(state.previewUrl, state.detections, state.result.image);
}

function deleteSelectedManualRoom() {
  if (!state.geometry.selectedRoomId) return;
  state.geometry.rooms = state.geometry.rooms.filter((room) => room.id !== state.geometry.selectedRoomId);
  state.geometry.selectedRoomId = null;
  renderGeometryControls();
  if (state.previewUrl) drawDetections(state.previewUrl, state.detections, state.result.image);
}

function clearManualRooms() {
  state.geometry.rooms = [];
  state.geometry.pendingRoom = [];
  state.geometry.selectedRoomId = null;
  renderGeometryControls();
  if (state.previewUrl) drawDetections(state.previewUrl, state.detections, state.result.image);
}

function selectManualGeometry(point) {
  if (!point) return;
  const room = [...state.geometry.rooms].reverse().find((item) => pointInPolygon(point, item.vertices_px));
  if (room) {
    state.geometry.selectedRoomId = room.id;
    state.geometry.selectedId = null;
  } else {
    state.geometry.selectedRoomId = null;
    let closest = null;
    let closestDistance = 12;
    for (const segment of state.geometry.segments) {
      const distance = pointToSegmentDistance(point, segment.start_px, segment.end_px);
      if (distance <= closestDistance) {
        closest = segment;
        closestDistance = distance;
      }
    }
    state.geometry.selectedId = closest?.id || null;
  }
  renderGeometryControls();
  if (state.previewUrl) drawDetections(state.previewUrl, state.detections, state.result.image);
}

function handleDrawingClick(event) {
  const suppressedPoint = state.geometry.suppressClickPoint;
  if (suppressedPoint && performance.now() <= state.geometry.suppressClickUntil &&
      Math.hypot(event.clientX - suppressedPoint.x, event.clientY - suppressedPoint.y) <= 4) {
    state.geometry.suppressClickPoint = null;
    state.geometry.suppressClickUntil = 0;
    return;
  }
  state.geometry.suppressClickPoint = null;
  state.geometry.suppressClickUntil = 0;
  if (!state.result) return;
  if (state.calibration.picking) return addCalibrationPoint(event);
  const point = getSourcePoint(event);
  if (state.geometry.mode === "draw_wall") return addManualWallPoint(point);
  if (state.geometry.mode === "draw_room") return addManualRoomPoint(point);
  if (state.geometry.mode === "select") return selectManualGeometry(point);
}

function undoManualWall() {
  let lastManualIndex = -1;
  for (let index = state.geometry.segments.length - 1; index >= 0; index -= 1) {
    if (state.geometry.segments[index].created_by_user === true) {
      lastManualIndex = index;
      break;
    }
  }
  if (lastManualIndex < 0) return;
  const [removed] = state.geometry.segments.splice(lastManualIndex, 1);
  if (state.geometry.selectedId === removed.id) state.geometry.selectedId = null;
  renderGeometryControls();
  if (state.previewUrl) drawDetections(state.previewUrl, state.detections, state.result.image);
}

function deleteSelectedManualWall() {
  if (!state.geometry.selectedId) return;
  const removed = state.geometry.segments.find((segment) => segment.id === state.geometry.selectedId);
  if (!removed) {
    state.geometry.selectedId = null;
    renderGeometryControls();
    return;
  }
  state.geometry.segments = state.geometry.segments.filter((segment) => segment.id !== removed.id);

  if (removed.created_by_reconstruction && state.reconstruction) {
    // Drop review candidates that refer to the deleted edge and synchronise
    // the saved reconstruction copy with the geometry still on the canvas.
    syncReconstructionSegmentCopies();
    invalidateDimensionNetworkGeometryState();
  }

  if (!state.geometry.segments.some((segment) => segment.created_by_reconstruction)) {
    state.reconstruction = null;
    $("#reconstructionStatus").textContent = "No generated wall edges remain.";
    $("#reconstructionStatus").dataset.state = "";
    renderCalibrationStatus();
  } else if (removed.created_by_reconstruction) {
    $("#reconstructionStatus").textContent =
      "One detected wall-face edge was removed. " +
      state.geometry.segments.filter((segment) => segment.created_by_reconstruction).length +
      " generated edges remain; review the remaining junction candidates.";
    $("#reconstructionStatus").dataset.state = "warning";
  }
  state.geometry.selectedId = null;
  renderGeometryControls();
  if (state.previewUrl) drawDetections(state.previewUrl, state.detections, state.result.image);
}


function clearManualWalls() {
  state.geometry.segments = [];
  state.reconstruction = null;
  $("#reconstructionStatus").textContent = "Wall geometry cleared. Generate a new draft or draw manually.";
  $("#reconstructionStatus").dataset.state = "";
  state.geometry.pendingPoint = null;
  state.geometry.selectedId = null;
  renderGeometryControls();
  if (state.previewUrl) drawDetections(state.previewUrl, state.detections, state.result.image);
}

async function reconstructWallDraft() {
  if (!state.result || PREVIEW_MODE) return;
  const button = $("#reconstructWalls");
  const output = $("#reconstructionStatus");
  const originalText = button.textContent;
  const regions = state.result.dimension_regions || [];
  const rows = [...document.querySelectorAll(".dimension-text-item")];
  const dimensions = regions.map((region) => {
    const row = rows.find((item) => item.dataset.detectionId === region.id);
    const text = row?.querySelector(".dimension-text-value")?.value.trim() || "";
    const selectedLineId = row?.querySelector(".dimension-line-select")?.value || null;
    const spanSelect = row?.querySelector(".dimension-wall-span-select");
    const associationConfirmed = Boolean(row?.querySelector(".dimension-association-verified-input")?.checked);
    const association = region.association || {};
    const selectedLine = (association.candidate_lines || []).find(
      (candidate) => candidate.dimension_line_id === selectedLineId
    );
    const selectedSpan = spanSelect && spanSelect.value !== ""
      ? selectedLine?.wall_spans?.[Number(spanSelect.value)]
      : null;
    return {
      detection_id: region.id,
      raw_text: text,
      text_verified: Boolean(row?.querySelector(".dimension-text-verified-input")?.checked),
      association_confirmed: associationConfirmed,
      dimension_line_id: selectedLineId,
      wall_ids: selectedSpan?.wall_ids || []
    };
  });

  button.disabled = true;
  button.textContent = "Generating wall-edge draft…";
  output.dataset.state = "";
  output.textContent = "Checking verified dimensions and rebuilding the candidate wall edges…";
  try {
    const response = await fetch("/api/reconstruct-wall-draft", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        source_width: state.result.image.width,
        source_height: state.result.image.height,
        source_page_index: state.result.source?.page_index ?? 0,
        default_unit: $("#drawingDimensionUnit").value || null,
        detections: state.result.detections || [],
        dimensions
      })
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.detail || "The measured wall draft could not be built.");

    const manualSegments = state.geometry.segments.filter((segment) => !segment.created_by_reconstruction);
    state.geometry.segments = [...manualSegments, ...(result.segments || [])];
    state.geometry.selectedId = null;
    state.reconstruction = result;
    state.dimensionGraphResult = null;
    state.dimensionGraphSolvedGeometrySignature = null;
    state.dimensionGraphAdjustmentUndo = null;
    const networkResult = $("#dimensionNetworkResult");
    networkResult.replaceChildren();
    networkResult.classList.add("hidden");
    networkResult.removeAttribute("data-status");
    state.calibration = { points: [], picking: false, applied: null };
    renderCalibrationStatus();
    renderGeometryControls();
    const skipped = result.skipped_walls?.length || 0;
    const junctions = result.junction_candidates?.length || 0;
    const openings = result.opening_candidates?.length || 0;
    output.dataset.state = skipped ? "warning" : "success";
    output.textContent =
      "Created " + result.segments.length + " editable wall-face edges from " +
      result.wall_regions_used + " detected wall regions. X scale " +
      result.scale.pixels_per_mm_x.toFixed(6) + " px/mm; Y scale " +
      result.scale.pixels_per_mm_y.toFixed(6) + " px/mm. " +
      (skipped ? skipped + " ambiguous wall regions were skipped. " : "") +
      (junctions ? junctions + " possible wall junctions need review below. " :
        "No endpoint junction candidates found. ") +
      (openings ? openings + " possible wall gaps need classification below. " :
        "No wall gaps passed the opening heuristic. ") +
      "No junctions or openings have been applied automatically.";
    if (state.previewUrl) drawDetections(state.previewUrl, state.detections, state.result.image);
    showNotice("Wall draft generated", result.warnings?.join(" ") || "Review all generated wall edges against the source.");
  } catch (error) {
    output.dataset.state = "error";
    output.textContent = error.message || "The wall draft could not be generated.";
  } finally {
    button.textContent = originalText;
    button.disabled = !state.result;
  }
}

function getVerifiedDimensionAxisScales() {
  if (!state.result) return { x: null, y: null };
  const detections = new Map((state.result.detections || []).map((item) => [item.id, item]));
  const rows = [...document.querySelectorAll(".dimension-text-item")];
  const samples = { x: [], y: [] };

  (state.result.dimension_regions || []).forEach((region) => {
    const row = rows.find((item) => item.dataset.detectionId === region.id);
    if (!row ||
        !row.querySelector(".dimension-text-verified-input")?.checked ||
        !row.querySelector(".dimension-association-verified-input")?.checked ||
        row.dataset.dimensionType !== "linear") return;
    const valueMm = Number(row.dataset.parsedValueMm);
    if (!Number.isFinite(valueMm) || valueMm <= 0) return;
    const lineId = row.querySelector(".dimension-line-select")?.value || "";
    const line = (region.association?.candidate_lines || [])
      .find((item) => item.dimension_line_id === lineId);
    const spanSelect = row.querySelector(".dimension-wall-span-select");
    const spanIndex = spanSelect && spanSelect.value !== "" ? Number(spanSelect.value) : -1;
    const span = Number.isInteger(spanIndex) && spanIndex >= 0 ? line?.wall_spans?.[spanIndex] : null;
    if (!line || !span || !Array.isArray(span.wall_ids) || span.wall_ids.length !== 2) return;
    const walls = span.wall_ids.map((id) => {
      const detection = detections.get(id);
      const box = detection?.bbox;
      if (!detection || detection.class_name !== "wall" || !box ||
          ![box.x1, box.y1, box.x2, box.y2].every(Number.isFinite)) return null;
      return { box, centreX: (box.x1 + box.x2) / 2, centreY: (box.y1 + box.y2) / 2 };
    });
    if (walls.some((wall) => !wall)) return;
    let axis;
    let spanPx;
    if (line.orientation === "horizontal") {
      axis = "x";
      walls.sort((left, right) => left.centreX - right.centreX);
      spanPx = walls[1].box.x1 - walls[0].box.x2;
    } else if (line.orientation === "vertical") {
      axis = "y";
      walls.sort((left, right) => left.centreY - right.centreY);
      spanPx = walls[1].box.y1 - walls[0].box.y2;
    } else {
      return;
    }
    if (!Number.isFinite(spanPx) || spanPx <= 0) return;
    samples[axis].push(spanPx / valueMm);
  });

  const robustScale = (values) => {
    if (!values.length) return null;
    const sorted = [...values].sort((left, right) => left - right);
    const middle = Math.floor(sorted.length / 2);
    const median = sorted.length % 2
      ? sorted[middle]
      : (sorted[middle - 1] + sorted[middle]) / 2;
    const tolerance = Math.max(median * 0.03, 0.05);
    return sorted.every((value) => Math.abs(value - median) <= tolerance) ? median : null;
  };
  return { x: robustScale(samples.x), y: robustScale(samples.y) };
}

function collectReviewedDimensionAnnotations() {
  if (!state.result) return [];
  const derivedScales = getVerifiedDimensionAxisScales();
  const hasAxisScale = Boolean(
    (state.reconstruction?.scale?.pixels_per_mm_x && state.reconstruction?.scale?.pixels_per_mm_y) ||
    (derivedScales.x && derivedScales.y)
  );
  const uniformScale = state.calibration.applied?.pixels_per_mm;
  if (!hasAxisScale && !(Number.isFinite(uniformScale) && uniformScale > 0)) return [];

  const detections = new Map((state.result.detections || []).map((item) => [item.id, item]));
  const rows = [...document.querySelectorAll(".dimension-text-item")];
  const annotations = [];
  (state.result.dimension_regions || []).forEach((region) => {
    const row = rows.find((item) => item.dataset.detectionId === region.id);
    if (!row ||
        !row.querySelector(".dimension-text-verified-input")?.checked ||
        !row.querySelector(".dimension-association-verified-input")?.checked ||
        row.dataset.dimensionType !== "linear") return;
    const valueMm = Number(row.dataset.parsedValueMm);
    const label = row.querySelector(".dimension-text-value")?.value.trim() || "";
    if (!Number.isFinite(valueMm) || valueMm <= 0 || !label) return;

    const lineId = row.querySelector(".dimension-line-select")?.value || "";
    const line = (region.association?.candidate_lines || [])
      .find((item) => item.dimension_line_id === lineId);
    const spanSelect = row.querySelector(".dimension-wall-span-select");
    const spanIndex = spanSelect && spanSelect.value !== "" ? Number(spanSelect.value) : -1;
    const span = Number.isInteger(spanIndex) && spanIndex >= 0 ? line?.wall_spans?.[spanIndex] : null;
    const lineDetection = detections.get(lineId);
    if (!line || !span || !lineDetection || lineDetection.class_name !== "dimension_line" ||
        !Array.isArray(span.wall_ids) || span.wall_ids.length !== 2) return;
    const boxes = span.wall_ids.map((id) => {
      const detection = detections.get(id);
      const box = detection?.bbox;
      if (!detection || detection.class_name !== "wall" || !box ||
          ![box.x1, box.y1, box.x2, box.y2].every(Number.isFinite)) return null;
      return { id, box, centreX: (box.x1 + box.x2) / 2, centreY: (box.y1 + box.y2) / 2 };
    });
    if (boxes.some((item) => !item)) return;

    let axis;
    let startPx;
    let endPx;
    if (line.orientation === "horizontal") {
      axis = "x";
      boxes.sort((left, right) => left.centreX - right.centreX);
      const y = (lineDetection.bbox.y1 + lineDetection.bbox.y2) / 2;
      startPx = { x: boxes[0].box.x2, y };
      endPx = { x: boxes[1].box.x1, y };
    } else if (line.orientation === "vertical") {
      axis = "y";
      boxes.sort((left, right) => left.centreY - right.centreY);
      const x = (lineDetection.bbox.x1 + lineDetection.bbox.x2) / 2;
      startPx = { x, y: boxes[0].box.y2 };
      endPx = { x, y: boxes[1].box.y1 };
    } else {
      return;
    }
    if (Math.hypot(endPx.x - startPx.x, endPx.y - startPx.y) < 1) return;
    const unitAssumed = row.dataset.dimensionUnitAssumed === "true";
    const assumedUnit = unitAssumed ? ($("#drawingDimensionUnit")?.value || null) : null;
    if (unitAssumed && !assumedUnit) return;
    annotations.push({
      id: "dimension-" + region.id,
      label,
      value_mm: Number(valueMm.toFixed(6)),
      axis,
      start_px: startPx,
      end_px: endPx,
      label_px: {
        x: (region.bbox.x1 + region.bbox.x2) / 2,
        y: (region.bbox.y1 + region.bbox.y2) / 2
      },
      source_detection_id: region.id,
      unit_assumed: unitAssumed,
      assumed_unit: assumedUnit
    });
  });
  return annotations;
}

function buildGeometryExportPayload() {
  if (!state.result) return null;
  const dimensions = collectReviewedDimensionAnnotations();
  if (!state.geometry.segments.length && !state.geometry.rooms.length &&
      !state.geometry.openings.length && !dimensions.length) return null;
  const derivedScales = getVerifiedDimensionAxisScales();
  const scaleX = state.reconstruction?.scale?.pixels_per_mm_x || derivedScales.x;
  const scaleY = state.reconstruction?.scale?.pixels_per_mm_y || derivedScales.y;
  const hasAxisScale = Boolean(scaleX && scaleY);
  return {
    hasReconstructionScale: hasAxisScale,
    payload: {
      source_width: state.result.image.width,
      source_height: state.result.image.height,
      pixels_per_mm: hasAxisScale ? null : state.calibration.applied?.pixels_per_mm ?? null,
      pixels_per_mm_x: hasAxisScale ? scaleX : null,
      pixels_per_mm_y: hasAxisScale ? scaleY : null,
      segments: state.geometry.segments.map((segment) => ({
        id: segment.id,
        start_px: segment.start_px,
        end_px: segment.end_px,
        source_detection_id: segment.created_by_reconstruction ? segment.source_detection_id : null
      })),
      rooms: state.geometry.rooms.map((room) => ({
        id: room.id,
        vertices_px: room.vertices_px
      })),
      openings: state.geometry.openings.map((opening) => ({
        id: opening.id,
        opening_type: opening.opening_type,
        start_px: opening.start_px,
        end_px: opening.end_px,
        source_detection_ids: opening.source_detection_ids
      })),
      dimensions
    }
  };
}

async function exportManualGeometryDxf() {
  const bundle = buildGeometryExportPayload();
  if (!bundle) return;
  const { payload, hasReconstructionScale } = bundle;
  const button = $("#exportDxf");
  button.disabled = true;
  const originalText = button.textContent;
  button.textContent = "Preparing DXF…";
  try {
    const response = await fetch("/api/export-dxf", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    if (!response.ok) {
      const detail = await response.json().catch(() => ({}));
      throw new Error(detail.detail || "The DXF export could not be created.");
    }
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = ((state.file?.name || "drawing").replace(/\.[^.]+$/, "") || "drawing") +
      (hasReconstructionScale ? "-measured-wall-draft.dxf" : "-manual-geometry.dxf");
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    $("#geometryStatus").textContent = hasReconstructionScale
      ? "DXF exported in millimetres using confirmed X/Y dimension scales. Reviewed dimension lines and text are on DIMENSIONS; detected wall edges remain on DETECTED_WALL_DRAFT."
      : payload.pixels_per_mm
        ? "DXF exported in millimetres using the user-supplied scale. Reviewed dimension annotations are on DIMENSIONS."
        : "DXF exported with unitless source-pixel coordinates. Apply scale calibration before exporting metric dimension annotations.";
  } catch (error) {
    $("#geometryStatus").textContent = "DXF export failed: " + (error.message || "API unavailable");
  } finally {
    button.textContent = originalText;
    button.disabled = state.geometry.segments.length === 0 && state.geometry.rooms.length === 0 &&
      state.geometry.openings.length === 0 && collectReviewedDimensionAnnotations().length === 0;
  }
}


async function exportManualGeometryDwg() {
  const bundle = buildGeometryExportPayload();
  if (!bundle || !state.dwgAvailable) return;
  const { payload } = bundle;
  const button = $("#exportDwg");
  button.disabled = true;
  const originalText = button.textContent;
  button.textContent = "Preparing DWG…";
  $("#dwgStatus").textContent = "Converting the reviewed DXF geometry to AutoCAD R2018 DWG…";
  try {
    const response = await fetch("/api/export-dwg", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    if (!response.ok) {
      const detail = await response.json().catch(() => ({}));
      throw new Error(detail.detail || "The DWG export could not be created.");
    }
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = ((state.file?.name || "drawing").replace(/\.[^.]+$/, "") || "drawing") + ".dwg";
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    $("#dwgStatus").textContent = "DWG exported in AutoCAD R2018 format. Review the file in a CAD application before relying on its measurements.";
  } catch (error) {
    $("#dwgStatus").textContent = "DWG export failed: " + (error.message || "ODA converter unavailable");
  } finally {
    button.textContent = originalText;
    button.disabled = !state.dwgAvailable || !buildGeometryExportPayload();
  }
}

async function loadDwgCapability() {
  const status = $("#dwgStatus");
  if (PREVIEW_MODE) {
    state.dwgAvailable = false;
    status.textContent = "";
    renderGeometryControls();
    return;
  }
  try {
    const response = await fetch("/api/dwg-capability");
    if (!response.ok) throw new Error("DWG capability check failed.");
    const result = await response.json();
    state.dwgAvailable = Boolean(result.available);
    status.textContent = result.message || (state.dwgAvailable
      ? "DWG export ready."
      : "Install ODA File Converter to enable DWG export. DXF export remains available.");
    if (!state.dwgAvailable) {
      const link = document.createElement("a");
      link.href = "https://www.opendesign.com/guestfiles/oda_file_converter";
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = "Get ODA File Converter";
      status.append(" ", link);
    }
  } catch (_error) {
    state.dwgAvailable = false;
    status.textContent = "DWG converter status unavailable. DXF export remains available.";
  }
  renderGeometryControls();
}

function exportManualGeometrySvg() {
  if (!state.result || (!state.geometry.segments.length && !state.geometry.rooms.length && !state.geometry.openings.length)) return;
  const width = state.result.image.width;
  const height = state.result.image.height;
  const scaleX = state.reconstruction?.scale?.pixels_per_mm_x || state.calibration.applied?.pixels_per_mm;
  const scaleY = state.reconstruction?.scale?.pixels_per_mm_y || state.calibration.applied?.pixels_per_mm;
  const physicalWidth = scaleX ? (width / scaleX).toFixed(3) + "mm" : width + "px";
  const physicalHeight = scaleY ? (height / scaleY).toFixed(3) + "mm" : height + "px";
  const polygons = state.geometry.rooms.map((room) =>
    '<polygon id="' + room.id + '" points="' + room.vertices_px.map((point) => point.x + "," + point.y).join(" ") +
    '" fill="rgba(36,132,100,0.12)" stroke="#248464" stroke-width="4" />'
  );
  const lines = state.geometry.segments.map((segment) =>
    '<line id="' + segment.id + '" data-source="' + (segment.created_by_reconstruction ? "detected-wall-draft" : "manual") +
    '" x1="' + segment.start_px.x + '" y1="' + segment.start_px.y +
    '" x2="' + segment.end_px.x + '" y2="' + segment.end_px.y +
    '" stroke="' + (segment.created_by_reconstruction ? "#c47734" : "#172b4d") +
    '" stroke-width="6" stroke-linecap="round" />'
  );
  const openingLines = state.geometry.openings.map((opening) =>
    '<line id="' + opening.id + '" data-opening-type="' + opening.opening_type +
    '" x1="' + opening.start_px.x + '" y1="' + opening.start_px.y +
    '" x2="' + opening.end_px.x + '" y2="' + opening.end_px.y +
    '" stroke="' + (opening.opening_type === "door" ? "#c47734" : opening.opening_type === "window" ? "#4778a8" : "#7a6b91") +
    '" stroke-width="5" />'
  );
  const elements = [...polygons, ...lines, ...openingLines].join("\n  ");
  const svg = '<?xml version="1.0" encoding="UTF-8"?>\n' +
    '<svg xmlns="http://www.w3.org/2000/svg" width="' + physicalWidth + '" height="' + physicalHeight +
    '" viewBox="0 0 ' + width + ' ' + height + '" preserveAspectRatio="none">\n' +
    '  <metadata>Planline editable linework: ' + state.geometry.segments.length + ' wall edges, ' +
    state.geometry.rooms.length + ' room polygons and ' + state.geometry.openings.length + ' opening markers. Coordinates are in original source-image pixels. ' +
    (state.reconstruction ? 'Wall draft uses X/Y scales derived from confirmed dimensions and remains unverified.' :
      scaleX && scaleY ? 'Physical scale uses an explicit user reference; it is not verified geometry.' : 'No physical scale is embedded.') +
    '</metadata>\n  ' + elements + '\n</svg>';
  const blob = new Blob([svg], { type: "image/svg+xml" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = ((state.file?.name || "drawing").replace(/\.[^.]+$/, "") || "drawing") + "-manual-geometry.svg";
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

$("#drawWallTool").addEventListener("click", () => { workflowNavigationStage = null; setGeometryMode("draw_wall"); updateWorkflow("draw"); });
$("#drawRoomTool").addEventListener("click", () => { workflowNavigationStage = null; setGeometryMode("draw_room"); updateWorkflow("draw"); });
$("#finishRoom").addEventListener("click", finishManualRoom);
$("#cancelRoom").addEventListener("click", cancelManualRoom);
$("#deleteRoom").addEventListener("click", deleteSelectedManualRoom);
$("#clearRooms").addEventListener("click", clearManualRooms);
$("#selectWallTool").addEventListener("click", () => setGeometryMode("select"));
$("#undoWall").addEventListener("click", undoManualWall);
$("#deleteWall").addEventListener("click", deleteSelectedManualWall);
$("#clearWalls").addEventListener("click", () => {
  clearManualWalls();
  $("#reconstructionStatus").textContent = "All wall edges cleared, including any generated draft.";
});
$("#exportGeometry").addEventListener("click", exportManualGeometrySvg);
$("#exportDxf").addEventListener("click", exportManualGeometryDxf);
$("#exportDwg").addEventListener("click", exportManualGeometryDwg);
$("#reconstructWalls").addEventListener("click", reconstructWallDraft);
$("#wallDimensionSelect").addEventListener("change", updateWallDimensionCheckControls);
$("#wallDimensionTolerance").addEventListener("input", updateWallDimensionCheckControls);
$("#checkWallDimension").addEventListener("click", compareSelectedWallToDimension);

$("#previewImage").addEventListener("click", handleDrawingClick);
function beginWallEndpointDrag(event) {
  if (event.button !== 0 || !state.result || state.geometry.mode !== "select") return;
  const point = getSourcePoint(event);
  if (!point) return;

  const selectedRoom = state.geometry.rooms.find((item) => item.id === state.geometry.selectedRoomId);
  const roomCandidates = selectedRoom
    ? [selectedRoom]
    : [...state.geometry.rooms].reverse();
  let nearestRoomVertex = null;
  let nearestRoomDistance = 14;
  roomCandidates.forEach((room) => {
    room.vertices_px.forEach((vertex, index) => {
      const distance = Math.hypot(point.x - vertex.x, point.y - vertex.y);
      if (distance <= nearestRoomDistance) {
        nearestRoomVertex = { room, index, vertex };
        nearestRoomDistance = distance;
      }
    });
  });
  if (nearestRoomVertex) {
    state.geometry.selectedRoomId = nearestRoomVertex.room.id;
    state.geometry.selectedId = null;
    state.geometry.drag = {
      roomId: nearestRoomVertex.room.id,
      vertexIndex: nearestRoomVertex.index,
      originalPoint: { ...nearestRoomVertex.vertex },
      pointerId: event.pointerId
    };
  } else if (state.geometry.selectedId) {
    const segment = state.geometry.segments.find((item) => item.id === state.geometry.selectedId);
    if (!segment) return;
    const endpoints = [
      { key: "start_px", point: segment.start_px },
      { key: "end_px", point: segment.end_px }
    ];
    endpoints.sort((a, b) =>
      Math.hypot(point.x - a.point.x, point.y - a.point.y) -
      Math.hypot(point.x - b.point.x, point.y - b.point.y)
    );
    const nearest = endpoints[0];
    if (Math.hypot(point.x - nearest.point.x, point.y - nearest.point.y) > 14) return;
    state.geometry.drag = {
      segmentId: segment.id,
      endpoint: nearest.key,
      originalPoint: { ...nearest.point },
      pointerId: event.pointerId
    };
  } else {
    return;
  }
  $("#canvasWrap").setPointerCapture(event.pointerId);
  event.preventDefault();
}

function moveWallEndpointDrag(event) {
  const drag = state.geometry.drag;
  if (!drag || drag.pointerId !== event.pointerId) return;
  const point = getSourcePoint(event);
  if (!point) return;
  if (drag.roomId) {
    const room = state.geometry.rooms.find((item) => item.id === drag.roomId);
    if (!room) return;
    room.vertices_px[drag.vertexIndex] = { x: Number(point.x.toFixed(2)), y: Number(point.y.toFixed(2)) };
  } else {
    const segment = state.geometry.segments.find((item) => item.id === drag.segmentId);
    if (!segment) return;
    segment[drag.endpoint] = { x: Number(point.x.toFixed(2)), y: Number(point.y.toFixed(2)) };
  }
  renderGeometryControls();
  if (state.previewUrl) drawDetections(state.previewUrl, state.detections, state.result.image);
}

function endWallEndpointDrag(event) {
  const drag = state.geometry.drag;
  if (!drag || drag.pointerId !== event.pointerId) return;
  if (drag.roomId) {
    const room = state.geometry.rooms.find((item) => item.id === drag.roomId);
    if (room && (!isSimplePolygon(room.vertices_px) || polygonAreaPx2(room.vertices_px) < 9)) {
      room.vertices_px[drag.vertexIndex] = { ...drag.originalPoint };
      showNotice("Room corner not moved", "That edit would make the room outline invalid or self-crossing.");
    }
  } else {
    const segment = state.geometry.segments.find((item) => item.id === drag.segmentId);
    if (segment && Math.hypot(segment.end_px.x - segment.start_px.x, segment.end_px.y - segment.start_px.y) < 3) {
      segment[drag.endpoint] = { ...drag.originalPoint };
      showNotice("Wall endpoint not moved", "A wall segment must remain at least three source pixels long.");
    } else if (segment?.created_by_reconstruction) {
      syncReconstructionSegmentCopies();
      invalidateDimensionNetworkGeometryState();
    }
  }
  state.geometry.drag = null;
  state.geometry.suppressNextClick = true;
  window.setTimeout(() => { state.geometry.suppressNextClick = false; }, 250);
  renderGeometryControls();
  if (state.previewUrl) drawDetections(state.previewUrl, state.detections, state.result.image);
}


$("#previewImage").addEventListener("pointerdown", beginWallEndpointDrag, true);
window.addEventListener("pointermove", moveWallEndpointDrag, true);
window.addEventListener("pointerup", endWallEndpointDrag, true);
window.addEventListener("pointercancel", endWallEndpointDrag, true);


function renderResults(payload) {
  const manualPreviewOnly = payload.analysis_mode === "manual_geometry_only";
  // Use the established analysed workspace layout; the visible status still distinguishes manual-only work.
  document.body.dataset.planlineStage = "analysed";
  state.detectionOverrides = {};
  const detections = payload.detections || [];
  if (!manualPreviewOnly) {
    $("#candidateReview h2").textContent = "Candidate regions";
    $("#candidateReview .eyebrow").textContent = "03 / REVIEW DETECTIONS";
    $(".review-toolbar")?.classList.remove("hidden", "manual-preview-toolbar");
    $("#detectionList").classList.remove("hidden");
    $("#noDetectionMatches").classList.remove("hidden");
    $(".limitations")?.classList.remove("hidden");
  }
  if (payload.source?.source_type === "pdf") {
    const pageNumber = Number(payload.source.page_index || 0) + 1;
    const pageCount = Number(payload.source.page_count || 1);
    $("#pdfPageControl").classList.remove("hidden");
    $("#pdfPageNumber").value = String(pageNumber);
    $("#pdfPageNumber").max = String(pageCount);
    $("#pdfPageCount").textContent = `Page ${pageNumber} of ${pageCount}`;
  } else {
    $("#pdfPageControl").classList.add("hidden");
  }
  $("#exportReview").disabled = false;
  $("#saveProject").disabled = false;
  $("#saveProject").title = "Save project (Ctrl/Cmd+S)";
  $("#brightnessControl").value = String(payload.preprocessing?.brightness ?? 0);
  $("#contrastControl").value = String(payload.preprocessing?.contrast ?? 1);
  $("#brightnessValue").textContent = String(payload.preprocessing?.brightness ?? 0);
  $("#contrastValue").textContent = Number(payload.preprocessing?.contrast ?? 1).toFixed(2) + "×";
  $("#startCalibration").disabled = false;
  renderCalibrationStatus();
  renderGeometryControls();
  $("#sourceState").textContent = manualPreviewOnly ? "Loaded locally" : "Analysed";
  $("#viewTag").textContent = manualPreviewOnly ? "LOCAL MANUAL EDITOR" : "DETECTION OVERLAY";
  $("#imageDimensions").textContent = payload.image.width + " × " + payload.image.height + " px";
  $("#detectionCount").textContent = manualPreviewOnly ? "AI analysis not run" : detections.length + " detected regions";
  $("#resultStatus").textContent = manualPreviewOnly ? "MANUAL EDITING" : "DETECTION COMPLETE";
  $("#notice").classList.add("hidden");
  $("#summary").innerHTML = "";
  const counts = payload.counts || {};
  const classes = ["wall", "dimension_line", "dimension_value"];
  classes.forEach((name) => {
    const card = document.createElement("div");
    card.className = "summary-card";
    const value = document.createElement("strong");
    value.textContent = counts[name] || 0;
    const label = document.createElement("span");
    label.textContent = name.replaceAll("_", " ");
    card.append(value, label);
    $("#summary").append(card);
  });
  $("#summary").classList.toggle("hidden", manualPreviewOnly);
  $("#detectionList").innerHTML = "";
  $("#selectedDetection").classList.add("hidden");
  $("#noDetectionMatches").classList.add("hidden");
  state.selectedId = null;
  detections.forEach((d) => {
    const row = document.createElement("button");
    row.type = "button";
    row.className = "detection-row";
    row.setAttribute("aria-pressed", "false");
    row.addEventListener("click", () => { state.selectedId = d.id; renderDetectionRows(detections); drawDetections(state.previewUrl, detections, payload.image); });
    const id = document.createElement("span");
    id.className = "det-id";
    id.textContent = d.id;
    const name = document.createElement("span");
    name.className = "det-name";
    name.textContent = d.class_name.replaceAll("_", " ");
    const box = document.createElement("span");
    box.className = "det-box";
    box.textContent = Math.round(d.bbox.width) + " × " + Math.round(d.bbox.height) + " px";
    const confidence = document.createElement("span");
    confidence.className = "confidence";
    confidence.textContent = Math.round(d.confidence * 100) + "% score";
    row.append(id, name, box, confidence);
    row.dataset.className = d.class_name;
    row.dataset.detectionId = d.id;
    $("#detectionList").append(row);
  });
  renderDetectionRows(detections);
  if (manualPreviewOnly) {
    $("#dimensionTextReview").classList.add("hidden");
    $("#dimensionTextReview").open = false;
    $("#candidateReview h2").textContent = "Manual editing";
    $("#candidateReview .eyebrow").textContent = "03 / MANUAL EDITING";
    const reviewToolbar = $(".review-toolbar");
    reviewToolbar?.classList.remove("hidden");
    reviewToolbar?.classList.add("manual-preview-toolbar");
    $("#summary").classList.add("hidden");
    $("#detectionList").classList.add("hidden");
    $("#noDetectionMatches").classList.add("hidden");
    $("#selectedDetection").classList.add("hidden");
    $(".limitations")?.classList.add("hidden");
  } else {
    renderDimensionTextReview(payload.dimension_regions || []);
  }
  const requestedTarget = window.location.hash.slice(1);
  if (["candidateReview", "dimensionTextReview", "geometryDetails", "manualGeometry"].includes(requestedTarget)) {
    revealDrawingTarget(window.location.hash);
  }
  const notes = (payload.notes || []).join(" ");
  if (manualPreviewOnly) {
    showNotice("Manual editing ready", "No AI analysis has been run. Geometry created here is user-drawn and has not been independently validated.");
  } else {
    showNotice(detections.length ? "Detection complete" : "No candidates found", detections.length ? notes : "Try lowering the detector threshold. " + notes);
  }
  if (payload.source?.source_type === "pdf") {
    const pageNumber = Number(payload.source.page_index || 0) + 1;
    const pageCount = Number(payload.source.page_count || 1);
    showNotice(`PDF page ${pageNumber} of ${pageCount} analysed`, notes + " Select another page above and analyse it without uploading the PDF again.");
  }
  if (payload.preview_data_url) drawDetections(payload.preview_data_url, detections, payload.image);
}

function clearDimensionTextReview() {
  const panel = $("#dimensionTextReview");
  panel.classList.add("hidden");
  panel.open = false;
  $("#dimensionTextItems").replaceChildren();
  updateDatasetCaptureButtons();
}

function renderDimensionTextReview(regions) {
  const panel = $("#dimensionTextReview");
  const container = $("#dimensionTextItems");
  container.replaceChildren();
  if (!regions.length) {
    panel.classList.remove("hidden");
    panel.open = true;
    const empty = document.createElement("div");
    empty.className = "dimension-text-empty";
    empty.innerHTML = "<strong>No reviewable dimension-text crops were returned.</strong><p>Check the dimension-value boxes in Candidate regions above. If a value is missing, lower the detector threshold under Advanced image options and analyse again.</p>";
    container.append(empty);
    return;
  }
  panel.classList.remove("hidden");
  panel.open = true;
  regions.forEach((region, index) => {
    const row = document.createElement("article");
    row.className = "dimension-text-item";
    row.dataset.detectionId = region.id;

    if (region.crop_data_url) {
      const crop = document.createElement("img");
      crop.className = "dimension-text-crop";
      crop.src = region.crop_data_url;
      crop.alt = "Original-resolution crop for dimension candidate " + (index + 1);
      row.append(crop);
    } else {
      const placeholder = document.createElement("div");
      placeholder.className = "dimension-text-crop-placeholder";
      placeholder.textContent = "Crop unavailable for this candidate";
      row.append(placeholder);
    }

    const fields = document.createElement("div");
    fields.className = "dimension-text-fields";
    const meta = document.createElement("span");
    meta.className = "dimension-text-meta";
    meta.textContent = "Candidate " + (index + 1) + " · " +
      Math.round(region.confidence * 100) + "% detector score · " + region.id;

    const textLabel = document.createElement("label");
    textLabel.textContent = "Transcribe exactly as written";
    const textInput = document.createElement("input");
    textInput.className = "dimension-text-value";
    textInput.type = "text";
    textInput.autocomplete = "off";
    textInput.spellcheck = false;
    textInput.placeholder = "Enter the visible text";
    textLabel.append(textInput);

    const interpretButton = document.createElement("button");
    interpretButton.type = "button";
    interpretButton.className = "toolbar-button interpret-dimension-button";
    interpretButton.textContent = "Interpret dimension";
    interpretButton.disabled = true;
    const interpretation = document.createElement("output");
    interpretation.className = "dimension-interpretation";
    interpretation.setAttribute("aria-live", "polite");
    textInput.addEventListener("input", () => {
      // Invalidate any in-flight interpretation for the previous text. A slow
      // response must never attach an old value to the user's edited text.
      const requestId = Number(row.dataset.interpretationRequestId) || 0;
      row.dataset.interpretationRequestId = String(requestId + 1);
      delete row.dataset.dimensionInterpretationPending;
      interpretButton.textContent = "Interpret dimension";
      interpretButton.disabled = !textInput.value.trim();
      interpretation.textContent = "";
      delete row.dataset.parsedValueMm;
      delete row.dataset.dimensionType;
      delete row.dataset.dimensionUnitAssumed;
      verifiedInput.checked = false;
      refreshWallDimensionOptions();
      updateDatasetCaptureButtons();
      updateUseScaleButton();
      renderGeometryControls();
    });
    interpretButton.addEventListener("click", () => interpretDimensionForRow(textInput, interpretation, interpretButton));

    const styleLabel = document.createElement("label");
    styleLabel.textContent = "Writing style";
    const styleSelect = document.createElement("select");
    styleSelect.className = "dimension-text-style";
    [
      ["unknown", "Not classified"],
      ["printed", "Printed"],
      ["handwritten", "Handwritten"],
      ["unclear", "Unclear / mixed"]
    ].forEach(([value, label]) => {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = label;
      styleSelect.append(option);
    });
    styleLabel.append(styleSelect);
    styleSelect.addEventListener("change", updateDatasetCaptureButtons);

    const verifiedLabel = document.createElement("label");
    verifiedLabel.className = "dimension-text-verified";
    const verifiedInput = document.createElement("input");
    verifiedInput.className = "dimension-text-verified-input";
    verifiedInput.type = "checkbox";
    verifiedLabel.append(verifiedInput, document.createTextNode(" I checked this transcription"));

    const useScaleButton = document.createElement("button");
    useScaleButton.type = "button";
    useScaleButton.className = "toolbar-button use-dimension-scale";
    useScaleButton.textContent = "Use confirmed match for scale";
    useScaleButton.disabled = true;

    const association = region.association || { status: "unmatched", candidate_lines: [] };
    const associationDetails = document.createElement("details");
    associationDetails.className = "dimension-association-details";
    const associationSummary = document.createElement("summary");
    associationSummary.textContent = association.candidate_lines?.length
      ? "Review suggested line and wall match"
      : "Line and wall match unavailable";
    associationDetails.append(associationSummary);
    const associationPanel = document.createElement("section");
    associationPanel.className = "dimension-association";
    const associationHeading = document.createElement("strong");
    associationHeading.textContent = "Geometric association · review required";
    const associationHelp = document.createElement("p");
    associationHelp.className = "association-help";
    associationHelp.textContent = association.status === "unmatched"
      ? "No compatible dimension-line candidate was found. Do not guess a connection."
      : "Choose the dimension line and the two bounding walls that this value describes. Scores rank box geometry; they are not probabilities.";
    const lineLabel = document.createElement("label");
    lineLabel.textContent = "Dimension line candidate";
    const lineSelect = document.createElement("select");
    lineSelect.className = "dimension-line-select";
    const linePlaceholder = document.createElement("option");
    linePlaceholder.value = "";
    linePlaceholder.textContent = "Choose a dimension line…";
    lineSelect.append(linePlaceholder);
    (association.candidate_lines || []).forEach((candidate) => {
      const option = document.createElement("option");
      option.value = candidate.dimension_line_id;
      option.textContent = (candidate.orientation === "horizontal" ? "Horizontal" : "Vertical") +
        (candidate === association.candidate_lines[0] ? " · best match" : " · alternative");
      lineSelect.append(option);
    });
    lineLabel.append(lineSelect);

    const spanLabel = document.createElement("label");
    spanLabel.textContent = "Measured wall span candidate";
    const spanSelect = document.createElement("select");
    spanSelect.className = "dimension-wall-span-select";
    spanSelect.disabled = true;
    const spanPlaceholder = document.createElement("option");
    spanPlaceholder.value = "";
    spanPlaceholder.textContent = "Choose a wall pair…";
    spanSelect.append(spanPlaceholder);
    spanLabel.append(spanSelect);

    const associationVerifiedLabel = document.createElement("label");
    associationVerifiedLabel.className = "dimension-association-verified";
    const associationVerified = document.createElement("input");
    associationVerified.className = "dimension-association-verified-input";
    associationVerified.type = "checkbox";
    associationVerified.disabled = true;
    associationVerifiedLabel.append(
      associationVerified,
      document.createTextNode(" I checked this line and wall pair against the drawing")
    );

    function updateWallSpanOptions() {
      spanSelect.replaceChildren();
      const placeholder = document.createElement("option");
      placeholder.value = "";
      placeholder.textContent = "Choose a wall pair…";
      spanSelect.append(placeholder);
      const selectedLine = (association.candidate_lines || []).find(
        (candidate) => candidate.dimension_line_id === lineSelect.value
      );
      (selectedLine?.wall_spans || []).forEach((span, spanIndex) => {
        const option = document.createElement("option");
        option.value = String(spanIndex);
        const globalHint = span.globally_assigned
          ? " · global gap suggestion"
          : span.globally_assigned_to
            ? " · gap suggested for " + span.globally_assigned_to
            : "";
        option.textContent = "Wall pair " + (spanIndex + 1) +
          (span.globally_assigned ? " · suggested" : globalHint ? " · alternate" : "");
        spanSelect.append(option);
      });
      spanSelect.disabled = !selectedLine || !(selectedLine.wall_spans || []).length;
      associationVerified.checked = false;
      associationVerified.disabled = true;
      associationHelp.textContent = !selectedLine
        ? "Choose a dimension-line candidate. One detected line may serve multiple labels in a chained dimension."
        : !(selectedLine.wall_spans || []).length
          ? "This line has no viable wall-gap candidate. Leave the association unresolved."
          : "Choose the wall gap that this dimension measures. The best global suggestion is preselected when available; check it against the drawing.";
    }
    lineSelect.addEventListener("change", () => {
      updateWallSpanOptions();
      updateUseScaleButton();
      renderGeometryControls();
    });
    spanSelect.addEventListener("change", () => {
      associationVerified.checked = false;
      associationVerified.disabled = !lineSelect.value || !spanSelect.value;
      updateUseScaleButton();
      const selectedLine = (association.candidate_lines || []).find(
        (candidate) => candidate.dimension_line_id === lineSelect.value
      );
      const selectedSpan = selectedLine?.wall_spans?.[Number(spanSelect.value)];
      renderGeometryControls();
      associationHelp.textContent = !selectedSpan
        ? "Choose a wall gap. A dimension-line detection may be shared by several labels in a chain."
        : selectedSpan.globally_assigned
          ? "This is the strongest geometric suggestion. Check the drawing, then confirm it."
          : selectedSpan.globally_assigned_to
            ? "This wall gap is suggested for another dimension label. Check carefully before overriding."
            : "Check that this wall pair describes the written dimension, then confirm.";
    });

    const recommendedMatch = (association.candidate_lines || [])
      .flatMap((candidate) => (candidate.wall_spans || []).map((span, spanIndex) => ({
        candidate, span, spanIndex
      })))
      .filter(({ span }) => span.globally_assigned && span.globally_assigned_to === region.id)
      .sort((a, b) => (b.span.assignment_score || 0) - (a.span.assignment_score || 0))[0];
    const defaultCandidate = recommendedMatch?.candidate || association.candidate_lines?.[0];
    if (defaultCandidate) {
      lineSelect.value = defaultCandidate.dimension_line_id;
      updateWallSpanOptions();
      if (recommendedMatch) {
        spanSelect.value = String(recommendedMatch.spanIndex);
        associationVerified.disabled = false;
        associationHelp.textContent = "Best global match preselected. Check the drawing, then confirm if correct.";
        associationSummary.textContent = "Suggested match preselected · review before confirming";
      }
    }
    function updateUseScaleButton() {
      const selectedLine = (association.candidate_lines || []).find(
        (candidate) => candidate.dimension_line_id === lineSelect.value
      );
      const selectedSpan = spanSelect.value !== ""
        ? selectedLine?.wall_spans?.[Number(spanSelect.value)]
        : null;
      useScaleButton.disabled = !verifiedInput.checked ||
        !associationVerified.checked ||
        row.dataset.dimensionType !== "linear" ||
        !(Number(row.dataset.parsedValueMm) > 0) ||
        !(Number(selectedSpan?.span_px) > 0);
    }
    useScaleButton.addEventListener("click", () => {
      if (useScaleButton.disabled) return;
      const selectedLine = (association.candidate_lines || []).find(
        (candidate) => candidate.dimension_line_id === lineSelect.value
      );
      const selectedSpan = selectedLine?.wall_spans?.[Number(spanSelect.value)];
      applyAssociatedDimensionScale({
        valueMm: row.dataset.parsedValueMm,
        text: textInput.value.trim(),
        id: region.id,
        lineId: selectedLine?.dimension_line_id,
        wallIds: selectedSpan?.wall_ids,
        spanPx: selectedSpan?.span_px
      });
    });
    associationVerified.addEventListener("change", () => {
      updateUseScaleButton();
      renderGeometryControls();
    });
    updateUseScaleButton();
    associationPanel.append(associationHeading, associationHelp, lineLabel, spanLabel, associationVerifiedLabel);
    associationDetails.append(associationPanel);

    const saveCropButton = document.createElement("button");
    saveCropButton.type = "button";
    saveCropButton.className = "toolbar-button save-dimension-crop";
    saveCropButton.textContent = "Save verified crop to dataset";
    saveCropButton.disabled = !region.crop_data_url;
    saveCropButton.addEventListener("click", () => saveDimensionCropToDataset(region, row, saveCropButton));
    textInput.addEventListener("input", updateDatasetCaptureButtons);
    verifiedInput.addEventListener("change", () => {
      refreshWallDimensionOptions();
      updateDatasetCaptureButtons();
      updateUseScaleButton();
      renderGeometryControls();
    });

    fields.append(meta, textLabel, interpretButton, interpretation, styleLabel, verifiedLabel, useScaleButton, associationDetails, saveCropButton);
    row.append(fields);
    container.append(row);
  });
  refreshWallDimensionOptions();
  updateOcrControls();
}

function showOcrSuggestion(row, prediction) {
  const fields = row.querySelector(".dimension-text-fields");
  if (!fields) return;
  fields.querySelector(".ocr-suggestion")?.remove();
  const input = row.querySelector(".dimension-text-value");
  const output = row.querySelector(".dimension-interpretation");
  const interpretButton = row.querySelector(".interpret-dimension-button");
  const verifiedInput = row.querySelector(".dimension-text-verified-input");
  const wrapper = document.createElement("div");
  wrapper.className = "ocr-suggestion";
  const text = document.createElement("span");
  const confidence = Number.isFinite(prediction.confidence)
    ? " · " + Math.round(prediction.confidence * 100) + "% recogniser score"
    : " · confidence unavailable";
  text.textContent = "OCR draft: " + (prediction.text || "(no text recognised)") + confidence + " · check against drawing";
  if (prediction.text && input && !input.value.trim()) {
    input.value = prediction.text;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    if (verifiedInput) verifiedInput.checked = false;
    if (interpretButton && output) void interpretDimensionForRow(input, output, interpretButton);
  }
  const useButton = document.createElement("button");
  useButton.type = "button";
  useButton.className = "toolbar-button";
  useButton.textContent = "Replace with OCR reading";
  useButton.hidden = !prediction.text || input?.value.trim() === prediction.text;
  useButton.addEventListener("click", () => {
    if (!input) return;
    input.value = prediction.text;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    if (verifiedInput) verifiedInput.checked = false;
    if (interpretButton && output) void interpretDimensionForRow(input, output, interpretButton);
    showNotice("OCR draft inserted", "The reading has been interpreted but remains unverified. Check it against the original drawing.");
  });
  wrapper.append(text, useButton);
  const association = fields.querySelector(".dimension-association-details");
  fields.insertBefore(wrapper, association || null);
}

async function interpretDimensionForRow(input, output, button, defaultUnitOverride = undefined) {
  const text = input.value.trim();
  const defaultUnit = defaultUnitOverride === undefined
    ? ($("#drawingDimensionUnit")?.value || null)
    : defaultUnitOverride;
  if (!text) return;
  const row = input.closest(".dimension-text-item");
  const requestId = (Number(row?.dataset.interpretationRequestId) || 0) + 1;
  if (row) {
    row.dataset.interpretationRequestId = String(requestId);
    row.dataset.dimensionInterpretationPending = "true";
  }
  const isCurrentRequest = () => Boolean(
    row?.isConnected &&
    row.dataset.interpretationRequestId === String(requestId) &&
    input.value.trim() === text
  );
  const originalText = button.textContent;
  button.disabled = true;
  button.textContent = "Interpreting…";
  output.textContent = "Checking explicit dimension syntax…";
  try {
    const response = await fetch("/api/interpret-dimension", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, default_unit: defaultUnit })
    });
    const result = await response.json().catch(() => ({}));
    if (!isCurrentRequest()) return;
    if (!response.ok) throw new Error(result.detail || "Dimension interpretation failed.");
    if (result.status === "parsed" && result.dimension_type === "linear") {
      row.dataset.parsedValueMm = result.value_mm;
      row.dataset.dimensionType = result.dimension_type;
      if (result.unit_assumed === true) row.dataset.dimensionUnitAssumed = "true";
      else delete row.dataset.dimensionUnitAssumed;
    } else {
      delete row.dataset.parsedValueMm;
      delete row.dataset.dimensionType;
      delete row.dataset.dimensionUnitAssumed;
    }
    refreshWallDimensionOptions();
    if (result.status === "parsed") {
      output.textContent = result.unit_assumed
        ? "Interpretation: " + result.value_mm + " mm (unit assumed from drawing setting: " +
          result.unit + "). Confirm the drawing's declared units; this reading is not verified."
        : "Interpretation: " + result.value_mm + " mm (" + result.dimension_type +
          ", written unit " + result.unit + "). Check this against the original drawing; it is not verified.";
    } else if (result.status === "unit_missing") {
      output.textContent = "Number detected: " + (result.value || text) +
        ". No unit is written, so Planline has not converted it to millimetres.";
    } else if (result.status === "ambiguous") {
      output.textContent = "Ambiguous number format. Planline will not guess whether the separator is decimal or thousands.";
    } else {
      output.textContent = "No supported dimension format recognised. " + (result.reason || "Review the text manually.");
    }
    output.dataset.status = result.status;
  } catch (error) {
    if (!isCurrentRequest()) return;
    output.textContent = "Could not interpret dimension: " + (error.message || "Local API unavailable.");
    output.dataset.status = "error";
  } finally {
    // An older request must not re-enable or relabel a newer request's button.
    if (isCurrentRequest()) {
      delete row.dataset.dimensionInterpretationPending;
      button.textContent = originalText;
      button.disabled = !input.value.trim();
      renderGeometryControls();
    }
  }
}

async function applyDrawingUnitContext() {
  const requestId = ++state.unitContextRequestId;
  const selectedUnit = $("#drawingDimensionUnit").value || null;
  const affectedRows = [...document.querySelectorAll(".dimension-text-item")].filter((row) => {
    const output = row.querySelector(".dimension-interpretation");
    return output?.dataset.status === "unit_missing" ||
      row.dataset.dimensionUnitAssumed === "true" ||
      row.dataset.dimensionInterpretationPending === "true";
  });
  if (!affectedRows.length) {
    showNotice(
      "Drawing unit setting saved",
      selectedUnit
        ? "Unitless values entered later will use " + selectedUnit + ". Values with written units are unchanged."
        : "Unitless values will remain unconverted until a unit is explicitly selected."
    );
    return;
  }

  const button = $("#reconstructWalls");
  button.disabled = true;
  const previousText = button.textContent;
  button.textContent = "Updating dimension units…";
  try {
    await Promise.all(affectedRows.map((row) => {
      const input = row.querySelector(".dimension-text-value");
      const output = row.querySelector(".dimension-interpretation");
      const interpretButton = row.querySelector(".interpret-dimension-button");
      const verified = row.querySelector(".dimension-text-verified-input");
      if (verified) verified.checked = false;
      return input && output && interpretButton
        ? interpretDimensionForRow(input, output, interpretButton, selectedUnit)
        : Promise.resolve();
    }));
    if (requestId !== state.unitContextRequestId) return;
    renderGeometryControls();
    showNotice(
      "Drawing unit applied",
      affectedRows.length + " unitless dimension reading(s) were re-interpreted. Check each reading against the source and verify it again before reconstruction."
    );
  } finally {
    if (requestId === state.unitContextRequestId) {
      button.textContent = previousText;
      button.disabled = !state.result || PREVIEW_MODE;
      renderGeometryControls();
    }
  }
}

$("#drawingDimensionUnit").addEventListener("change", applyDrawingUnitContext);

function renderDrawingDatasetOptions() {
  const select = $("#drawingDatasetSelect");
  if (!select) return;
  const previous = select.value;
  select.replaceChildren();
  const placeholder = document.createElement("option");
  placeholder.value = "";
  placeholder.textContent = state.ocrDatasets.length ? "Choose a local dataset…" : "No datasets yet — create one in OCR Studio";
  select.append(placeholder);
  state.ocrDatasets.forEach((dataset) => {
    const option = document.createElement("option");
    option.value = dataset.dataset_id;
    option.textContent = dataset.dataset_id + " · " + (dataset.summary?.samples || 0) + " crops";
    select.append(option);
  });
  if (state.ocrDatasets.some((dataset) => dataset.dataset_id === previous)) select.value = previous;
  select.disabled = state.ocrDatasets.length === 0;
  if (!state.ocrDatasets.length) {
    $("#datasetCaptureStatus").textContent = "Create an OCR dataset in OCR Studio before saving crops. Only verified crops are copied; the full drawing is not uploaded.";
  } else {
    $("#datasetCaptureStatus").textContent = "Choose a dataset, keep the source ID consistent across pages from the same drawing, and save only transcriptions you have checked.";
  }
  updateDatasetCaptureButtons();
}

function updateDatasetCaptureButtons() {
  const selectedDataset = $("#drawingDatasetSelect")?.value || "";
  const sourceId = $("#drawingSourceId")?.value.trim() || "";
  const writerId = $("#drawingWriterId")?.value.trim() || "";
  const ready = Boolean(selectedDataset && sourceId);
  document.querySelectorAll(".dimension-text-item").forEach((row) => {
    const button = row.querySelector(".save-dimension-crop");
    if (!button) return;
    const text = row.querySelector(".dimension-text-value")?.value.trim() || "";
    const style = row.querySelector(".dimension-text-style")?.value || "unknown";
    const verified = Boolean(row.querySelector(".dimension-text-verified-input")?.checked);
    const hasCrop = Boolean(row.querySelector(".dimension-text-crop"));
    const savedCropId = row.dataset.savedCropId || "";
    const savedDatasetId = row.dataset.savedCropDataset || "";

    if (savedCropId && selectedDataset !== savedDatasetId) {
      button.textContent = "Saved in " + savedDatasetId;
      button.disabled = true;
      button.title = "Select " + savedDatasetId + " to update this saved crop.";
      return;
    }

    const unchanged = savedCropId &&
      row.dataset.savedCropText === text &&
      row.dataset.savedCropSourceId === sourceId &&
      row.dataset.savedCropWriterId === writerId &&
      row.dataset.savedCropStyle === style;
    if (unchanged) {
      button.textContent = "Saved to " + savedDatasetId;
      button.disabled = true;
      button.title = "This verified crop already matches the saved dataset sample.";
      return;
    }

    button.textContent = savedCropId ? "Update saved dataset crop" : "Save verified crop to dataset";
    button.disabled = !ready || !text || !verified || !hasCrop;
    button.title = !selectedDataset
      ? "Choose or create an OCR dataset first."
      : savedCropId && selectedDataset !== savedDatasetId
        ? "Select the dataset where this crop was originally saved."
        : !sourceId
          ? "Enter a source drawing ID so related crops stay grouped."
          : !verified
            ? "Verify the transcription against the source drawing first."
            : "";
  });
}

async function saveDimensionCropToDataset(region, row, button) {
  const datasetId = $("#drawingDatasetSelect").value;
  const text = row.querySelector(".dimension-text-value").value.trim();
  const verified = row.querySelector(".dimension-text-verified-input").checked;
  const sourceId = $("#drawingSourceId").value.trim();
  const writerId = $("#drawingWriterId").value.trim();
  const textStyle = row.querySelector(".dimension-text-style").value;
  const savedCropId = row.dataset.savedCropId || "";
  const savedDatasetId = row.dataset.savedCropDataset || "";
  const updating = Boolean(savedCropId);
  if (!region.crop_data_url || !datasetId || !text || !verified || !sourceId ||
      (updating && savedDatasetId !== datasetId)) {
    updateDatasetCaptureButtons();
    return;
  }

  const controls = [
    row.querySelector(".dimension-text-value"),
    row.querySelector(".dimension-text-style"),
    row.querySelector(".dimension-text-verified-input"),
    $("#drawingDatasetSelect"),
    $("#drawingSourceId"),
    $("#drawingWriterId"),
  ].filter(Boolean);
  const previousDisabled = controls.map((control) => control.disabled);
  controls.forEach((control) => { control.disabled = true; });
  const originalText = button.textContent;
  button.disabled = true;
  button.textContent = updating ? "Updating saved crop…" : "Saving crop…";
  $("#datasetCaptureStatus").textContent = updating
    ? "Updating the verified label in the existing OCR sample…"
    : "Saving only this verified crop to the selected local dataset…";
  try {
    let response;
    if (updating) {
      response = await fetch(
        "/api/ocr/datasets/" + encodeURIComponent(datasetId) +
        "/samples/" + encodeURIComponent(savedCropId),
        {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            text,
            source_id: sourceId,
            writer_id: writerId,
            text_style: textStyle,
            verified: true,
          }),
        }
      );
    } else {
      const cropResponse = await fetch(region.crop_data_url);
      if (!cropResponse.ok) throw new Error("The dimension crop could not be read.");
      const cropBlob = await cropResponse.blob();
      const form = new FormData();
      form.append("file", cropBlob, "dimension-crop.png");
      form.append("text", text);
      form.append("source_id", sourceId);
      form.append("writer_id", writerId);
      form.append("text_style", textStyle);
      form.append("verified", "true");
      response = await fetch(
        "/api/ocr/datasets/" + encodeURIComponent(datasetId) + "/samples",
        { method: "POST", body: form }
      );
    }
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || (updating
      ? "The saved crop could not be updated."
      : "The crop could not be saved."));

    row.dataset.savedCropId = payload.crop_id || savedCropId;
    row.dataset.savedCropDataset = datasetId;
    row.dataset.savedCropText = text;
    row.dataset.savedCropSourceId = sourceId;
    row.dataset.savedCropWriterId = writerId;
    row.dataset.savedCropStyle = textStyle;
    const splitsPresent = payload.dataset?.summary?.splits_present === true;
    const captureStatusMessage = (updating
      ? "Updated the existing verified OCR sample."
      : "Saved one verified OCR crop.") +
      " The full drawing was not uploaded. " +
      (splitsPresent
        ? "The dataset split plan is still present."
        : "The dataset's previous train/validation/test split plan was invalidated. Rebuild splits in OCR Studio before training or benchmarking.");

    if (payload.dataset?.summary) {
      state.ocrDatasets = state.ocrDatasets.map((dataset) =>
        dataset.dataset_id === datasetId
          ? { ...dataset, summary: payload.dataset.summary }
          : dataset
      );
    } else if (!updating) {
      state.ocrDatasets = state.ocrDatasets.map((dataset) => dataset.dataset_id === datasetId
        ? { ...dataset, summary: { ...dataset.summary, samples: (dataset.summary?.samples || 0) + 1, splits_present: false } }
        : dataset);
    }
    renderDrawingDatasetOptions();
    $("#drawingDatasetSelect").value = datasetId;
    $("#datasetCaptureStatus").textContent = captureStatusMessage;
  } catch (error) {
    button.textContent = originalText;
    $("#datasetCaptureStatus").textContent = "Could not " +
      (updating ? "update the saved crop: " : "save crop: ") +
      (error.message || "Local OCR dataset unavailable.");
  } finally {
    controls.forEach((control, index) => { control.disabled = previousDisabled[index]; });
    updateDatasetCaptureButtons();
  }
}

function updateOcrControls() {
  if (!$("#runOcrButton")) return;
  const hasCandidates = Boolean(state.result?.dimension_regions?.length);
  $("#runOcrButton").disabled = !state.ocrReady || !hasCandidates || state.ocrRunning || !$("#ocrModelSelect").value;
  if (!state.ocrReady) {
    $("#ocrAssistStatus").textContent = PREVIEW_MODE
      ? "Manual transcription only."
      : "Optional PaddleOCR runtime not detected. Manual transcription and dataset tools remain available.";
  } else if (state.ocrRunning) {
    $("#ocrAssistStatus").textContent = "Recognising dimension crops…";
  } else if (!hasCandidates) {
    $("#ocrAssistStatus").textContent = "Analyse a drawing with dimension candidates to run OCR.";
  } else {
    $("#ocrAssistStatus").textContent = "OCR runs automatically after analysis. Check each reading before verifying it.";
  }
}

async function loadOcrCapabilities() {
  if (PREVIEW_MODE) {
    state.ocrReady = false;
    state.ocrModels = [];
    state.ocrDatasets = [];
    state.ocrCapabilitiesLoaded = true;
    updateOcrControls();
    return;
  }
  try {
    const [statusResponse, modelsResponse, datasetsResponse] = await Promise.all([
      fetch("/api/ocr/status"),
      fetch("/api/ocr/models"),
      fetch("/api/ocr/datasets")
    ]);
    if (!statusResponse.ok || !modelsResponse.ok || !datasetsResponse.ok) throw new Error("OCR status endpoint unavailable.");
    const status = await statusResponse.json();
    const ocrDeviceSelect = $("#ocrDeviceSelect");
    const gpuOption = ocrDeviceSelect?.querySelector('option[value="gpu:0"]');
    if (gpuOption) gpuOption.disabled = !Boolean(status.paddle_cuda_available);
    if (ocrDeviceSelect && !status.paddle_cuda_available && ocrDeviceSelect.value === "gpu:0") {
      ocrDeviceSelect.value = "cpu";
    }
    const modelPayload = await modelsResponse.json();
    const datasetPayload = await datasetsResponse.json();
    state.ocrDatasets = Array.isArray(datasetPayload.datasets) ? datasetPayload.datasets : [];
    renderDrawingDatasetOptions();
    state.ocrReady = Boolean(status.inference_runtime_ready ?? (status.paddle_installed && status.paddleocr_installed));
    state.ocrModels = Array.isArray(modelPayload.models) ? modelPayload.models : [];
    const select = $("#ocrModelSelect");
    select.replaceChildren();
    state.ocrModels.forEach((model) => {
      const option = document.createElement("option");
      option.value = model.model_id;
      option.textContent = model.label + (model.kind === "trained" ? " · fine-tuned" : " · base");
      select.append(option);
    });
    if (state.ocrModelId && state.ocrModels.some((model) => model.model_id === state.ocrModelId)) {
      select.value = state.ocrModelId;
    }
    if (!state.ocrModels.length) {
      const option = document.createElement("option");
      option.value = "";
      option.textContent = "No recognisers available";
      select.append(option);
    }
  } catch (error) {
    state.ocrReady = false;
    $("#ocrAssistStatus").textContent = error.message || "OCR status unavailable.";
  }
  state.ocrCapabilitiesLoaded = true;
  updateOcrControls();
}

async function runOcrOnCandidates() {
  if (!state.file || !state.result || !state.ocrReady || state.ocrRunning || !$("#ocrModelSelect").value) return;
  const requestId = ++state.ocrRequestId;
  const requestFile = state.file;
  const requestResult = state.result;
  const isCurrentRequest = () =>
    requestId === state.ocrRequestId &&
    state.file === requestFile &&
    state.result === requestResult;
  state.ocrRunning = true;
  document.querySelectorAll(".ocr-suggestion").forEach((node) => node.remove());
  updateOcrControls();
  state.ocrModelId = $("#ocrModelSelect").value;
  state.ocrDevice = $("#ocrDeviceSelect").value;
  const form = new FormData();
  form.append("file", requestFile);
  form.append("review_json", JSON.stringify(buildReviewObject()));
  form.append("model_id", state.ocrModelId);
  form.append("device", state.ocrDevice);
  try {
    const response = await fetch("/api/ocr/recognize-review", { method: "POST", body: form });
    const payload = await response.json().catch(() => ({}));
    // Detection IDs can repeat between drawings; the exact file and analysis
    // that launched this request must still be active before applying results.
    if (!isCurrentRequest()) return;
    if (!response.ok) throw new Error(payload.detail || "OCR failed (HTTP " + response.status + ").");
    state.ocrPredictions = {};
    (payload.predictions || []).forEach((prediction) => {
      state.ocrPredictions[prediction.detection_id] = prediction;
      const row = [...document.querySelectorAll(".dimension-text-item")]
        .find((item) => item.dataset.detectionId === prediction.detection_id);
      if (row) showOcrSuggestion(row, prediction);
    });
    const recognised = Object.values(state.ocrPredictions).filter((item) => item.text).length;
    $("#ocrAssistStatus").textContent = recognised + " text suggestions returned. None are verified automatically.";
    showNotice("OCR suggestions ready", recognised + " candidates returned text. Check the original crops before accepting or verifying them.");
  } catch (error) {
    if (!isCurrentRequest()) return;
    showNotice("OCR could not complete", error.message || "Check the optional PaddleOCR runtime.");
    $("#ocrAssistStatus").textContent = error.message || "OCR failed.";
  } finally {
    if (isCurrentRequest()) {
      state.ocrRunning = false;
      updateOcrControls();
    }
  }
}

$("#runOcrButton").addEventListener("click", runOcrOnCandidates);

function renderDetectionRows(detections) {
  const container = $("#detectionList");
  const rows = [...container.querySelectorAll(".detection-row")];
  const byId = new Map((detections || []).map((item) => [item.id, item]));
  const query = state.searchQuery.trim().toLowerCase();
  rows.forEach((row) => {
    const item = byId.get(row.dataset.detectionId);
    const matchesClass = state.activeFilter === "all" || row.dataset.className === state.activeFilter;
    const searchable = [row.dataset.detectionId, row.dataset.className].join(" ").toLowerCase();
    const matchesQuery = !query || searchable.includes(query);
    row.classList.toggle("hidden", !(matchesClass && matchesQuery));
    const selected = row.dataset.detectionId === state.selectedId;
    row.classList.toggle("selected", selected);
    row.setAttribute("aria-pressed", selected ? "true" : "false");
    if (item) row.dataset.confidence = String(item.confidence || 0);
  });
  const sorted = [...rows].sort((a, b) => {
    if (state.sortMode === "confidence") return Number(b.dataset.confidence) - Number(a.dataset.confidence);
    if (state.sortMode === "size") {
      const aa = byId.get(a.dataset.detectionId)?.bbox || {};
      const bb = byId.get(b.dataset.detectionId)?.bbox || {};
      return (Number(bb.width) * Number(bb.height)) - (Number(aa.width) * Number(aa.height));
    }
    return (detections || []).findIndex((item) => item.id === a.dataset.detectionId) -
      (detections || []).findIndex((item) => item.id === b.dataset.detectionId);
  });
  sorted.forEach((row) => container.append(row));
  const visible = rows.filter((row) => !row.classList.contains("hidden")).length;
  if (state.result) $("#detectionCount").textContent = visible + " of " + rows.length + " regions shown";
  const selected = byId.get(state.selectedId);
  const inspector = $("#selectedDetection");
  if (selected) {
    $("#selectedDetectionName").textContent = selected.class_name.replaceAll("_", " ") + " · " + selected.id;
    $("#selectedDetectionScore").textContent = Math.round(selected.confidence * 100) + "%";
    $("#selectedDetectionPosition").textContent = Math.round(selected.bbox.x1) + ", " + Math.round(selected.bbox.y1) + " px";
    $("#selectedDetectionSize").textContent = Math.round(selected.bbox.width) + " × " + Math.round(selected.bbox.height) + " px";
    const display = state.detectionOverrides[selected.id] || {};
    $("#selectedBoxVisible").checked = display.visible !== false;
    const boxScale = Math.max(0.5, Math.min(2, Number(display.boxScale) || 1));
    $("#selectedBoxScale").value = String(boxScale);
    $("#selectedBoxScaleValue").textContent = boxScale.toFixed(1) + "×";
    const lineScale = Math.max(0.5, Math.min(3, Number(display.lineScale) || 1));
    $("#selectedBoxWeight").value = String(lineScale);
    $("#selectedBoxWeightValue").textContent = Number(lineScale.toFixed(2)) + "×";
    inspector.classList.remove("hidden");
  } else {
    inspector.classList.add("hidden");
  }
  $("#noDetectionMatches").classList.toggle("hidden", visible !== 0 || rows.length === 0);
}

function updateSelectedDetectionDisplay(patch) {
  if (!state.selectedId) return;
  const current = state.detectionOverrides[state.selectedId] || {};
  state.detectionOverrides[state.selectedId] = { ...current, ...patch };
  renderDetectionRows(state.detections || []);
  if (state.result && state.previewUrl) drawDetections(state.previewUrl, state.detections, state.result.image);
}

$("#selectedBoxVisible").addEventListener("change", (event) => {
  updateSelectedDetectionDisplay({ visible: event.target.checked });
});
$("#selectedBoxScale").addEventListener("input", (event) => {
  const boxScale = Number(event.target.value);
  $("#selectedBoxScaleValue").textContent = boxScale.toFixed(1) + "×";
  updateSelectedDetectionDisplay({ boxScale });
});
$("#selectedBoxWeight").addEventListener("input", (event) => {
  const lineScale = Number(event.target.value);
  $("#selectedBoxWeightValue").textContent = Number(lineScale.toFixed(2)) + "×";
  updateSelectedDetectionDisplay({ lineScale });
});

$("#classFilter").addEventListener("change", (event) => {
  state.activeFilter = event.target.value;
  renderDetectionRows(state.detections || []);
  if (state.result) drawDetections(state.previewUrl, state.detections, state.result.image);
});
$("#detectionSearch").addEventListener("input", (event) => {
  state.searchQuery = event.target.value;
  renderDetectionRows(state.detections || []);
});
$("#detectionSort").addEventListener("change", (event) => {
  state.sortMode = event.target.value;
  renderDetectionRows(state.detections || []);
});
function setZoom(value) {
  state.zoom = Math.max(0.5, Math.min(3, value));
  applyImageScale();
  if (state.result && state.previewUrl) {
    drawDetections(state.previewUrl, state.detections, state.result.image);
  }
}
$("#zoomIn").addEventListener("click", () => setZoom(state.zoom + 0.25));
$("#zoomOut").addEventListener("click", () => setZoom(state.zoom - 0.25));
$("#fitView").addEventListener("click", () => setZoom(1));

$("#overlayToggle").addEventListener("click", () => {
  state.overlayVisible = !state.overlayVisible;
  $("#overlayToggle").textContent = state.overlayVisible ? "Hide boxes" : "Show boxes";
  $("#overlay").classList.toggle("hidden", !state.overlayVisible);
});

async function analyse() {
  if (!state.file) return;
  invalidateOcrRequest();
  const file = state.file;
  const isPdf = /\.pdf$/i.test(file.name);
  const pageNumber = Number($("#pdfPageNumber").value);
  if (isPdf && (!Number.isInteger(pageNumber) || pageNumber < 1)) {
    showNotice("Choose a valid PDF page", "Enter a whole page number starting at 1.");
    $("#pdfPageNumber").focus();
    return;
  }
  const knownPageCount = Number($("#pdfPageNumber").max || 0);
  if (isPdf && knownPageCount && pageNumber > knownPageCount) {
    showNotice("Page is outside this PDF", `This PDF has ${knownPageCount} pages. Choose a page from 1 to ${knownPageCount}.`);
    $("#pdfPageNumber").focus();
    return;
  }
  const controller = new AbortController();
  updateWorkflow("analyse");
  state.controller = controller;
  const button = $("#analyzeButton");
  button.disabled = true;
  button.textContent = "Analysing…";
  // Do not leave results from an earlier run visible if this run fails.
  state.result = null; state.previewUrl = null; state.detections = []; state.selectedId = null;
  updateOcrControls();
  $("#exportReview").disabled = true;
  $("#saveProject").disabled = true;
  $("#saveProject").title = "Analyse a drawing before saving (Ctrl/Cmd+S)";
  $("#overlay").classList.add("hidden");
  $("#summary").classList.add("hidden");
  $("#detectionList").innerHTML = "";
  $("#selectedDetection").classList.add("hidden");
  $("#noDetectionMatches").classList.add("hidden");
  clearDimensionTextReview();
  state.ocrPredictions = {};
  $("#resultStatus").textContent = "ANALYSING";
  $("#detectionCount").textContent = "Analysis in progress";
  showNotice("Analysing drawing", "Candidate detections will appear here.");
  $("#loader").classList.remove("hidden");
  $("#detectStep").classList.remove("complete");
  try {
    const form = new FormData();
    form.append("file", file);
    form.append("confidence_threshold", $("#confidenceThreshold").value);
    form.append("page_index", String(isPdf ? pageNumber - 1 : 0));
    form.append("brightness", $("#brightnessControl").value);
    form.append("contrast", $("#contrastControl").value);
    const response = await fetch("/api/analyze", { method: "POST", body: form, signal: controller.signal });
    const payload = await response.json().catch(() => ({}));
    if (state.controller !== controller) return;
    if (!response.ok) throw new Error(payload.detail || "Analysis failed (HTTP " + response.status + ").");
    state.result = payload;
    $("#detectStep").classList.add("complete");
    renderResults(payload);
    updateWorkflow("review");
    if (state.ocrCapabilitiesPromise) await state.ocrCapabilitiesPromise;
    if (state.result === payload && state.ocrReady && payload.dimension_regions?.length) {
      void runOcrOnCandidates();
    }
  } catch (error) {
    if (error.name !== "AbortError" && state.controller === controller) {
      $("#detectStep").classList.remove("complete");
      showNotice("Analysis could not be completed", error.message || "Check that the local API is running.");
      $("#resultStatus").textContent = "ANALYSIS FAILED";
    }
  } finally {
    if (state.controller === controller) {
      state.controller = null;
      $("#loader").classList.add("hidden");
      button.disabled = false;
      button.innerHTML = 'Analyse again <span>→</span>';
    }
  }
}

function buildReviewObject() {
  if (!state.result) return null;
  const result = state.result;
  const review = {
    schema_version: "planline-detection-review/v1",
    generated_at: new Date().toISOString(),
    source: {
      filename: state.file?.name || null,
      page_index: result.source?.page_index ?? 0,
      image_width_px: result.image.width,
      image_height_px: result.image.height
    },
    calibration: state.calibration.applied ? { ...state.calibration.applied } : null,
    analysis: {
      model: result.analysis_mode === "manual_geometry_only" ? "none" : "yolo_floorplan.pt",
      confidence_threshold: result.analysis_mode === "manual_geometry_only"
        ? null : result.confidence_threshold ?? 0.25,
      status: state.reconstruction ? "dimension_constrained_wall_edge_draft" :
        result.analysis_mode === "manual_geometry_only" ? "manual_geometry_only" : "candidate_detection_only",
      preprocessing: result.preprocessing || { brightness: 0, contrast: 1, method: "linear_intensity_only" },
      default_dimension_unit: $("#drawingDimensionUnit").value || null,
      ocr_model_id: state.ocrModelId,
      ocr_device: state.ocrDevice,
      coordinate_system: "pixel coordinates; origin at top-left; x increases right; y increases down"
    },
    counts: {
      wall: result.counts?.wall || 0,
      dimension_line: result.counts?.dimension_line || 0,
      dimension_value: result.counts?.dimension_value || 0
    },
    detections: (result.detections || []).map((detection) => ({
      id: detection.id,
      class_name: detection.class_name,
      confidence: detection.confidence,
      bbox: detection.bbox,
      centre: detection.centre
    })),
    manual_geometry: state.geometry.segments
      .filter((segment) => segment.created_by_user === true)
      .map((segment) => ({ ...segment })),
    dimension_driven_wall_draft: state.geometry.segments
      .filter((segment) => segment.created_by_reconstruction === true)
      .map((segment) => ({ ...segment })),
    manual_rooms: state.geometry.rooms.map((room) => ({ ...room })),
    manual_openings: state.geometry.openings.map((opening) => ({ ...opening })),
    reconstruction: state.reconstruction ? { ...state.reconstruction } : null,
    manual_dimension_text_review: (result.dimension_regions || []).map((region, index) => {
      const textInputs = document.querySelectorAll(".dimension-text-value");
      const verifiedInputs = document.querySelectorAll(".dimension-text-verified-input");
      const association = region.association || { status: "unmatched", candidate_lines: [] };
      const lineSelect = document.querySelectorAll(".dimension-line-select")[index];
      const spanSelect = document.querySelectorAll(".dimension-wall-span-select")[index];
      const associationVerified = document.querySelectorAll(".dimension-association-verified-input")[index];
      const selectedLine = (association.candidate_lines || []).find(
        (candidate) => candidate.dimension_line_id === lineSelect?.value
      );
      const selectedSpan = spanSelect?.value !== ""
        ? selectedLine?.wall_spans?.[Number(spanSelect.value)]
        : null;
      return {
        detection_id: region.id,
        raw_text: textInputs[index]?.value || "",
        parsed_value_mm: textInputs[index]?.closest(".dimension-text-item")?.dataset.parsedValueMm || null,
        dimension_type: textInputs[index]?.closest(".dimension-text-item")?.dataset.dimensionType || null,
        unit_assumed: textInputs[index]?.closest(".dimension-text-item")?.dataset.dimensionUnitAssumed === "true",
        text_style: document.querySelectorAll(".dimension-text-style")[index]?.value || "unknown",
        verified: verifiedInputs[index]?.checked || false,
        detector_confidence: region.confidence,
        bbox: region.bbox,
        crop_bbox: region.crop_bbox || null,
        ocr_suggestion: state.ocrPredictions[region.id] || null,
        association: {
          status: association.status || "unmatched",
          dimension_line_id: selectedLine?.dimension_line_id || null,
          wall_ids: selectedSpan?.wall_ids || [],
          wall_span_px: selectedSpan?.span_px ?? null,
          confirmed: associationVerified?.checked || false,
          candidate_lines: (association.candidate_lines || []).map((candidate) => ({
            dimension_line_id: candidate.dimension_line_id,
            orientation: candidate.orientation,
            score: candidate.score,
            assignment_score: candidate.assignment_score,
            wall_span_status: candidate.wall_span_status,
            wall_spans: (candidate.wall_spans || []).map((span) => ({
              wall_ids: span.wall_ids,
              orientation: span.orientation,
              method: span.method,
              span_px: span.span_px,
              score: span.score,
              assignment_score: span.assignment_score,
              globally_assigned: span.globally_assigned,
              globally_assigned_to: span.globally_assigned_to,
              gap_center_px: span.gap_center_px,
              text_center_offset_px: span.text_center_offset_px,
              line_center_offset_px: span.line_center_offset_px,
              endpoint_residual_px: span.endpoint_residual_px,
              perpendicular_offset_px: span.perpendicular_offset_px,
              intervening_wall_count: span.intervening_wall_count
            }))
          }))
        }
      };
    }),
    limitations: [
      Object.keys(state.ocrPredictions).length
        ? "OCR suggestions are machine-generated and remain unverified until a user checks the original crop."
        : "No OCR has been performed; manual transcription entries are user-entered and not machine-verified.",
      result.analysis_mode === "manual_geometry_only"
        ? "No AI detection or dimension association has been run; all wall and room geometry is user-drawn."
        : "Geometric association suggestions are axis-aligned box hypotheses; only explicitly confirmed line and wall-pair selections are marked as reviewed.",
      state.calibration.applied
        ? "A two-point scale was supplied by the user and recorded as pixels per millimetre; it is not an independently verified measurement or validated geometry."
        : "No pixel-to-unit scale or measured geometry has been inferred.",
      result.analysis_mode === "manual_geometry_only"
        ? "No detector candidates or measured dimensions are present in this manual-only project."
        : "Bounding boxes are detector candidates, not measured wall geometry.",
      "Manual wall segments are user-created linework and have not been independently validated or topologically connected.",
      state.reconstruction
        ? "Dimension-constrained detected wall-face edges are included as editable draft geometry. They are not topologically joined or certified, and no room, opening or diagonal-wall reconstruction is included."
        : "No dimension-constrained CAD geometry has been generated."
    ]
  };
  return review;
}

function exportReviewJson() {
  const review = buildReviewObject();
  if (!review) return;
  const safeStem = (state.file?.name || "drawing")
    .replace(/\.[^.]+$/, "")
    .replace(/[^a-zA-Z0-9._-]+/g, "-")
    .slice(0, 60) || "drawing";
  const blob = new Blob([JSON.stringify(review, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = safeStem + "-planline-review.json";
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function encodeFileBase64(file) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = "";
  for (let offset = 0; offset < bytes.length; offset += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000));
  }
  return btoa(binary);
}

function decodeFileBase64(value) {
  const binary = atob(value);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  return bytes;
}

async function saveProject() {
  if (state.staleDimensionIds.size) {
    showNotice(
      "Revalidate saved dimensions before saving",
      "Some cached dimension values could not be confirmed by the current parser. Re-interpret those entries and manually verify them first; the original project file remains unchanged."
    );
    return;
  }
  const sourceFile = state.file;
  const sourceResult = state.result;
  if (!sourceFile || !sourceResult) return;
  const review = buildReviewObject();
  if (!review) return;

  // Capture every project field before the asynchronous file read. The source
  // bytes and the geometry/review snapshot must always describe the same
  // workspace, even if the user switches drawings while encoding is running.
  const snapshot = JSON.parse(JSON.stringify({
    format: "planline-project",
    format_version: 1,
    created_at: new Date().toISOString(),
    source: {
      filename: sourceFile.name,
      mime_type: sourceFile.type || "application/octet-stream",
      last_modified: sourceFile.lastModified || Date.now(),
      size_bytes: sourceFile.size
    },
    analysis_result: sourceResult,
    geometry: state.geometry.segments,
    reconstruction: state.reconstruction,
    geometry_next_id: state.geometry.nextId,
    rooms: state.geometry.rooms,
    room_next_id: state.geometry.nextRoomId,
    openings: state.geometry.openings,
    opening_next_id: state.geometry.nextOpeningId,
    dimension_constraint_graph: collectDimensionGraphForm(),
    dimension_network_adjustment:
      state.dimensionGraphAdjustmentUndo &&
      state.dimensionGraphAdjustmentUndo.appliedSignature === dimensionGeometrySignature()
        ? {
            geometry_before: state.dimensionGraphAdjustmentUndo.geometryBefore,
            previous_junction_candidates: state.dimensionGraphAdjustmentUndo.previousJunctionCandidates,
            previous_opening_candidates: state.dimensionGraphAdjustmentUndo.previousOpeningCandidates,
            previous_warnings: state.dimensionGraphAdjustmentUndo.previousWarnings,
            applied_signature: state.dimensionGraphAdjustmentUndo.appliedSignature
          }
        : null,
    review
  }));
  snapshot.source.data_base64 = await encodeFileBase64(sourceFile);

  const safeStem = (sourceFile.name || "drawing")
    .replace(/\.[^.]+$/, "")
    .replace(/[^a-zA-Z0-9._-]+/g, "-")
    .slice(0, 60) || "drawing";
  const blob = new Blob([JSON.stringify(snapshot)], { type: "application/vnd.planline.project+json" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = safeStem + ".planline";
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1500);
  window.PlanlineRecentProjects?.record(safeStem + ".planline", sourceFile.name);
  showNotice("Project saved", "The source drawing, review, wall geometry, room polygons, opening markers and dimension-driven draft with its X/Y scales were packaged into a consistent local .planline snapshot. Nothing was uploaded.");
}
async function restoreProjectReview(review, isCurrentProject = () => true) {
  const entries = review?.manual_dimension_text_review || [];
  const defaultUnit = review?.analysis?.default_dimension_unit;
  $("#drawingDimensionUnit").value = ["mm", "cm", "m", "in", "ft"].includes(defaultUnit) ? defaultUnit : "";
  state.ocrModelId = review?.analysis?.ocr_model_id || null;
  state.ocrDevice = review?.analysis?.ocr_device || null;
  if (state.ocrModelId && [...$("#ocrModelSelect").options].some((option) => option.value === state.ocrModelId)) {
    $("#ocrModelSelect").value = state.ocrModelId;
  }
  if (state.ocrDevice && [...$("#ocrDeviceSelect").options].some((option) => option.value === state.ocrDevice)) {
    $("#ocrDeviceSelect").value = state.ocrDevice;
  }
  const reviewRows = [...document.querySelectorAll(".dimension-text-item")];
  const claimedRows = new Set();
  const interpretationTasks = [];
  const staleDimensionIds = new Set();
  let unmatchedEntries = 0;

  entries.forEach((entry, index) => {
    if (!entry || typeof entry !== "object" || Array.isArray(entry)) {
      unmatchedEntries += 1;
      return;
    }
    // ID-bearing records must match that exact detection. Positional fallback
    // is reserved for older records without IDs, and a row can be claimed only
    // once so mixed ID/legacy records cannot overwrite one another.
    const detectionId = typeof entry.detection_id === "string" && entry.detection_id
      ? entry.detection_id : null;
    const row = detectionId
      ? reviewRows.find((item) => item.dataset.detectionId === detectionId)
      : reviewRows[index];
    if (!row || claimedRows.has(row)) {
      unmatchedEntries += 1;
      return;
    }
    claimedRows.add(row);

    const textInput = row.querySelector(".dimension-text-value");
    const styleInput = row.querySelector(".dimension-text-style");
    const verifiedInput = row.querySelector(".dimension-text-verified-input");
    const lineSelect = row.querySelector(".dimension-line-select");
    const spanSelect = row.querySelector(".dimension-wall-span-select");
    const associationVerified = row.querySelector(".dimension-association-verified-input");
    if (textInput) textInput.value = entry.raw_text || "";
    if (styleInput) styleInput.value = entry.text_style || "unknown";
    if (verifiedInput) verifiedInput.checked = Boolean(entry.verified);

    // Never trust a cached numeric value from a saved project. Re-run the
    // current parser against the saved transcription before making it
    // available to scale, reconstruction or dimension-network consumers.
    const cachedValue = Number(entry.parsed_value_mm);
    const hadCachedLinearValue = entry.dimension_type === "linear" &&
      entry.parsed_value_mm !== null && entry.parsed_value_mm !== undefined &&
      Number.isFinite(cachedValue) && cachedValue > 0;
    delete row.dataset.parsedValueMm;
    delete row.dataset.dimensionType;
    delete row.dataset.dimensionUnitAssumed;
    if (hadCachedLinearValue) {
      const interpretation = row.querySelector(".dimension-interpretation");
      const interpretButton = row.querySelector(".interpret-dimension-button");
      const staleId = detectionId || row.dataset.detectionId;
      if (textInput?.value.trim() && interpretation && interpretButton) {
        interpretationTasks.push((async () => {
          await interpretDimensionForRow(textInput, interpretation, interpretButton);
          const currentValue = Number(row.dataset.parsedValueMm);
          const tolerance = Math.max(0.000001, Math.abs(cachedValue) * 1e-9);
          const stillMatches = Number.isFinite(currentValue) &&
            Math.abs(currentValue - cachedValue) <= tolerance;
          if (!stillMatches) {
            if (staleId) staleDimensionIds.add(staleId);
            if (verifiedInput) {
              verifiedInput.checked = false;
              verifiedInput.dispatchEvent(new Event("change", { bubbles: true }));
            }
            if (associationVerified) {
              associationVerified.checked = false;
              associationVerified.dispatchEvent(new Event("change", { bubbles: true }));
            }
          }
          const scaleButton = row.querySelector(".use-dimension-scale");
          if (scaleButton) scaleButton.disabled = !stillMatches || !verifiedInput?.checked;
        })());
      } else {
        if (staleId) staleDimensionIds.add(staleId);
        if (verifiedInput) verifiedInput.checked = false;
        if (associationVerified) associationVerified.checked = false;
      }
    }

    if (entry.ocr_suggestion && typeof entry.ocr_suggestion === "object" && detectionId) {
      state.ocrPredictions[detectionId] = entry.ocr_suggestion;
      showOcrSuggestion(row, entry.ocr_suggestion);
    }
    const association = entry.association || {};
    if (lineSelect && association.dimension_line_id) {
      lineSelect.value = association.dimension_line_id;
      lineSelect.dispatchEvent(new Event("change", { bubbles: true }));
      const candidate = (association.candidate_lines || []).find(
        (item) => item.dimension_line_id === association.dimension_line_id
      );
      const targetWallIds = JSON.stringify(association.wall_ids || []);
      const spanIndex = (candidate?.wall_spans || []).findIndex(
        (span) => JSON.stringify(span.wall_ids || []) === targetWallIds
      );
      if (spanSelect && spanIndex >= 0) {
        spanSelect.value = String(spanIndex);
        spanSelect.dispatchEvent(new Event("change", { bubbles: true }));
        if (associationVerified) {
          associationVerified.checked = Boolean(association.confirmed);
          associationVerified.dispatchEvent(new Event("change", { bubbles: true }));
        }
      }
    }
  });

  await Promise.all(interpretationTasks);
  // A parser response may finish after another project has taken ownership.
  // Do not apply calibration or draw overlays from this stale restore.
  if (!isCurrentProject()) {
    return { unmatchedEntries, staleDimensionIds: [...staleDimensionIds], aborted: true };
  }
  if (review?.calibration) {
    state.calibration = {
      points: (review.calibration.points_px || []).map((point) => ({ x: point.x, y: point.y })),
      picking: false,
      applied: { ...review.calibration }
    };
    $("#calibrationDistance").value = String(review.calibration.known_distance);
    $("#calibrationUnit").value = review.calibration.input_unit;
    $("#calibrationResult").textContent = review.calibration.method === "verified_dimension_association"
      ? "Restored scale from confirmed match " + (review.calibration.reference_dimension_text || review.calibration.known_distance_mm + " mm") + "."
      : review.calibration.method === "verified_dimension_two_point_reference"
        ? "Restored scale from verified dimension " + (review.calibration.reference_dimension_text || review.calibration.known_distance_mm + " mm") + "."
        : Number(review.calibration.pixel_distance).toFixed(1) + " px / " +
          Number(review.calibration.known_distance_mm).toLocaleString(undefined, { maximumFractionDigits: 3 }) +
          " mm = " + Number(review.calibration.pixels_per_mm).toFixed(6) +
          " px/mm. Restored manual reference.";
    renderCalibrationStatus();
    drawDetections(state.previewUrl, state.detections, state.result.image);
  } else {
    clearCalibration();
  }
  return { unmatchedEntries, staleDimensionIds: [...staleDimensionIds] };
}


function isValidReconstructionState(reconstruction, segments, analysisResult) {
  const generated = (Array.isArray(segments) ? segments : [])
    .filter((segment) => segment?.created_by_reconstruction === true);
  if (!generated.length) return reconstruction == null;
  if (!reconstruction || reconstruction.status !== "draft" ||
      !Number.isFinite(reconstruction.scale?.pixels_per_mm_x) ||
      reconstruction.scale.pixels_per_mm_x <= 0 ||
      !Number.isFinite(reconstruction.scale?.pixels_per_mm_y) ||
      reconstruction.scale.pixels_per_mm_y <= 0 ||
      !Array.isArray(reconstruction.measurements) ||
      reconstruction.measurements.length < 2 ||
      !Array.isArray(reconstruction.segments)) return false;
  const wallIds = new Set((analysisResult?.detections || [])
    .filter((item) => item.class_name === "wall")
    .map((item) => item.id));
  const draftIds = new Set(reconstruction.segments.map((segment) => segment.id));
  const validMeasurements = reconstruction.measurements.every((measurement) =>
    ["x", "y"].includes(measurement.axis) &&
    Number.isFinite(measurement.value_mm) && measurement.value_mm > 0 &&
    Number.isFinite(measurement.pixels_per_mm) && measurement.pixels_per_mm > 0 &&
    Array.isArray(measurement.wall_ids) && measurement.wall_ids.length === 2 &&
    measurement.wall_ids.every((id) => wallIds.has(id))
  );
  const validOpeningCandidates = (reconstruction.opening_candidates || []).every((candidate) =>
    candidate && /^opening-candidate-[0-9]{3,}$/.test(candidate.id || "") &&
    Array.isArray(candidate.wall_ids) && candidate.wall_ids.length === 2 &&
    candidate.wall_ids.every((id) => wallIds.has(id)) &&
    ["x", "y"].includes(candidate.axis) &&
    Number.isFinite(candidate.width_mm) && candidate.width_mm >= 450 && candidate.width_mm <= 3000 &&
    candidate.status === "candidate_requires_review" &&
    ["pending", "added"].includes(candidate.review_status || "pending") &&
    Number.isFinite(candidate.start_px?.x) && Number.isFinite(candidate.start_px?.y) &&
    Number.isFinite(candidate.end_px?.x) && Number.isFinite(candidate.end_px?.y) &&
    candidate.start_px.x >= 0 && candidate.start_px.y >= 0 &&
    candidate.end_px.x >= 0 && candidate.end_px.y >= 0 &&
    candidate.start_px.x <= analysisResult.image.width && candidate.end_px.x <= analysisResult.image.width &&
    candidate.start_px.y <= analysisResult.image.height && candidate.end_px.y <= analysisResult.image.height
  );
  const validJunctions = (reconstruction.junction_candidates || []).every((candidate) => {
    if (!candidate || !Array.isArray(candidate.source_detection_ids) ||
        candidate.source_detection_ids.length < 2 ||
        !Array.isArray(candidate.segment_ids) || candidate.segment_ids.length < 2 ||
        candidate.status !== "candidate_requires_review") return false;
    // Endpoint metadata was added without changing the v1 project format;
    // older saved projects remain readable but their candidates stay review-only.
    if (candidate.endpoints === undefined) return true;
    const validReferences = Array.isArray(candidate.endpoints) && candidate.endpoints.length === 2 &&
      ["pending", "joined"].includes(candidate.review_status) &&
      Number.isFinite(candidate.point_px?.x) && Number.isFinite(candidate.point_px?.y) &&
      candidate.point_px.x >= 0 && candidate.point_px.y >= 0 &&
      candidate.point_px.x <= analysisResult.image.width &&
      candidate.point_px.y <= analysisResult.image.height &&
      candidate.endpoints.every((reference) =>
        draftIds.has(reference.segment_id) &&
        candidate.segment_ids.includes(reference.segment_id) &&
        ["start_px", "end_px"].includes(reference.endpoint) &&
        Number.isFinite(reference.original_point_px?.x) &&
        Number.isFinite(reference.original_point_px?.y) &&
        reference.original_point_px.x >= 0 && reference.original_point_px.y >= 0 &&
        reference.original_point_px.x <= analysisResult.image.width &&
        reference.original_point_px.y <= analysisResult.image.height
      );
    if (!validReferences) return false;
    if (candidate.review_status === "joined") {
      return candidate.endpoints.every((reference) => {
        const segment = generated.find((item) => item.id === reference.segment_id);
        const point = segment?.[reference.endpoint];
        return point && Math.hypot(
          point.x - candidate.point_px.x,
          point.y - candidate.point_px.y
        ) <= 0.05;
      });
    }
    return true;
  });
  return validMeasurements && validJunctions && validOpeningCandidates && generated.every((segment) =>
    wallIds.has(segment.source_detection_id) && draftIds.has(segment.id)
  );
}

function isValidProjectGeometry(project) {
  const segments = project.geometry ?? [];
  const rooms = project.rooms ?? [];
  const openings = project.openings ?? [];
  if (!Array.isArray(segments) || !Array.isArray(rooms) || !Array.isArray(openings)) return false;
  if (project.geometry_next_id !== undefined &&
      (!Number.isInteger(project.geometry_next_id) || project.geometry_next_id < 1)) return false;
  if (project.room_next_id !== undefined &&
      (!Number.isInteger(project.room_next_id) || project.room_next_id < 1)) return false;
  if (project.opening_next_id !== undefined &&
      (!Number.isInteger(project.opening_next_id) || project.opening_next_id < 1)) return false;
  const ids = new Set();
  const pageIndex = project.analysis_result.source?.page_index ?? 0;
  const inBounds = (point) => point && Number.isFinite(point.x) && Number.isFinite(point.y) &&
    point.x >= 0 && point.y >= 0 &&
    point.x <= project.analysis_result.image.width &&
    point.y <= project.analysis_result.image.height;
  const validSegments = segments.every((segment) => {
    const manual = segment?.created_by_user === true && /^manual-wall-[0-9]{3,}$/.test(segment.id || "");
    const reconstructed = segment?.created_by_reconstruction === true &&
      /^reconstructed-wall-[0-9]{4,}$/.test(segment.id || "") &&
      typeof segment.source_detection_id === "string" &&
      Number.isFinite(segment.detector_confidence) &&
      segment.detector_confidence >= 0 && segment.detector_confidence <= 1 &&
      ["horizontal", "vertical"].includes(segment.wall_orientation);
    if (!segment || typeof segment.id !== "string" || (!manual && !reconstructed) ||
        ids.has(segment.id) || segment.type !== "wall_segment" ||
        !Number.isInteger(segment.source_page_index) || segment.source_page_index !== pageIndex) return false;
    ids.add(segment.id);
    return inBounds(segment.start_px) && inBounds(segment.end_px) &&
      Math.hypot(segment.end_px.x - segment.start_px.x, segment.end_px.y - segment.start_px.y) >= 3;
  });
  if (!validSegments) return false;
  const validRooms = rooms.every((room) => {
    if (!room || typeof room.id !== "string" || !/^manual-room-[0-9]{3,}$/.test(room.id) ||
        ids.has(room.id) || room.type !== "room_polygon" || room.created_by_user !== true ||
        !Number.isInteger(room.source_page_index) || room.source_page_index !== pageIndex ||
        !Array.isArray(room.vertices_px) || room.vertices_px.length < 3 ||
        !room.vertices_px.every(inBounds)) return false;
    ids.add(room.id);
    return isSimplePolygon(room.vertices_px) && polygonAreaPx2(room.vertices_px) >= 9;
  });
  if (!validRooms) return false;
  return openings.every((opening) => {
    if (!opening || typeof opening.id !== "string" || !/^manual-opening-[0-9]{3,}$/.test(opening.id) ||
        ids.has(opening.id) || opening.type !== "opening_marker" || opening.created_by_user !== true ||
        !["door", "window", "unknown"].includes(opening.opening_type) ||
        !["x", "y"].includes(opening.axis) ||
        !Number.isInteger(opening.source_page_index) || opening.source_page_index !== pageIndex ||
        !Array.isArray(opening.source_detection_ids) || opening.source_detection_ids.length !== 2 ||
        !opening.source_detection_ids.every((id) => project.analysis_result.detections.some((detection) =>
          detection.id === id && detection.class_name === "wall")) ||
        !Number.isFinite(opening.width_mm) || opening.width_mm <= 0 ||
        (opening.candidate_id !== undefined && !/^opening-candidate-[0-9]{3,}$/.test(opening.candidate_id))) return false;
    ids.add(opening.id);
    return inBounds(opening.start_px) && inBounds(opening.end_px) &&
      Math.hypot(opening.end_px.x - opening.start_px.x, opening.end_px.y - opening.start_px.y) >= 3;
  });
}

async function openProjectFile(file, requestId = ++projectOpenGeneration, preserveHandoff = false) {
  if (!preserveHandoff) discardPendingProjectHandoff();
  if (!file) return false;
  if (file.size > 100 * 1024 * 1024) {
    if (requestId === projectOpenGeneration) showNotice("Project file is too large", "Planline project files are limited to 100 MB.");
    return false;
  }
  try {
    let projectText;
    try {
      projectText = await file.text();
      if (requestId !== projectOpenGeneration) return false;
    } catch (error) {
      throw new Error("Could not read project file: " + (error.message || "The selected file is unavailable."));
    }
    let project;
    try {
      project = JSON.parse(projectText);
    } catch {
      throw new Error("Unsupported Planline project file: invalid JSON.");
    }
    const validationFailures = [];
    if (project.format !== "planline-project" || project.format_version !== 1) validationFailures.push("unsupported format/version");
    if (!project.source?.filename || !project.source?.data_base64) validationFailures.push("missing embedded source drawing");
    if (!project.analysis_result?.image || !Array.isArray(project.analysis_result.detections) ||
        !project.analysis_result.preview_data_url) validationFailures.push("missing analysis image, detections or preview");
    if (!project.review || !Array.isArray(project.review.manual_dimension_text_review)) validationFailures.push("invalid review data");
    if (project.analysis_result?.image && !isValidProjectGeometry(project)) validationFailures.push("invalid editable geometry");
    if (project.dimension_constraint_graph !== undefined && !isValidDimensionGraph(project.dimension_constraint_graph)) validationFailures.push("invalid dimension constraint graph");
    if (!isValidDimensionNetworkAdjustment(project.dimension_network_adjustment, project)) validationFailures.push("invalid dimension-network adjustment snapshot");
    if (project.analysis_result?.image &&
        !isValidReconstructionState(project.reconstruction, project.geometry, project.analysis_result)) validationFailures.push("invalid reconstruction metadata");
    if (!/\.(png|jpe?g|webp|tiff?|pdf)$/i.test(project.source?.filename || "")) validationFailures.push("unsupported source filename");
    if (!Number.isInteger(project.source?.size_bytes) || project.source.size_bytes < 1 ||
        project.source.size_bytes > 25 * 1024 * 1024) validationFailures.push("invalid source file size");
    if (!Number.isFinite(project.analysis_result?.image?.width) || project.analysis_result.image.width < 1 ||
        !Number.isFinite(project.analysis_result?.image?.height) || project.analysis_result.image.height < 1) validationFailures.push("invalid image dimensions");
    if (validationFailures.length) {
      throw new Error("Unsupported Planline project file: " + validationFailures.join(", ") + ".");
    }
    const bytes = decodeFileBase64(project.source.data_base64);
    if (project.source.size_bytes && bytes.byteLength !== project.source.size_bytes) {
      throw new Error("The embedded source drawing failed its size check.");
    }
    const sourceFile = new File([bytes], project.source.filename, {
      type: project.source.mime_type || "application/octet-stream",
      lastModified: project.source.last_modified || Date.now()
    });
    setFile(sourceFile, { projectSource: true });
    state.result = project.analysis_result;
    // Keep saving disabled while asynchronous parser revalidation is in flight.
    state.staleDimensionIds = new Set(["project-restore-pending"]);
    updateProjectSaveControl();
    state.geometry.segments = Array.isArray(project.geometry) ? project.geometry : [];
    state.reconstruction = project.reconstruction && typeof project.reconstruction === "object"
      ? project.reconstruction : null;
    syncReconstructionSegmentCopies();
    $("#reconstructionStatus").textContent = state.reconstruction
      ? "Restored " + (state.reconstruction.segments?.length || 0) +
        " generated wall-face edges. Inspect them before exporting."
      : "Analyse a drawing, verify horizontal and vertical dimensions, and confirm their wall pairs.";
    $("#reconstructionStatus").dataset.state = state.reconstruction ? "warning" : "";
    state.geometry.nextId = Number.isInteger(project.geometry_next_id) ? project.geometry_next_id : state.geometry.segments.length + 1;
    state.geometry.rooms = Array.isArray(project.rooms) ? project.rooms : [];
    state.geometry.nextRoomId = Number.isInteger(project.room_next_id) ? project.room_next_id : state.geometry.rooms.length + 1;
    state.geometry.openings = Array.isArray(project.openings) ? project.openings : [];
    state.geometry.nextOpeningId = Number.isInteger(project.opening_next_id) ? project.opening_next_id : state.geometry.openings.length + 1;
    restoreDimensionGraphForm(project.dimension_constraint_graph || { nodes: [], constraints: [] });
    if (project.dimension_network_adjustment) {
      const adjustment = project.dimension_network_adjustment;
      state.dimensionGraphAdjustmentUndo = {
        geometryBefore: adjustment.geometry_before,
        previousJunctionCandidates: adjustment.previous_junction_candidates,
        previousOpeningCandidates: adjustment.previous_opening_candidates,
        previousWarnings: adjustment.previous_warnings,
        appliedSignature: adjustment.applied_signature
      };
    }
    state.geometry.selectedId = null;
    state.geometry.pendingPoint = null;
    state.previewUrl = project.analysis_result.preview_data_url;
    state.detections = project.analysis_result.detections || [];
    renderResults(state.result);
    updateWorkflow(project.analysis_result.analysis_mode === "manual_geometry_only" ? "draw" : "review");
    renderGeometryControls();
    const restoreSummary = await restoreProjectReview(
      project.review,
      () => requestId === projectOpenGeneration
    );
    if (requestId !== projectOpenGeneration || restoreSummary.aborted) return false;
    if (restoreSummary.staleDimensionIds.length) {
      const staleIds = new Set(restoreSummary.staleDimensionIds);
      const undoGeometry = Array.isArray(state.dimensionGraphAdjustmentUndo?.geometryBefore)
        ? state.dimensionGraphAdjustmentUndo.geometryBefore : state.geometry.segments;
      state.geometry.segments = undoGeometry.filter((segment) => !segment.created_by_reconstruction);
      state.reconstruction = null;
      state.dimensionGraphAdjustmentUndo = null;
      $("#reconstructionStatus").textContent =
        "The saved dimension-driven draft was not restored because one or more cached measurements failed current revalidation.";
      $("#reconstructionStatus").dataset.state = "warning";
      syncReconstructionSegmentCopies();
      const graph = collectDimensionGraphForm();
      graph.constraints = graph.constraints.filter((item) =>
        !(typeof item.id === "string" && item.id.startsWith("drawing-") &&
          staleIds.has(item.id.slice("drawing-".length)))
      );
      restoreDimensionGraphForm(graph);
      if (["verified_dimension_association", "verified_dimension_two_point_reference"]
          .includes(project.review?.calibration?.method)) {
        clearCalibration();
      }
      renderGeometryControls();
    }
    if (state.dimensionGraphAdjustmentUndo) renderSavedDimensionNetworkAdjustmentUndo();
    state.staleDimensionIds = new Set(restoreSummary.staleDimensionIds);
    updateProjectSaveControl();
    window.PlanlineRecentProjects?.record(file.name, project.source.filename);
    const restoreWarnings = [];
    if (restoreSummary.unmatchedEntries) {
      restoreWarnings.push(
        restoreSummary.unmatchedEntries + " saved dimension review entr" +
        (restoreSummary.unmatchedEntries === 1 ? "y could not" : "ies could not") +
        " be matched to a unique drawing candidate. No other row was overwritten."
      );
    }
    if (restoreSummary.staleDimensionIds.length) {
      restoreWarnings.push(
        restoreSummary.staleDimensionIds.length + " cached dimension value(s) failed current parser validation. " +
        "Their verified state, dependent scale and dimension-driven geometry were not restored. Saving is blocked until each affected value is re-interpreted and manually verified; keep the original project file."
      );
    }
    if (restoreWarnings.length) {
      showNotice(
        "Project opened with review warnings",
        restoreWarnings.join(" ") + " Keep the original project file; a new save contains only the review data restored in this session."
      );
    } else {
      showNotice("Project opened", "The source drawing, previous analysis, manual transcriptions, wall and room geometry, opening markers, associations and calibration were restored locally.");
    }
    return true;
  } catch (error) {
    if (requestId === projectOpenGeneration) {
      showNotice("Could not open project", error.message || "The project file is damaged or uses an unsupported version.");
    }
    return false;
  } finally {
    if (requestId === projectOpenGeneration) $("#projectInput").value = "";
  }
}

document.addEventListener("change", (event) => {
  if (!event.target.matches?.(".dimension-text-verified-input")) return;
  const row = event.target.closest(".dimension-text-item");
  const detectionId = row?.dataset.detectionId;
  if (event.target.checked && detectionId && row.dataset.parsedValueMm &&
      row.dataset.dimensionType === "linear") {
    state.staleDimensionIds.delete(detectionId);
  }
  updateProjectSaveControl();
});

$("#saveProject").addEventListener("click", saveProject);
$("#openProject").addEventListener("click", () => $("#projectInput").click());
$("#projectInput").addEventListener("change", (event) => {
  workflowNavigationStage = null;
  const file = event.target.files?.[0];
  if (file) openProjectFile(file);
});

$("#exportReview").addEventListener("click", exportReviewJson);
$("#brightnessControl").addEventListener("input", () => {
  $("#brightnessValue").textContent = $("#brightnessControl").value;
});
$("#contrastControl").addEventListener("input", () => {
  $("#contrastValue").textContent = Number($("#contrastControl").value).toFixed(2) + "×";
});
$("#resetImageCleanup").addEventListener("click", () => {
  $("#brightnessControl").value = "0";
  $("#contrastControl").value = "1";
  $("#brightnessValue").textContent = "0";
  $("#contrastValue").textContent = "1.00×";
});
$("#confidenceThreshold").addEventListener("input", () => {
  $("#confidenceValue").textContent = Number($("#confidenceThreshold").value).toFixed(2);
});

function addDimensionConstraintRow(values = {}) {
  const row = document.createElement("div");
  row.className = "dimension-constraint-row";

  const fields = [
    ["Reference", "constraint-id", "text", values.id ?? ""],
    ["From point", "constraint-start", "text", values.start_node ?? ""],
    ["To point", "constraint-end", "text", values.end_node ?? ""],
    ["Axis", "constraint-axis", "select", values.axis ?? "x"],
    ["Direction", "constraint-direction", "select", values.direction ?? "forward"],
    ["Length (mm)", "constraint-value", "number", values.value_mm ?? ""]
  ];
  fields.forEach(([labelText, className, type, value]) => {
    const label = document.createElement("label");
    label.textContent = labelText;
    let input;
    if (type === "select") {
      input = document.createElement("select");
      const options = className === "constraint-axis"
        ? [["x", "X"], ["y", "Y"]]
        : [["forward", "From → To"], ["reverse", "To → From"]];
      options.forEach(([optionValue, text]) => {
        const option = document.createElement("option");
        option.value = optionValue;
        option.textContent = text;
        input.append(option);
      });
    } else {
      input = document.createElement("input");
      input.type = type;
      if (type === "text") input.maxLength = 80;
      if (type === "number") {
        input.min = "0";
        input.step = "any";
        input.inputMode = "decimal";
        input.placeholder = "e.g. 4200";
      }
    }
    input.className = className;
    input.value = value === null ? "" : String(value);
    label.append(input);
    row.append(label);
  });

  const verifyLabel = document.createElement("label");
  verifyLabel.className = "chain-verify-label";
  const verify = document.createElement("input");
  verify.type = "checkbox";
  verify.className = "constraint-verified";
  verify.checked = Boolean(values.verified);
  verifyLabel.append(verify, document.createTextNode(" Verified"));
  row.append(verifyLabel);

  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "remove-dimension-constraint toolbar-button";
  remove.textContent = "×";
  remove.setAttribute("aria-label", "Remove dimension constraint");
  row.append(remove);
  $("#dimensionConstraintRows").append(row);
}

function renumberDimensionConstraintRows() {
  const rows = [...$("#dimensionConstraintRows").querySelectorAll(".dimension-constraint-row")];
  rows.forEach((row, index) => {
    const remove = row.querySelector(".remove-dimension-constraint");
    remove.disabled = rows.length === 1;
    remove.setAttribute("aria-label", "Remove dimension constraint " + (index + 1));
  });
}

function collectDimensionGraphForm() {
  const nodes = $("#dimensionGraphNodes").value
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
  const constraints = [...$("#dimensionConstraintRows").querySelectorAll(".dimension-constraint-row")]
    .map((row) => {
      const valueText = row.querySelector(".constraint-value").value.trim();
      return {
        id: row.querySelector(".constraint-id").value.trim(),
        start_node: row.querySelector(".constraint-start").value.trim(),
        end_node: row.querySelector(".constraint-end").value.trim(),
        axis: row.querySelector(".constraint-axis").value,
        direction: row.querySelector(".constraint-direction").value,
        value_mm: valueText === "" ? null : Number(valueText),
        verified: row.querySelector(".constraint-verified").checked
      };
    })
    .filter((item) => item.id || item.start_node || item.end_node || item.value_mm !== null || item.verified);
  const toleranceText = $("#dimensionGraphTolerance").value.trim();
  return { nodes, constraints, tolerance_mm: toleranceText === "" ? 0.5 : Number(toleranceText) };
}

function hasAtMostDecimalPlaces(value, maximum) {
  const [coefficient, exponentText] = String(value).toLowerCase().split("e");
  const decimalPlaces = (coefficient.split(".")[1] || "").length - Number(exponentText || 0);
  return decimalPlaces <= maximum;
}

function isValidDimensionGraph(graph) {
  if (!graph || typeof graph !== "object" || Array.isArray(graph) ||
      !Array.isArray(graph.nodes) || graph.nodes.length > 1000 ||
      !Array.isArray(graph.constraints) || graph.constraints.length > 500 ||
      typeof graph.tolerance_mm !== "number" || !Number.isFinite(graph.tolerance_mm) ||
      graph.tolerance_mm < 0 || graph.tolerance_mm > 1_000_000 ||
      !hasAtMostDecimalPlaces(graph.tolerance_mm, 6)) return false;
  if (!graph.nodes.every((node) => typeof node === "string" && node.trim().length > 0 && node.length <= 80)) return false;
  if (new Set(graph.nodes.map((node) => node.trim())).size !== graph.nodes.length) return false;
  const ids = new Set();
  return graph.constraints.every((item) => {
    if (!item || typeof item !== "object" || Array.isArray(item)) return false;
    if (typeof item.id !== "string" || item.id.length > 80 || item.id.trim() !== item.id ||
        typeof item.start_node !== "string" || item.start_node.length > 80 || item.start_node.trim() !== item.start_node ||
        typeof item.end_node !== "string" || item.end_node.length > 80 || item.end_node.trim() !== item.end_node ||
        !("value_mm" in item)) return false;
    if (item.id && ids.has(item.id)) return false;
    if (item.id) ids.add(item.id);
    if (typeof item.start_node !== "string" || item.start_node.length > 80 ||
        typeof item.end_node !== "string" || item.end_node.length > 80) return false;
    if (item.start_node && item.end_node && item.start_node === item.end_node) return false;
    if (!["x", "y"].includes(item.axis) || !["forward", "reverse"].includes(item.direction) ||
        typeof item.verified !== "boolean") return false;
    if (item.value_mm !== null && item.value_mm !== undefined &&
        (!Number.isFinite(Number(item.value_mm)) || Number(item.value_mm) <= 0 ||
         Number(item.value_mm) > 1_000_000_000 || !hasAtMostDecimalPlaces(Number(item.value_mm), 9))) return false;
    if (item.verified && (item.value_mm === null || item.value_mm === undefined || item.value_mm === "")) return false;
    return true;
  });
}

function importReviewedDimensionsToGraph() {
  if (!state.result) return;
  const regions = state.result.dimension_regions || [];
  const rows = [...document.querySelectorAll(".dimension-text-item")];
  const detections = new Map((state.result.detections || []).map((item) => [item.id, item]));
  const imported = [];
  const importedNodes = new Set();

  regions.forEach((region) => {
    const row = rows.find((item) => item.dataset.detectionId === region.id);
    if (!row) return;
    const textVerified = Boolean(row.querySelector(".dimension-text-verified-input")?.checked);
    const associationVerified = Boolean(row.querySelector(".dimension-association-verified-input")?.checked);
    const valueMm = Number(row.dataset.parsedValueMm);
    if (!textVerified || !associationVerified || row.dataset.dimensionType !== "linear" ||
        !Number.isFinite(valueMm) || valueMm <= 0) return;

    const lineId = row.querySelector(".dimension-line-select")?.value || "";
    const spanSelect = row.querySelector(".dimension-wall-span-select");
    const association = region.association || {};
    const line = (association.candidate_lines || []).find((item) => item.dimension_line_id === lineId);
    const spanIndex = spanSelect && spanSelect.value !== "" ? Number(spanSelect.value) : -1;
    const span = Number.isInteger(spanIndex) && spanIndex >= 0 ? line?.wall_spans?.[spanIndex] : null;
    if (!line || !span || !Array.isArray(span.wall_ids) || span.wall_ids.length !== 2 ||
        span.wall_ids[0] === span.wall_ids[1]) return;

    const axis = line.orientation === "horizontal" ? "x" :
      line.orientation === "vertical" ? "y" : null;
    if (!axis) return;
    const wallPoints = span.wall_ids.map((id) => {
      const wall = detections.get(id);
      const box = wall?.bbox;
      if (!wall || wall.class_name !== "wall" || !box ||
          ![box.x1, box.y1, box.x2, box.y2].every(Number.isFinite)) return null;
      return {
        id,
        low: axis === "x" ? box.x1 : box.y1,
        high: axis === "x" ? box.x2 : box.y2,
        centre: axis === "x" ? (box.x1 + box.x2) / 2 : (box.y1 + box.y2) / 2
      };
    });
    if (wallPoints.some((point) => !point)) return;
    wallPoints.sort((left, right) => left.centre - right.centre || left.id.localeCompare(right.id));
    const [firstWall, secondWall] = wallPoints;
    // Dimension strings span the clear distance between facing wall faces,
    // not the distance between wall-box centres.
    const start = {
      id: firstWall.id + (axis === "x" ? ":x+" : ":y+"),
      coordinate: firstWall.high
    };
    const end = {
      id: secondWall.id + (axis === "x" ? ":x-" : ":y-"),
      coordinate: secondWall.low
    };
    if (end.coordinate - start.coordinate < 1) return;
    importedNodes.add(start.id);
    importedNodes.add(end.id);
    imported.push({
      id: "drawing-" + region.id,
      start_node: start.id,
      end_node: end.id,
      axis,
      direction: "forward",
      value_mm: Number(valueMm.toFixed(6)),
      verified: true
    });
  });

  const output = $("#dimensionNetworkResult");
  if (!imported.length) {
    output.classList.remove("hidden");
    output.dataset.status = "unresolved";
    output.textContent = "No dimensions are ready to import. Interpret each value as a linear measurement, tick the transcription verification box, select its dimension line and wall span, then confirm that association.";
    return;
  }

  const current = collectDimensionGraphForm();
  // Ignore the untouched starter row; preserve partially completed user entries.
  const existingConstraints = current.constraints.filter((item) =>
    item.start_node || item.end_node || item.value_mm !== null || item.verified
  );
  const merged = new Map(existingConstraints.map((item) => [item.id, item]));
  imported.forEach((item) => merged.set(item.id, item));
  // Imported wall-face IDs are scalar coordinates on the constraint's
  // axis (for example an X-facing wall face). They must not be added to the
  // shared point inventory, which is intentionally applied to both axes.
  // The solver already infers each axis's nodes from that axis's constraints.
  const graph = {
    nodes: [...new Set(current.nodes)].sort(),
    constraints: [...merged.values()],
    tolerance_mm: current.tolerance_mm
  };
  restoreDimensionGraphForm(graph);
  output.classList.remove("hidden");
  output.dataset.status = "needs_review";
  output.textContent = "Imported " + imported.length + " verified drawing dimension(s) and " +
    importedNodes.size + " axis-specific wall-face endpoint reference(s). The solver keeps X and Y endpoint networks separate; shared known-point IDs remain reserved for points that have both coordinates. Review the links before solving. Solved coordinates do not automatically alter CAD geometry.";
}

function restoreDimensionGraphForm(graph) {
  const value = graph && typeof graph === "object" ? graph : { nodes: [], constraints: [] };
  state.dimensionGraph = {
    nodes: Array.isArray(value.nodes) ? value.nodes : [],
    constraints: Array.isArray(value.constraints) ? value.constraints : []
  };
  state.dimensionGraphResult = null;
  state.dimensionGraphSolvedGeometrySignature = null;
  $("#dimensionGraphNodes").value = state.dimensionGraph.nodes.join(", ");
  $("#dimensionGraphTolerance").value = String(Number.isFinite(Number(value.tolerance_mm)) ? value.tolerance_mm : 0.5);
  $("#dimensionConstraintRows").replaceChildren();
  if (state.dimensionGraph.constraints.length) {
    state.dimensionGraph.constraints.forEach((item) => addDimensionConstraintRow(item));
  } else {
    addDimensionConstraintRow({ id: "dim-1" });
  }
  renumberDimensionConstraintRows();
  const output = $("#dimensionNetworkResult");
  output.classList.add("hidden");
  output.removeAttribute("data-status");
  output.replaceChildren();
}

function dimensionGeometrySignature(
  geometry = state.geometry,
  reconstruction = state.reconstruction
) {
  return JSON.stringify({
    segments: (geometry?.segments || []).map((segment) => ({
      id: segment.id,
      source_detection_id: segment.source_detection_id || null,
      created_by_reconstruction: segment.created_by_reconstruction === true,
      wall_orientation: segment.wall_orientation || null,
      wall_face_index: segment.wall_face_index || null,
      start_px: segment.start_px,
      end_px: segment.end_px
    })),
    rooms: geometry?.rooms || [],
    openings: geometry?.openings || [],
    pendingPoint: geometry?.pendingPoint || null,
    pendingRoom: geometry?.pendingRoom || [],
    junctionCandidates: reconstruction?.junction_candidates || [],
    openingCandidates: reconstruction?.opening_candidates || []
  });
}

function isValidDimensionNetworkAdjustment(snapshot, project) {
  if (snapshot === undefined || snapshot === null) return true;
  if (!snapshot || typeof snapshot !== "object" || Array.isArray(snapshot) ||
      !Array.isArray(snapshot.geometry_before) ||
      !Array.isArray(snapshot.previous_junction_candidates) ||
      !Array.isArray(snapshot.previous_opening_candidates) ||
      !Array.isArray(snapshot.previous_warnings) ||
      typeof snapshot.applied_signature !== "string" ||
      snapshot.applied_signature.length < 1 ||
      snapshot.applied_signature.length > 1_000_000) return false;

  const geometry = Array.isArray(project.geometry) ? project.geometry : [];
  if (!geometry.length || snapshot.geometry_before.length !== geometry.length ||
      snapshot.geometry_before.length > 2000 ||
      snapshot.previous_junction_candidates.length > 4000 ||
      snapshot.previous_opening_candidates.length > 4000 ||
      snapshot.previous_warnings.length > 200) return false;

  const currentIds = new Set(geometry.map((segment) => segment?.id));
  const previousIds = new Set();
  const width = Number(project.analysis_result?.image?.width);
  const height = Number(project.analysis_result?.image?.height);
  if (!Number.isFinite(width) || !Number.isFinite(height) || width <= 0 || height <= 0) return false;
  for (const segment of snapshot.geometry_before) {
    if (!segment || typeof segment !== "object" || Array.isArray(segment) ||
        typeof segment.id !== "string" || !currentIds.has(segment.id) || previousIds.has(segment.id)) return false;
    previousIds.add(segment.id);
    for (const point of [segment.start_px, segment.end_px]) {
      if (!point || !Number.isFinite(point.x) || !Number.isFinite(point.y) ||
          point.x < 0 || point.x > width || point.y < 0 || point.y > height) return false;
    }
  }
  if (previousIds.size !== currentIds.size ||
      !snapshot.previous_warnings.every((warning) => typeof warning === "string" && warning.length <= 2000) ||
      !snapshot.previous_junction_candidates.every((item) => item && typeof item === "object" && !Array.isArray(item)) ||
      !snapshot.previous_opening_candidates.every((item) => item && typeof item === "object" && !Array.isArray(item))) return false;

  return snapshot.applied_signature === dimensionGeometrySignature({
    segments: geometry,
    rooms: project.rooms || [],
    openings: project.openings || []
  }, project.reconstruction);
}

function buildDimensionNetworkGeometryPlan() {
  const reject = (reason) => ({ available: false, reason });
  const result = state.dimensionGraphResult;
  if (PREVIEW_MODE) return reject("Action unavailable.");
  if (!state.result || !state.reconstruction) return reject("Generate a measured wall-face draft first.");
  if (!state.dimensionGraphSolvedGeometrySignature ||
      state.dimensionGraphSolvedGeometrySignature !== dimensionGeometrySignature()) {
    return reject("The wall draft has changed since the network was solved. Solve it again before applying coordinates.");
  }
  if (!result || result.status !== "consistent") {
    return reject("Both X and Y dimension networks must solve consistently before applying coordinates.");
  }
  if (state.dimensionGraphAdjustmentUndo) {
    return reject("Undo the previous dimension-network adjustment before applying another one.");
  }

  const currentGraph = collectDimensionGraphForm();
  if (!state.dimensionGraph || JSON.stringify(currentGraph) !== JSON.stringify(state.dimensionGraph)) {
    return reject("The dimension network has changed since it was solved. Solve it again before applying coordinates.");
  }
  if ((result.conflicts || []).length ||
      (result.unresolved_constraint_ids || []).length ||
      (result.unverified_constraint_ids || []).length ||
      (result.underconstrained_axes || []).length) {
    return reject("The solved graph still contains conflicts, unverified constraints or under-constrained axes.");
  }
  if (!currentGraph.constraints.length ||
      currentGraph.constraints.some((item) => !item.verified ||
        !Number.isFinite(Number(item.value_mm)) || Number(item.value_mm) <= 0)) {
    return reject("Every dimension constraint must contain a positive, verified measurement.");
  }
  const scaleConsistencyTolerance = 0.5;
  for (const measurement of (state.reconstruction.measurements || [])) {
    const axis = measurement.axis;
    const wallIds = measurement.wall_ids || [];
    if (!["x", "y"].includes(axis) || wallIds.length !== 2) continue;
    const possibleNodePairs = axis === "x"
      ? [
          new Set([wallIds[0] + ":x+", wallIds[1] + ":x-"]),
          new Set([wallIds[1] + ":x+", wallIds[0] + ":x-"])
        ]
      : [
          new Set([wallIds[0] + ":y+", wallIds[1] + ":y-"]),
          new Set([wallIds[1] + ":y+", wallIds[0] + ":y-"])
        ];
    const linkedConstraint = currentGraph.constraints.find((constraint) => {
      if (constraint.axis !== axis) return false;
      const nodes = new Set([constraint.start_node, constraint.end_node]);
      return nodes.size === 2 && possibleNodePairs.some((expectedNodes) =>
        nodes.size === expectedNodes.size &&
        [...nodes].every((node) => expectedNodes.has(node))
      );
    });
    if (linkedConstraint) {
      const confirmedValue = Number(measurement.value_mm);
      if (!Number.isFinite(confirmedValue) || confirmedValue <= 0) {
        return reject(
          "Confirmed drawing dimension " + measurement.detection_id +
          " has no valid millimetre value for a placement consistency check."
        );
      }
      if (Math.abs(Number(linkedConstraint.value_mm) - confirmedValue) > scaleConsistencyTolerance) {
        return reject(
          "Constraint " + linkedConstraint.id + " conflicts with confirmed drawing dimension " +
          measurement.detection_id + " (" + measurement.value_mm + " mm). Resolve the discrepancy before moving the wall draft."
        );
      }
    }
  }
  if (state.geometry.segments.length === 0 ||
      state.geometry.segments.some((segment) => segment.created_by_reconstruction !== true)) {
    return reject("Apply is available only to a draft containing detected wall-face geometry and no manually drawn wall segments.");
  }
  if ((state.geometry.rooms || []).length || (state.geometry.openings || []).length ||
      state.geometry.pendingPoint || (state.geometry.pendingRoom || []).length) {
    return reject("Finish or cancel any in-progress drawing, and remove room outlines and opening markers before adjusting the measured wall draft.");
  }
  if ((state.reconstruction.junction_candidates || []).some((item) => item.review_status === "joined")) {
    return reject("Undo existing endpoint joins before applying a dimension-network adjustment.");
  }

  const imageWidth = Number(state.result.image?.width);
  const imageHeight = Number(state.result.image?.height);
  const scale = state.reconstruction.scale || {};
  const scales = { x: Number(scale.pixels_per_mm_x), y: Number(scale.pixels_per_mm_y) };
  if (!Number.isFinite(imageWidth) || !Number.isFinite(imageHeight) ||
      imageWidth <= 0 || imageHeight <= 0 ||
      !Number.isFinite(scales.x) || scales.x <= 0 ||
      !Number.isFinite(scales.y) || scales.y <= 0) {
    return reject("A valid drawing size and confirmed X/Y pixel scales are required.");
  }

  const axisNodes = new Map();
  const parseNode = (node) => {
    if (typeof node !== "string") return null;
    const separator = node.lastIndexOf(":");
    if (separator <= 0) return null;
    const sourceDetectionId = node.slice(0, separator);
    const suffix = node.slice(separator + 1);
    if (!["x+", "x-", "y+", "y-"].includes(suffix)) return null;
    return {
      sourceDetectionId,
      axis: suffix[0],
      faceIndex: suffix[1] === "+" ? 2 : 1,
      suffix
    };
  };

  for (const axis of ["x", "y"]) {
    const axisResult = result.axes?.[axis];
    if (!axisResult || axisResult.status !== "consistent" ||
        axisResult.underconstrained !== false ||
        (axisResult.conflicts || []).length ||
        (axisResult.unresolved_constraint_ids || []).length ||
        (axisResult.unverified_constraint_ids || []).length) {
      return reject("The " + axis.toUpperCase() + " axis is not a fully verified, consistent network.");
    }
    if (!Array.isArray(axisResult.components) || axisResult.components.length !== 1 ||
        !Array.isArray(axisResult.components[0].nodes) || axisResult.components[0].nodes.length < 2) {
      return reject("The " + axis.toUpperCase() + " axis must contain one connected component with at least two wall-face points.");
    }
    const coordinates = axisResult.coordinates_mm_relative || {};
    const componentNodes = axisResult.components[0].nodes;
    const anchorNode = componentNodes[0];
    const anchorCoordinate = Number(coordinates[anchorNode]);
    if (!Number.isFinite(anchorCoordinate)) {
      return reject("The " + axis.toUpperCase() + " axis has no valid coordinate origin.");
    }

    const mapped = [];
    for (const node of componentNodes) {
      const parsed = parseNode(node);
      const coordinateMm = Number(coordinates[node]);
      if (!parsed || parsed.axis !== axis || !Number.isFinite(coordinateMm)) {
        return reject("Point " + node + " is not an imported wall-face reference on the " + axis.toUpperCase() + " axis.");
      }
      const expectedOrientation = axis === "x" ? "vertical" : "horizontal";
      const coordinateKey = axis;
      const otherKey = axis === "x" ? "y" : "x";
      const wallSegments = state.geometry.segments.filter(
        (segment) => segment.source_detection_id === parsed.sourceDetectionId
      );
      if (wallSegments.length !== 2 ||
          wallSegments.some((segment) => segment.wall_orientation !== expectedOrientation ||
            segment.created_by_reconstruction !== true) ||
          new Set(wallSegments.map((segment) => segment.wall_face_index)).size !== 2 ||
          !wallSegments.some((segment) => segment.wall_face_index === 1) ||
          !wallSegments.some((segment) => segment.wall_face_index === 2)) {
        return reject("Detected wall " + parsed.sourceDetectionId + " no longer has its two original parallel face lines.");
      }
      const faceSegment = wallSegments.find((segment) => segment.wall_face_index === parsed.faceIndex);
      const startValue = Number(faceSegment?.start_px?.[coordinateKey]);
      const endValue = Number(faceSegment?.end_px?.[coordinateKey]);
      if (!Number.isFinite(startValue) || !Number.isFinite(endValue) ||
          Math.abs(startValue - endValue) > 0.25 ||
          !Number.isFinite(Number(faceSegment.start_px?.[otherKey])) ||
          !Number.isFinite(Number(faceSegment.end_px?.[otherKey]))) {
        return reject("Wall-face reference " + node + " is no longer an axis-aligned detected edge.");
      }
      const currentPixel = (startValue + endValue) / 2;
      mapped.push({
        node,
        sourceDetectionId: parsed.sourceDetectionId,
        axis,
        faceIndex: parsed.faceIndex,
        currentPixel,
        coordinateMm,
        wallSegments
      });
      axisNodes.set(node, mapped[mapped.length - 1]);
    }

    const anchorPixel = mapped.find((item) => item.node === anchorNode)?.currentPixel;
    for (const item of mapped) {
      item.targetPixel = anchorPixel + (item.coordinateMm - anchorCoordinate) * scales[axis];
      if (!Number.isFinite(item.targetPixel)) {
        return reject("The solved " + axis.toUpperCase() + " coordinate for " + item.node + " is not finite.");
      }
    }

    for (const constraint of currentGraph.constraints.filter((item) => item.axis === axis)) {
      if (!axisNodes.has(constraint.start_node) || !axisNodes.has(constraint.end_node)) {
        return reject("Constraint " + constraint.id + " contains a point that is not mapped to detected wall geometry.");
      }
    }
  }

  const translationBySource = new Map();
  for (const item of axisNodes.values()) {
    const delta = item.targetPixel - item.currentPixel;
    const previous = translationBySource.get(item.sourceDetectionId);
    if (previous && (previous.axis !== item.axis || Math.abs(previous.delta - delta) > 0.5)) {
      return reject("The solved positions would change the thickness of detected wall " +
        item.sourceDetectionId + ". Review its two face measurements before applying.");
    }
    if (!previous) {
      translationBySource.set(item.sourceDetectionId, {
        axis: item.axis,
        delta,
        wallSegments: item.wallSegments
      });
    }
  }

  const updates = [];
  for (const [sourceDetectionId, translation] of translationBySource) {
    const axis = translation.axis;
    const key = axis;
    for (const segment of translation.wallSegments) {
      const nextStart = { ...segment.start_px, [key]: Number((segment.start_px[key] + translation.delta).toFixed(6)) };
      const nextEnd = { ...segment.end_px, [key]: Number((segment.end_px[key] + translation.delta).toFixed(6)) };
      for (const point of [nextStart, nextEnd]) {
        if (point.x < 0 || point.x > imageWidth || point.y < 0 || point.y > imageHeight) {
          return reject("Applying the network would move wall " + sourceDetectionId + " outside the drawing bounds.");
        }
      }
      updates.push({ segmentId: segment.id, start_px: nextStart, end_px: nextEnd });
    }
  }

  const allWallIds = new Set((state.result.detections || [])
    .filter((item) => item.class_name === "wall")
    .map((item) => item.id));
  const referencedWallCount = translationBySource.size;
  return {
    available: true,
    reason: "Ready to translate " + referencedWallCount + " referenced wall region(s), preserving both parallel faces. " +
      Math.max(0, allWallIds.size - referencedWallCount) +
      " unreferenced wall region(s) will remain where they were detected.",
    updates,
    referencedWallCount,
    unreferencedWallCount: Math.max(0, allWallIds.size - referencedWallCount)
  };
}

function updateDimensionNetworkGeometryActions() {
  const panel = $("#dimensionNetworkGeometryActions");
  if (!panel) return;
  const applyButton = $("#applyDimensionNetwork");
  const undoButton = $("#undoDimensionNetwork");
  const status = $("#dimensionNetworkGeometryStatus");
  if (!applyButton || !undoButton || !status) return;

  const undo = state.dimensionGraphAdjustmentUndo;
  const hasUndo = Boolean(undo);
  const currentSignature = dimensionGeometrySignature();
  const undoStillValid = hasUndo && undo.appliedSignature === currentSignature;
  undoButton.classList.toggle("hidden", !hasUndo);
  undoButton.disabled = !undoStillValid || PREVIEW_MODE;
  if (hasUndo && !undoStillValid) {
    applyButton.disabled = true;
    status.textContent = "The draft has changed since the adjustment, so its previous state can no longer be restored safely.";
    return;
  }
  if (hasUndo) {
    applyButton.disabled = true;
    status.textContent = "A dimension-network adjustment is active. Undo it before applying another solution.";
    return;
  }

  const plan = buildDimensionNetworkGeometryPlan();
  applyButton.disabled = !plan.available || PREVIEW_MODE;
  status.textContent = plan.reason;
}

function applyDimensionNetworkToWallDraft() {
  const plan = buildDimensionNetworkGeometryPlan();
  if (!plan.available) {
    showNotice("Dimension network not applied", plan.reason);
    updateDimensionNetworkGeometryActions();
    return;
  }

  const geometryBefore = state.geometry.segments.map((segment) => ({
    id: segment.id,
    start_px: { ...segment.start_px },
    end_px: { ...segment.end_px }
  }));
  const previousJunctionCandidates = JSON.parse(JSON.stringify(state.reconstruction.junction_candidates || []));
  const previousOpeningCandidates = JSON.parse(JSON.stringify(state.reconstruction.opening_candidates || []));
  const previousWarnings = [...(state.reconstruction.warnings || [])];

  const updates = new Map(plan.updates.map((item) => [item.segmentId, item]));
  state.geometry.segments = state.geometry.segments.map((segment) => {
    const update = updates.get(segment.id);
    return update ? {
      ...segment,
      start_px: { ...update.start_px },
      end_px: { ...update.end_px }
    } : segment;
  });
  syncReconstructionSegmentCopies();

  state.reconstruction.junction_candidates = [];
  state.reconstruction.opening_candidates = [];
  state.reconstruction.warnings = [
    ...previousWarnings,
    "The reviewer applied a fully verified, consistent X/Y dimension network to the referenced detected wall regions. Both parallel wall faces were translated together to preserve detected wall thickness. Unreferenced wall regions remain at their original detected positions. Re-check every affected edge and re-review junction/opening candidates before export."
  ];
  state.dimensionGraphAdjustmentUndo = {
    geometryBefore,
    previousJunctionCandidates,
    previousOpeningCandidates,
    previousWarnings,
    appliedSignature: dimensionGeometrySignature()
  };

  state.geometry.selectedId = null;
  renderGeometryControls();
  renderJunctionReview();
  renderOpeningReview();
  if (state.previewUrl) drawDetections(state.previewUrl, state.detections, state.result.image);
  showNotice(
    "Dimension network applied",
    "Moved " + plan.referencedWallCount + " referenced wall region(s) to their solved positions while preserving wall thickness. " +
    plan.unreferencedWallCount + " unreferenced wall region(s) remain at their detected positions. All junction and opening candidates were cleared because the wall geometry changed. Review the draft before exporting."
  );
  renderDimensionNetworkResult(state.dimensionGraphResult);
}

function renderSavedDimensionNetworkAdjustmentUndo() {
  const box = $("#dimensionNetworkResult");
  box.replaceChildren();
  box.classList.remove("hidden");
  box.dataset.status = "applied";
  const heading = document.createElement("strong");
  heading.textContent = "Saved dimension-network adjustment";
  const detail = document.createElement("p");
  detail.textContent = "This project contains a reversible wall-position adjustment. Its previous wall-face coordinates and review candidates were saved with the project.";
  const panel = document.createElement("div");
  panel.id = "dimensionNetworkGeometryActions";
  panel.className = "dimension-network-geometry-actions";
  const status = document.createElement("p");
  status.id = "dimensionNetworkGeometryStatus";
  status.textContent = "Checking whether the saved adjustment can be undone…";
  const applyButton = document.createElement("button");
  applyButton.id = "applyDimensionNetwork";
  applyButton.type = "button";
  applyButton.className = "toolbar-button";
  applyButton.textContent = "Apply solved coordinates to wall draft";
  applyButton.disabled = true;
  const undoButton = document.createElement("button");
  undoButton.id = "undoDimensionNetwork";
  undoButton.type = "button";
  undoButton.className = "toolbar-button";
  undoButton.textContent = "Undo dimension-network adjustment";
  undoButton.addEventListener("click", undoDimensionNetworkAdjustment);
  panel.append(status, applyButton, undoButton);
  box.append(heading, detail, panel);
  updateDimensionNetworkGeometryActions();
}

function undoDimensionNetworkAdjustment() {
  const snapshot = state.dimensionGraphAdjustmentUndo;
  if (!snapshot) return;
  if (snapshot.appliedSignature !== dimensionGeometrySignature()) {
    showNotice(
      "Undo no longer available",
      "Wall geometry has changed since the network adjustment. The current work was left untouched; use the saved project or manually restore the prior positions."
    );
    updateDimensionNetworkGeometryActions();
    return;
  }

  const before = new Map(snapshot.geometryBefore.map((item) => [item.id, item]));
  state.geometry.segments = state.geometry.segments.map((segment) => {
    const previous = before.get(segment.id);
    return previous ? {
      ...segment,
      start_px: { ...previous.start_px },
      end_px: { ...previous.end_px }
    } : segment;
  });
  state.reconstruction.junction_candidates = snapshot.previousJunctionCandidates;
  state.reconstruction.opening_candidates = snapshot.previousOpeningCandidates;
  state.reconstruction.warnings = snapshot.previousWarnings;
  syncReconstructionSegmentCopies();
  state.dimensionGraphAdjustmentUndo = null;
  renderGeometryControls();
  renderJunctionReview();
  renderOpeningReview();
  if (state.previewUrl) drawDetections(state.previewUrl, state.detections, state.result.image);
  showNotice("Dimension adjustment undone", "The previous wall-face positions and review candidates were restored.");
  if (state.dimensionGraphResult) {
    renderDimensionNetworkResult(state.dimensionGraphResult);
  } else {
    const box = $("#dimensionNetworkResult");
    box.replaceChildren();
    box.classList.add("hidden");
    box.removeAttribute("data-status");
  }
}

function renderDimensionNetworkResult(result) {
  const box = $("#dimensionNetworkResult");
  box.replaceChildren();
  box.classList.remove("hidden");
  box.dataset.status = result.status;
  const headings = {
    consistent: "Verified dimension network is internally consistent",
    contradiction: "Conflicting measurements detected",
    needs_review: "Network is incomplete or needs review"
  };
  const heading = document.createElement("strong");
  heading.textContent = headings[result.status] || "Dimension network result";
  box.append(heading);

  ["x", "y"].forEach((axis) => {
    const data = result.axes?.[axis];
    if (!data) return;
    const section = document.createElement("section");
    section.className = "dimension-network-axis";
    const title = document.createElement("h4");
    title.textContent = axis.toUpperCase() + " axis";
    section.append(title);
    const coordinates = Object.entries(data.coordinates_mm_relative || {});
    const coordinateLine = document.createElement("p");
    coordinateLine.textContent = coordinates.length
      ? "Relative coordinates: " + coordinates.map(([node, value]) => node + " = " + value + " mm").join(" · ")
      : "No verified relative coordinates are available.";
    section.append(coordinateLine);
    const components = (data.components || []).map((component) =>
      component.id + ": " + component.nodes.join(", ")
    );
    const componentLine = document.createElement("p");
    componentLine.textContent = "Connected groups: " + (components.join(" · ") || "none");
    section.append(componentLine);
    if (data.underconstrained) {
      const note = document.createElement("p");
      note.textContent = "This axis has disconnected or unmeasured points. Their relative positions are unknown.";
      section.append(note);
    }
    box.append(section);
  });

  (result.conflicts || []).forEach((conflict) => {
    const line = document.createElement("p");
    line.className = "dimension-network-conflict";
    line.textContent = "Conflict at " + conflict.constraint_id + ": loop residual " +
      conflict.residual_mm + " mm (absolute " + conflict.absolute_residual_mm + " mm).";
    box.append(line);
  });

  const proposals = (result.proposals || []).filter((item) => item.available);
  if (proposals.length) {
    const proposalHeading = document.createElement("strong");
    proposalHeading.textContent = "Missing-span proposals (not verified)";
    box.append(proposalHeading);
    proposals.forEach((item) => {
      const row = document.createElement("div");
      row.className = "dimension-proposal-row";
      const line = document.createElement("p");
      const evidence = (item.supporting_constraint_ids || []).length
        ? " Supported by verified measurements: " + item.supporting_constraint_ids.join(", ") + "."
        : "";
      line.textContent = item.constraint_id + ": " + item.start_node + " → " +
        item.end_node + " = " + item.candidate_value_mm + " mm." + evidence +
        " Check the original drawing before entering and verifying this value.";
      const fill = document.createElement("button");
      fill.type = "button";
      fill.className = "toolbar-button use-dimension-proposal";
      fill.textContent = "Fill candidate";
      fill.addEventListener("click", () => {
        const target = [...document.querySelectorAll(".dimension-constraint-row")]
          .find((candidate) => candidate.querySelector(".constraint-id")?.value === item.constraint_id);
        if (!target) return;
        const valueInput = target.querySelector(".constraint-value");
        const verifiedInput = target.querySelector(".constraint-verified");
        valueInput.value = item.candidate_value_mm;
        verifiedInput.checked = false;
        valueInput.focus();
        fill.textContent = "Candidate filled";
        fill.disabled = true;
      });
      row.append(line, fill);
      box.append(row);
    });
  }
  const unresolved = (result.unresolved_constraint_ids || []).length;
  const warning = document.createElement("p");
  warning.textContent = unresolved
    ? unresolved + " constraint(s) are unresolved or not verified. They were not used to position points."
    : "Only the measurements marked Verified were used. Coordinates are relative to each connected group, not placed on the drawing.";
  warning.textContent = state.dimensionGraphAdjustmentUndo
    ? "The consistent verified network has been applied to the referenced wall draft. Re-check the translated geometry before export."
    : unresolved
      ? unresolved + " constraint(s) are unresolved or not verified. They were not used to position points."
      : "Only the measurements marked Verified were used. Coordinates are relative to each connected group and have not been placed on the drawing yet.";
  box.append(warning);

  const actionPanel = document.createElement("div");
  actionPanel.id = "dimensionNetworkGeometryActions";
  actionPanel.className = "dimension-network-geometry-actions";
  const actionStatus = document.createElement("p");
  actionStatus.id = "dimensionNetworkGeometryStatus";
  actionStatus.textContent = "Checking whether the solved network can be applied to the wall draft…";
  const applyButton = document.createElement("button");
  applyButton.id = "applyDimensionNetwork";
  applyButton.type = "button";
  applyButton.className = "toolbar-button";
  applyButton.textContent = "Apply solved coordinates to wall draft";
  applyButton.disabled = true;
  applyButton.addEventListener("click", applyDimensionNetworkToWallDraft);
  const undoButton = document.createElement("button");
  undoButton.id = "undoDimensionNetwork";
  undoButton.type = "button";
  undoButton.className = "toolbar-button hidden";
  undoButton.textContent = "Undo dimension-network adjustment";
  undoButton.addEventListener("click", undoDimensionNetworkAdjustment);
  actionPanel.append(actionStatus, applyButton, undoButton);
  box.append(actionPanel);
  updateDimensionNetworkGeometryActions();
}

async function solveDimensionNetwork() {
  const graph = collectDimensionGraphForm();
  const box = $("#dimensionNetworkResult");
  box.classList.remove("hidden");
  box.removeAttribute("data-status");
  box.textContent = "Solving verified dimension constraints…";
  if (!graph.constraints.length) {
    box.dataset.status = "unresolved";
    box.textContent = "Add at least one dimension constraint first.";
    return;
  }
  const ids = new Set();
  for (const item of graph.constraints) {
    if (!item.id || !item.start_node || !item.end_node) {
      box.dataset.status = "unresolved";
      box.textContent = "Each measurement needs a reference ID, a From point and a To point.";
      return;
    }
    if (item.start_node === item.end_node) {
      box.dataset.status = "unresolved";
      box.textContent = "A measurement must connect two different point IDs.";
      return;
    }
    if (ids.has(item.id)) {
      box.dataset.status = "unresolved";
      box.textContent = "Measurement reference IDs must be unique.";
      return;
    }
    ids.add(item.id);
    if (item.verified && (item.value_mm === null || Number(item.value_mm) <= 0)) {
      box.dataset.status = "unresolved";
      box.textContent = "A measurement can be marked Verified only when it has a positive length.";
      return;
    }
    if (item.value_mm !== null && (!Number.isFinite(Number(item.value_mm)) ||
        Number(item.value_mm) <= 0 || Number(item.value_mm) > 1_000_000_000 ||
        !hasAtMostDecimalPlaces(Number(item.value_mm), 9))) {
      box.dataset.status = "unresolved";
      box.textContent = "Enter a positive length up to 1,000,000,000 mm with at most nine decimal places, or leave it blank for an unknown span.";
      return;
    }
  }
  if (graph.nodes.length > 1000 || new Set(graph.nodes).size !== graph.nodes.length) {
    box.dataset.status = "unresolved";
    box.textContent = "Point IDs must be unique and the list is limited to 1,000 points.";
    return;
  }
  if (graph.nodes.some((node) => node.length > 80)) {
    box.dataset.status = "unresolved";
    box.textContent = "Each point ID must be 80 characters or fewer.";
    return;
  }
  if (typeof graph.tolerance_mm !== "number" || !Number.isFinite(graph.tolerance_mm) ||
      graph.tolerance_mm < 0 || graph.tolerance_mm > 1_000_000 ||
      !hasAtMostDecimalPlaces(graph.tolerance_mm, 6)) {
    box.dataset.status = "unresolved";
    box.textContent = "Enter a tolerance from 0 to 1,000,000 mm with at most six decimal places.";
    return;
  }
  const graphPayload = JSON.stringify(graph);
  const geometrySignatureAtSolve = dimensionGeometrySignature();
  state.dimensionGraph = graph;
  state.dimensionGraphResult = null;
  state.dimensionGraphSolvedGeometrySignature = null;
  try {
    const response = await fetch("/api/solve-dimension-constraints", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: graphPayload
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = Array.isArray(result.detail)
        ? result.detail.map((item) => item.msg).join("; ")
        : result.detail || "The dimension network could not be solved.";
      throw new Error(detail);
    }
    if (geometrySignatureAtSolve !== dimensionGeometrySignature() ||
        graphPayload !== JSON.stringify(collectDimensionGraphForm())) {
      throw new Error("The wall draft or dimension network changed while solving. Solve again before applying coordinates.");
    }
    state.dimensionGraphResult = result;
    state.dimensionGraphSolvedGeometrySignature = geometrySignatureAtSolve;
    renderDimensionNetworkResult(result);
  } catch (error) {
    box.dataset.status = "unresolved";
    box.textContent = "Could not solve the dimension network: " + (error.message || "API unavailable");
  }
}

$("#addDimensionConstraint").addEventListener("click", () => {
  const count = $("#dimensionConstraintRows").querySelectorAll(".dimension-constraint-row").length;
  addDimensionConstraintRow({});
  renumberDimensionConstraintRows();
});
$("#dimensionConstraintRows").addEventListener("click", (event) => {
  const button = event.target.closest(".remove-dimension-constraint");
  if (!button || button.disabled) return;
  button.closest(".dimension-constraint-row").remove();
  renumberDimensionConstraintRows();
});
$("#dimensionGraphNodes").addEventListener("input", updateDimensionNetworkGeometryActions);
$("#dimensionGraphTolerance").addEventListener("input", updateDimensionNetworkGeometryActions);
$("#dimensionConstraintRows").addEventListener("input", updateDimensionNetworkGeometryActions);
$("#dimensionConstraintRows").addEventListener("change", updateDimensionNetworkGeometryActions);
$("#dimensionConstraintRows").addEventListener("click", updateDimensionNetworkGeometryActions);
$("#addDimensionConstraint").addEventListener("click", updateDimensionNetworkGeometryActions);
$("#importReviewedDimensions").addEventListener("click", importReviewedDimensionsToGraph);
$("#solveDimensionNetwork").addEventListener("click", solveDimensionNetwork);
restoreDimensionGraphForm(state.dimensionGraph);

function renumberChainRows() {
  const rows = [...$("#chainSegments").querySelectorAll(".chain-segment-row")];
  rows.forEach((row, index) => {
    const label = row.querySelector(".chain-value-label");
    label.childNodes[0].textContent = "Segment " + (index + 1) + " ";
    const remove = row.querySelector(".remove-segment");
    remove.disabled = rows.length === 1;
    remove.setAttribute("aria-label", "Remove segment " + (index + 1));
  });
}

function addChainSegment() {
  const row = document.createElement("div");
  row.className = "chain-segment-row";
  const valueLabel = document.createElement("label");
  valueLabel.className = "chain-value-label";
  valueLabel.append(document.createTextNode("Segment "));
  const value = document.createElement("input");
  value.className = "segment-value";
  value.type = "number";
  value.min = "0";
  value.step = "any";
  value.inputMode = "decimal";
  value.placeholder = "Enter value";
  valueLabel.append(value);

  const verifyLabel = document.createElement("label");
  verifyLabel.className = "chain-verify-label";
  const verified = document.createElement("input");
  verified.className = "segment-verified";
  verified.type = "checkbox";
  verifyLabel.append(verified, document.createTextNode(" Verified"));

  const remove = document.createElement("button");
  remove.className = "remove-segment toolbar-button";
  remove.type = "button";
  remove.textContent = "×";
  row.append(valueLabel, verifyLabel, remove);
  $("#chainSegments").append(row);
  renumberChainRows();
  value.focus();
}

function renderChainResult(result) {
  const box = $("#chainResult");
  box.replaceChildren();
  box.dataset.status = result.status;
  box.classList.remove("hidden");
  const titles = {
    matches: "Chain matches within the specified tolerance",
    mismatch: "Verified dimensions do not add up",
    needs_review: "Review is still required",
    unresolved: "The chain is incomplete"
  };
  const heading = document.createElement("strong");
  heading.textContent = titles[result.status] || "Dimension-chain result";
  box.append(heading);

  [
    ["Segment total", result.segment_total],
    ["Overall value", result.overall_value],
    ["Difference", result.difference],
    ["Tolerance", result.tolerance]
  ].forEach(([label, value]) => {
    const line = document.createElement("p");
    line.textContent = label + ": " + (value === null ? "—" : value) + " " + result.unit;
    box.append(line);
  });

  if (result.unresolved_indices.length) {
    const line = document.createElement("p");
    line.textContent = "Missing segments: " + result.unresolved_indices.map((index) => index + 1).join(", ");
    box.append(line);
  }
  if (result.candidate_available && result.candidate_index !== null) {
    const proposal = document.createElement("div");
    proposal.className = "chain-candidate";
    const explanation = document.createElement("p");
    explanation.textContent = "Calculated candidate for Segment " + (result.candidate_index + 1) +
      ": " + result.candidate_value + " " + result.unit +
      ". This is arithmetic only; it is not independently verified.";
    const apply = document.createElement("button");
    apply.className = "toolbar-button";
    apply.type = "button";
    apply.textContent = "Use candidate in Segment " + (result.candidate_index + 1);
    apply.addEventListener("click", () => {
      const row = $("#chainSegments").querySelectorAll(".chain-segment-row")[result.candidate_index];
      if (!row) return;
      row.querySelector(".segment-value").value = result.candidate_value;
      row.querySelector(".segment-verified").checked = false;
      row.querySelector(".segment-value").focus();
      apply.disabled = true;
      apply.textContent = "Added — verify this value manually";
    });
    proposal.append(explanation, apply);
    box.append(proposal);
  } else if (result.candidate_reason && result.unresolved_indices.length) {
    const line = document.createElement("p");
    line.textContent = "Cannot calculate a candidate: " + result.candidate_reason;
    box.append(line);
  }
  if (result.overall_unresolved) {
    const line = document.createElement("p");
    line.textContent = "Overall dimension is missing.";
    box.append(line);
  }
  if (result.unverified_indices.length || !result.overall_verified) {
    const line = document.createElement("p");
    const segments = result.unverified_indices.map((index) => index + 1);
    line.textContent = "Unverified: " + (segments.length ? "segments " + segments.join(", ") : "") +
      (!result.overall_verified ? (segments.length ? "; " : "") + "overall dimension" : "");
    box.append(line);
  }
}

async function checkDimensionChain() {
  const rows = [...$("#chainSegments").querySelectorAll(".chain-segment-row")];
  const payload = {
    segment_values: rows.map((row) => row.querySelector(".segment-value").value.trim() || null),
    segment_verified: rows.map((row) => row.querySelector(".segment-verified").checked),
    overall_value: $("#overallValue").value.trim() || null,
    overall_verified: $("#overallVerified").checked,
    unit: $("#chainUnit").value,
    tolerance: $("#chainTolerance").value.trim() || "0"
  };
  const box = $("#chainResult");
  box.classList.remove("hidden");
  box.removeAttribute("data-status");
  box.textContent = "Checking the supplied values…";
  try {
    const response = await fetch("/api/validate-dimension-chain", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = Array.isArray(result.detail)
        ? result.detail.map((item) => item.msg).join("; ")
        : result.detail || "The dimension chain could not be checked.";
      throw new Error(detail);
    }
    renderChainResult(result);
  } catch (error) {
    box.dataset.status = "unresolved";
    box.textContent = "Could not check the dimension chain: " + (error.message || "API unavailable");
  }
}

$("#addSegment").addEventListener("click", addChainSegment);
$("#chainSegments").addEventListener("click", (event) => {
  const button = event.target.closest(".remove-segment");
  if (!button || button.disabled) return;
  button.closest(".chain-segment-row").remove();
  renumberChainRows();
});
$("#checkChain").addEventListener("click", checkDimensionChain);
renumberChainRows();

document.addEventListener("keydown", (event) => {
  if (event.repeat) return;
  const command = (event.ctrlKey || event.metaKey) && !event.altKey;
  const target = event.target;
  const active = document.activeElement;
  const isTextEntry = (element) => Boolean(element instanceof Element && (
    element.matches("input, textarea, select, [role='textbox'], [contenteditable='true']") ||
    element.isContentEditable ||
    element.closest("[contenteditable='true'], [role='textbox']")
  ));
  const typing = isTextEntry(target) || isTextEntry(active);
  if (command && !typing && event.key.toLowerCase() === "o") {
    event.preventDefault();
    if (event.shiftKey) $("#openProject").click();
    else $("#fileInput").click();
    return;
  }
  if (command && !typing && event.key.toLowerCase() === "s") {
    event.preventDefault();
    if (!$("#saveProject").disabled) $("#saveProject").click();
    return;
  }
  if (command && !typing && event.key === "Enter" && !$("#analyzeButton").disabled) {
    event.preventDefault();
    workflowNavigationStage = null;
    analyse();
    return;
  }
  if (event.key === "Escape" && !typing && state.file) resetWorkspace();
});

$("#fileInput").addEventListener("change", (event) => {
  workflowNavigationStage = null;
  setFile(event.target.files[0]);
});
$("#analyzeButton").addEventListener("click", () => {
  workflowNavigationStage = null;
  analyse();
});

$("#removeFile").addEventListener("click", () => {
  resetWorkspace();
  showNotice("Awaiting a drawing", "Once analysed, candidate regions will be listed here. Detector confidence is not OCR confidence.");
});
const dropzone = $("#dropzone");
dropzone.addEventListener("keydown", (event) => {
  if (dropzone.getAttribute("aria-disabled") === "true") return;
  if (event.key === "Enter" || event.key === " ") {
    event.preventDefault();
    $("#fileInput").click();
  }
});
["dragenter", "dragover"].forEach((name) => dropzone.addEventListener(name, (event) => {
  event.preventDefault(); dropzone.classList.add("dragover");
}));
["dragleave", "drop"].forEach((name) => dropzone.addEventListener(name, (event) => {
  event.preventDefault(); dropzone.classList.remove("dragover");
}));
dropzone.addEventListener("drop", (event) => {
  workflowNavigationStage = null;
  setFile(event.dataTransfer.files[0]);
});
if (PREVIEW_MODE) {
  $("#apiStatus").hidden = true;
  $("#apiDot").hidden = true;
  $(".top-meta .divider")?.setAttribute("hidden", "");
  $(".local-dot").classList.add("preview-mode");
} else {
  fetch("/api/health").then((r) => r.json()).then((health) => {
    const meta = $(".top-meta");
    if (health.status === "ok") {
      $("#apiStatus").textContent = (health.detector_weights_present ? "Detector ready" : "Detector missing") + " · " + (health.ocr_available ? "OCR ready" : "OCR runtime missing") + " · " + (health.dimension_association_available ? "dimension matching ready" : "dimension matching unavailable");
      if (!health.detector_weights_present) showNotice("Detector model missing", "The UI and API are available, but yolo_floorplan.pt must be present in the repository root before analysis can run.");
    } else {
      meta.classList.add("api-error");
      $("#apiStatus").textContent = "API not ready";
    }
  }).catch(() => {
    $(".top-meta").classList.add("api-error");
    $("#apiStatus").textContent = "API unavailable";
    showNotice("API unavailable", "Start the local Planline API to enable drawing analysis.");
  });
}

$("#drawingDatasetSelect").addEventListener("change", updateDatasetCaptureButtons);
$("#drawingSourceId").addEventListener("input", updateDatasetCaptureButtons);
$("#drawingWriterId").addEventListener("input", updateDatasetCaptureButtons);
state.ocrCapabilitiesPromise = loadOcrCapabilities();
state.dwgCapabilitiesPromise = loadDwgCapability();


/* Installed-app dashboard handoff uses its isolated local-app IndexedDB origin. */
const projectOpenRequested = new URLSearchParams(window.location.search).get("openProject") === "1";
if (projectOpenRequested && PREVIEW_MODE) {
  showNotice(
    "Open a saved project",
    "Select Open project… in the sidebar to choose your .planline project file. The static preview keeps file contents on this Drawing page."
  );
  $("#openProject").focus({ preventScroll: true });
}
const projectHandoffId = new URLSearchParams(window.location.search).get("handoff");
if (projectHandoffId && window.PlanlineRecentProjects?.takeQueuedFile) {
  // Reserve ownership before the IndexedDB read. A direct file selection made
  // while this read is pending increments the generation and wins.
  const handoffRequestId = ++projectOpenGeneration;
  window.PlanlineRecentProjects.takeQueuedFile(projectHandoffId).then(async (file) => {
    if (handoffRequestId !== projectOpenGeneration) return;
    if (!file) {
      showNotice("Selected project is unavailable", "The dashboard handoff could not be found. Return to Projects and open the file again.");
      return;
    }
    const opened = await openProjectFile(file, handoffRequestId, true);
    if (!opened || handoffRequestId !== projectOpenGeneration) return;

    // Acknowledge only after the project has parsed, validated and finished
    // restoring. A failed open remains retryable from the handoff URL.
    await window.PlanlineRecentProjects.ackQueuedFile?.(projectHandoffId);
    const cleanUrl = new URL(window.location.href);
    cleanUrl.searchParams.delete("handoff");
    window.history.replaceState({}, "", cleanUrl.pathname + cleanUrl.search + cleanUrl.hash);
  }).catch((error) => {
    if (handoffRequestId === projectOpenGeneration) {
      showNotice("Could not open selected project", error.message || "The selected project could not be restored.");
    }
  });
}