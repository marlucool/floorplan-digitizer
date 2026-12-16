"use strict";
/* Typed Settings controller. Browser runtime remains settings.js. */
const $settings = (selector) => document.querySelector(selector);
function settingsErrorMessage(error, fallback) {
    if (error instanceof Error && error.message)
        return error.message;
    if (typeof error === "string" && error)
        return error;
    return fallback;
}
const CHECK_KEY = "planline-auto-check-updates";
const autoCheck = $settings("#autoCheckUpdates");
try {
    if (autoCheck)
        autoCheck.checked = localStorage.getItem(CHECK_KEY) !== "false";
}
catch { /* Optional preference. */ }
autoCheck?.addEventListener("change", () => {
    try {
        localStorage.setItem(CHECK_KEY, String(autoCheck.checked));
    }
    catch { /* Optional preference. */ }
});
const appearance = $settings("#appearancePreference");
const themeToggle = $settings("#themeToggle");
function syncAppearancePreference() {
    if (appearance)
        appearance.value = document.documentElement.dataset.theme === "light" ? "light" : "dark";
}
syncAppearancePreference();
appearance?.addEventListener("change", () => {
    const requested = appearance.value;
    if (document.documentElement.dataset.theme !== requested)
        themeToggle?.click();
});
new MutationObserver(syncAppearancePreference).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
function setUpdateState(kind, title, message) {
    const indicator = $settings(".update-indicator");
    const updateTitle = $settings("#updateTitle");
    const updateMessage = $settings("#updateMessage");
    if (indicator) {
        indicator.textContent = title;
        indicator.dataset.state = kind;
    }
    if (updateTitle)
        updateTitle.textContent = title;
    if (updateMessage)
        updateMessage.textContent = message;
}
function showReleaseNotes(text) {
    const wrap = $settings("#releaseNotesWrap");
    const notes = $settings("#releaseNotes");
    if (!text.trim()) {
        wrap?.classList.add("hidden");
        if (notes)
            notes.textContent = "";
        return;
    }
    if (notes)
        notes.textContent = text;
    wrap?.classList.remove("hidden");
}
async function checkUpdates() {
    const button = $settings("#checkUpdates");
    if (!button)
        return;
    button.disabled = true;
    button.textContent = "Checking GitHub…";
    setUpdateState("checking", "Checking for updates", "Contacting the Planline GitHub Releases API…");
    const installButton = $settings("#installUpdate");
    const releaseLink = $settings("#viewRelease");
    if (installButton)
        installButton.hidden = true;
    releaseLink?.classList.add("hidden");
    try {
        const response = await fetch("/api/updates/check", { cache: "no-store" });
        const result = await response.json().catch(() => ({}));
        if (!response.ok)
            throw new Error(result.detail || "GitHub could not be checked.");
        const version = $settings("#currentVersion");
        if (version)
            version.textContent = result.current_version ? "v" + result.current_version : "Unknown";
        if (releaseLink) {
            const releaseUrl = typeof result.release_url === "string" ? result.release_url : "";
            releaseLink.href = /^https:\/\//i.test(releaseUrl)
                ? releaseUrl
                : "https://github.com/marlucool/floorplan-digitizer/releases";
            releaseLink.classList.remove("hidden");
        }
        showReleaseNotes(result.release_notes || "");
        const message = result.message || "GitHub did not provide an update status.";
        if (result.status === "update_available" && result.install_available) {
            const size = result.installer_size ? " Installer size: " + (result.installer_size / (1024 * 1024)).toFixed(1) + " MB." : "";
            setUpdateState("available", "Update available · v" + (result.latest_version || "unknown"), message + size);
            if (installButton) {
                installButton.hidden = false;
                installButton.disabled = false;
            }
        }
        else if (result.status === "update_available") {
            setUpdateState("warning", "Release found · installer unavailable", message);
        }
        else if (result.status === "no_release") {
            setUpdateState("neutral", "No release published yet", message);
            showReleaseNotes("");
        }
        else {
            setUpdateState("current", "You're up to date · v" + (result.current_version || "unknown"), message);
        }
    }
    catch (error) {
        setUpdateState("error", "Update check failed", settingsErrorMessage(error, "GitHub could not be reached."));
        showReleaseNotes("");
    }
    finally {
        button.disabled = false;
        button.textContent = "Check for updates";
    }
}
$settings("#checkUpdates")?.addEventListener("click", checkUpdates);
$settings("#installUpdate")?.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    button.textContent = "Downloading and verifying…";
    setUpdateState("checking", "Preparing update", "Downloading the release installer and validating its SHA-256 checksum…");
    try {
        const response = await fetch("/api/updates/install", { method: "POST" });
        const result = await response.json().catch(() => ({}));
        if (!response.ok)
            throw new Error(result.detail || "The update could not be prepared.");
        setUpdateState("available", "Installing v" + (result.version || "unknown"), result.message || "Planline is preparing to close.");
        button.textContent = "Closing Planline…";
        window.setTimeout(async () => {
            try {
                if (window.pywebview?.api?.close_window)
                    await window.pywebview.api.close_window();
                else
                    window.close();
            }
            catch {
                window.close();
            }
        }, 900);
    }
    catch (error) {
        button.disabled = false;
        button.textContent = "Download and install update →";
        setUpdateState("error", "Update failed", settingsErrorMessage(error, "The update could not be installed."));
    }
});
async function loadCurrentVersion() {
    const version = $settings("#currentVersion");
    const runtime = $settings("#settingsRuntimeStatus");
    try {
        const response = await fetch("/api/health", { cache: "no-store" });
        if (!response.ok)
            throw new Error("Local API returned HTTP " + response.status);
        const health = await response.json();
        if (version)
            version.textContent = health.version ? "v" + health.version : "Unknown";
        if (runtime) {
            const state = health.status === "ok" ? "Online" : "Needs attention";
            runtime.textContent = [state, health.detector_weights_present ? "detector ready" : "detector unavailable", health.ocr_available ? "OCR ready" : "OCR unavailable"].join(" · ");
            runtime.dataset.state = health.status === "ok" && health.detector_weights_present ? "ok" : "warning";
        }
    }
    catch {
        if (version)
            version.textContent = "Unavailable";
        if (runtime) {
            runtime.textContent = "Local API unavailable";
            runtime.dataset.state = "error";
        }
    }
}
if (window.PLANLINE_PREVIEW === true) {
    const topMeta = $settings(".top-meta");
    if (topMeta)
        topMeta.hidden = true;
    const version = $settings("#currentVersion");
    if (version)
        version.hidden = true;
    const runtime = $settings("#settingsRuntimeStatus");
    const runtimePreference = runtime?.closest(".settings-runtime-preference");
    if (runtimePreference instanceof HTMLElement)
        runtimePreference.hidden = true;
    const updateStatus = $settings("#updateStatus");
    if (updateStatus)
        updateStatus.hidden = true;
    const indicator = $settings(".update-indicator");
    if (indicator)
        indicator.hidden = true;
    const aboutCopy = $settings("#applicationSettings .settings-copy");
    if (aboutCopy)
        aboutCopy.textContent = "Planline is a desktop-first workspace for reviewing floor plans and preparing 2D geometry.";
    const checkButton = $settings("#checkUpdates");
    if (checkButton)
        checkButton.disabled = true;
    const installButton = $settings("#installUpdate");
    if (installButton)
        installButton.hidden = true;
}
else {
    void loadCurrentVersion();
    if (autoCheck?.checked)
        void checkUpdates();
    else
        setUpdateState("neutral", "Automatic check is off", "Use Check for updates to look for the latest stable release.");
}
