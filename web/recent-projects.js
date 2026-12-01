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
  function cleanName(value, limit) {
    return Array.from(String(value || ""))
      .filter(character => character !== "/" && character !== "\\" && character.charCodeAt(0) >= 32)
      .join("")
      .slice(0, limit);
  }
  function record(fileName, sourceName) {
    const safeFileName = cleanName(fileName, 120);
    const safeSourceName = cleanName(sourceName, 160);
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
  function openDatabase() {
    return new Promise((resolve, reject) => {
      if (!("indexedDB" in window)) return reject(new Error("This browser cannot hand the selected project to the drawing workspace."));
      const request = indexedDB.open("planline-project-handoff", 1);
      request.onupgradeneeded = () => request.result.createObjectStore("pending");
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error || new Error("Could not prepare the project handoff."));
    });
  }
  function createHandoffId() {
    if (typeof window.crypto?.randomUUID === "function") return window.crypto.randomUUID();
    return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
  }
  async function queueFile(file) {
    const handoffId = createHandoffId();
    const db = await openDatabase();
    return new Promise((resolve, reject) => {
      const transaction = db.transaction("pending", "readwrite");
      transaction.objectStore("pending").put(file, `project:${handoffId}`);
      transaction.oncomplete = () => {
        db.close();
        resolve(handoffId);
      };
      transaction.onerror = () => { db.close(); reject(transaction.error || new Error("Could not prepare the selected project.")); };
      transaction.onabort = () => { db.close(); reject(transaction.error || new Error("Project handoff was cancelled.")); };
    });
  }
  async function takeQueuedFile(handoffId) {
    if (typeof handoffId !== "string" || !/^[a-z0-9-]{12,80}$/i.test(handoffId)) return null;
    const db = await openDatabase();
    return new Promise((resolve, reject) => {
      const transaction = db.transaction("pending", "readwrite");
      const store = transaction.objectStore("pending");
      const key = `project:${handoffId}`;
      const request = store.get(key);
      let file = null;
      request.onsuccess = () => {
        file = request.result || null;
        store.delete(key);
      };
      transaction.oncomplete = () => {
        db.close();
        resolve(file);
      };
      transaction.onerror = () => { db.close(); reject(transaction.error || new Error("Could not restore the selected project.")); };
      transaction.onabort = () => { db.close(); reject(transaction.error || new Error("Project restore was cancelled.")); };
    });
  }
  window.PlanlineRecentProjects = { read, record, clear, queueFile, takeQueuedFile };
})();
