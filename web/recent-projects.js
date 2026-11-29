/* Metadata-only recent project history. Project contents stay in the user's chosen .planline file. */
(() => {
  const STORAGE_KEY = "planline-recent-projects-v1";
  const MAX_RECENTS = 8;
  function read() {
    try {
      const value = JSON.parse(localStorage.getItem(STORAGE_KEY) || "[]");
      return Array.isArray(value) ? value.filter(item =>
        item && typeof item.fileName === "string" &&
        typeof item.sourceName === "string" &&
        typeof item.openedAt === "string"
      ).slice(0, MAX_RECENTS) : [];
    } catch (_) {
      return [];
    }
  }
  function record(fileName, sourceName) {
    const safeFileName = String(fileName || "").replace(/[\\/\\0-\\x1f]/g, "").slice(0, 120);
    const safeSourceName = String(sourceName || "").replace(/[\\/\\0-\\x1f]/g, "").slice(0, 160);
    if (!safeFileName || !safeSourceName) return;
    const next = [{ fileName: safeFileName, sourceName: safeSourceName, openedAt: new Date().toISOString() },
      ...read().filter(item => item.fileName !== safeFileName)];
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(next.slice(0, MAX_RECENTS))); } catch (_) {
      // Recent history is optional; saving the actual project must still succeed.
    }
    return next.slice(0, MAX_RECENTS);
  }
  function clear() {
    try { localStorage.removeItem(STORAGE_KEY); } catch (_) { /* Ignore unavailable storage. */ }
  }
  window.PlanlineRecentProjects = { read, record, clear };
})();
