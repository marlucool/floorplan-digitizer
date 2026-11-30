const $ = (selector) => document.querySelector(selector);
const CHECK_KEY = "planline-auto-check-updates";

const autoCheck = $("#autoCheckUpdates");
try { autoCheck.checked = localStorage.getItem(CHECK_KEY) !== "false"; } catch (_) {}
autoCheck.addEventListener("change", () => {
  try { localStorage.setItem(CHECK_KEY, String(autoCheck.checked)); } catch (_) {}
});

const appearance = $("#appearancePreference");
const themeToggle = $("#themeToggle");
function syncAppearancePreference() {
  if (appearance) appearance.value = document.documentElement.dataset.theme === "light" ? "light" : "dark";
}
syncAppearancePreference();
appearance?.addEventListener("change", () => {
  const requested = appearance.value;
  if (document.documentElement.dataset.theme !== requested) themeToggle?.click();
});
new MutationObserver(syncAppearancePreference).observe(document.documentElement, {
  attributes: true,
  attributeFilter: ["data-theme"]
});

let latest = null;
function setUpdateState(kind, title, message) {
  $("#updateIndicator").textContent = title;
  $("#updateIndicator").dataset.state = kind;
  $("#updateTitle").textContent = title;
  $("#updateMessage").textContent = message;
}
function showReleaseNotes(text) {
  const wrap = $("#releaseNotesWrap");
  if (!text || !text.trim()) {
    wrap.classList.add("hidden");
    $("#releaseNotes").textContent = "";
    return;
  }
  $("#releaseNotes").textContent = text;
  wrap.classList.remove("hidden");
}

async function checkUpdates() {
  const button = $("#checkUpdates");
  button.disabled = true;
  button.textContent = "Checking GitHub…";
  setUpdateState("checking", "Checking for updates", "Contacting the Planline GitHub Releases API…");
  $("#installUpdate").hidden = true;
  $("#viewRelease").classList.add("hidden");
  try {
    const response = await fetch("/api/updates/check", { cache: "no-store" });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.detail || "GitHub could not be checked.");
    latest = result;
    $("#currentVersion").textContent = "v" + result.current_version;
    $("#viewRelease").href = result.release_url || "https://github.com/marlucool/floorplan-digitizer/releases";
    $("#viewRelease").classList.remove("hidden");
    showReleaseNotes(result.release_notes || "");
    if (result.status === "update_available" && result.install_available) {
      setUpdateState("available", "Update available · v" + result.latest_version,
        result.message + (result.installer_size ? " Installer size: " + (result.installer_size / (1024 * 1024)).toFixed(1) + " MB." : ""));
      $("#installUpdate").hidden = false;
      $("#installUpdate").disabled = false;
    } else if (result.status === "update_available") {
      setUpdateState("warning", "Release found · installer unavailable", result.message);
    } else if (result.status === "no_release") {
      setUpdateState("neutral", "No release published yet", result.message);
      showReleaseNotes("");
    } else {
      setUpdateState("current", "You're up to date · v" + result.current_version, result.message);
    }
  } catch (error) {
    setUpdateState("error", "Update check failed", error.message || "GitHub could not be reached.");
    showReleaseNotes("");
  } finally {
    button.disabled = false;
    button.textContent = "Check for updates";
  }
}

$("#checkUpdates").addEventListener("click", checkUpdates);
$("#installUpdate").addEventListener("click", async () => {
  const button = $("#installUpdate");
  button.disabled = true;
  button.textContent = "Downloading and verifying…";
  setUpdateState("checking", "Preparing update", "Downloading the release installer and validating its SHA-256 checksum…");
  try {
    const response = await fetch("/api/updates/install", { method: "POST" });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.detail || "The update could not be prepared.");
    setUpdateState("available", "Installing v" + result.version, result.message);
    button.textContent = "Closing Planline…";
    window.setTimeout(async () => {
      try {
        if (window.pywebview?.api?.close_window) await window.pywebview.api.close_window();
        else window.close();
      } catch (_) { window.close(); }
    }, 900);
  } catch (error) {
    button.disabled = false;
    button.textContent = "Download and install update →";
    setUpdateState("error", "Update failed", error.message || "The update could not be installed.");
  }
});

async function loadCurrentVersion() {
  const version = $("#currentVersion");
  const runtime = $("#settingsRuntimeStatus");
  try {
    const response = await fetch("/api/health", { cache: "no-store" });
    if (!response.ok) throw new Error("Local API returned HTTP " + response.status);
    const health = await response.json();
    version.textContent = health.version ? "v" + health.version : "Unknown";
    if (runtime) {
      const state = health.status === "ok" ? "Online" : "Needs attention";
      const parts = [state, health.detector_weights_present ? "detector ready" : "detector unavailable", health.ocr_available ? "OCR ready" : "OCR unavailable"];
      runtime.textContent = parts.join(" · ");
      runtime.dataset.state = health.status === "ok" && health.detector_weights_present ? "ok" : "warning";
    }
  } catch (error) {
    version.textContent = "Unavailable";
    if (runtime) {
      runtime.textContent = "Local API unavailable";
      runtime.dataset.state = "error";
    }
  }
}

if (window.PLANLINE_PREVIEW === true) {
  const topMeta = $(".top-meta");
  if (topMeta) topMeta.hidden = true;
  $("#currentVersion").hidden = true;
  const runtimeStatus = $("#settingsRuntimeStatus");
  if (runtimeStatus) runtimeStatus.closest(".settings-runtime-preference").hidden = true;
  $("#updateStatus").hidden = true;
  $("#updateIndicator").hidden = true;
  const aboutCopy = $("#applicationSettings .settings-copy");
  if (aboutCopy) aboutCopy.textContent = "Planline is a desktop-first workspace for reviewing floor plans and preparing 2D geometry.";
  $("#checkUpdates").disabled = true;
  $("#installUpdate").hidden = true;
} else {
  // Version and runtime information are independent of the optional release check.
  loadCurrentVersion();
  if (autoCheck.checked) {
    checkUpdates();
  } else {
    setUpdateState(
      "neutral",
      "Automatic check is off",
      "Use Check for updates to look for the latest stable release."
    );
  }
}

/* Keep the Settings section index aligned with the section nearest the top. */
(() => {
  const links = [...document.querySelectorAll(".settings-nav a[href^='#']")];
  if (!links.length) return;
  const sections = links
    .map((link) => document.querySelector(link.getAttribute("href")))
    .filter(Boolean);
  const setCurrent = (section) => {
    for (const link of links) {
      if (link.hash === "#" + section.id) {
        link.setAttribute("aria-current", "location");
      } else {
        link.removeAttribute("aria-current");
      }
    }
  };
  if ("IntersectionObserver" in window) {
    const observer = new IntersectionObserver((entries) => {
      const hashTarget = sections.find((section) => section.id === window.location.hash.slice(1));
      if (hashTarget) {
        const rect = hashTarget.getBoundingClientRect();
        const activeBandTop = window.innerHeight * 0.12;
        const activeBandBottom = window.innerHeight * 0.48;
        if (rect.top <= activeBandBottom && rect.bottom > activeBandTop) {
          setCurrent(hashTarget);
          return;
        }
      }
      const visible = entries
        .filter((entry) => entry.isIntersecting)
        .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
      if (visible[0]) setCurrent(visible[0].target);
    }, { rootMargin: "-12% 0px -72% 0px", threshold: [0, 0.1, 0.4] });
    sections.forEach((section) => observer.observe(section));
  }
  links.forEach((link) => link.addEventListener("click", () => {
    const section = document.querySelector(link.hash);
    if (section) setCurrent(section);
  }));
  window.addEventListener("hashchange", () => {
    const target = sections.find((section) => section.id === window.location.hash.slice(1));
    if (target) setCurrent(target);
  });
  if (sections[0]) setCurrent(sections[0]);
})();
