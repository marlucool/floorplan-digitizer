"use strict";
(() => {
    const STORAGE_KEY = "planline-recent-projects-v1";
    const LEGACY_PREVIEW_HANDOFF_KEY = "planline-preview-project-handoff-v1";
    const PREVIEW_MODE = window.PLANLINE_PREVIEW === true;
    const MAX_RECENTS = 8;
    // Purge file bytes left by older preview builds in this browser tab.
    if (PREVIEW_MODE) {
        try {
            sessionStorage.removeItem(LEGACY_PREVIEW_HANDOFF_KEY);
        }
        catch {
            // Unavailable session storage cannot contain a readable pending handoff.
        }
    }
    function projectStorage() {
        return PREVIEW_MODE ? sessionStorage : localStorage;
    }
    function read() {
        try {
            const value = JSON.parse(projectStorage().getItem(STORAGE_KEY) || "[]");
            return Array.isArray(value)
                ? value.filter((item) => typeof item === "object" && item !== null &&
                    "fileName" in item && typeof item.fileName === "string" &&
                    "sourceName" in item && typeof item.sourceName === "string" &&
                    "openedAt" in item && typeof item.openedAt === "string").slice(0, MAX_RECENTS)
                : [];
        }
        catch {
            return [];
        }
    }
    function cleanName(value, limit) {
        return Array.from(value)
            .filter(character => character !== "/" && character !== "\\" && character.charCodeAt(0) >= 32)
            .join("")
            .slice(0, limit);
    }
    function record(fileName, sourceName) {
        const safeFileName = cleanName(fileName, 120);
        const safeSourceName = cleanName(sourceName, 160);
        if (!safeFileName || !safeSourceName)
            return;
        const next = [
            { fileName: safeFileName, sourceName: safeSourceName, openedAt: new Date().toISOString() },
            ...read().filter(item => item.fileName !== safeFileName)
        ];
        try {
            projectStorage().setItem(STORAGE_KEY, JSON.stringify(next.slice(0, MAX_RECENTS)));
        }
        catch {
            // Recent history is optional; saving the actual project must still succeed.
        }
        return next.slice(0, MAX_RECENTS);
    }
    function clear() {
        try {
            projectStorage().removeItem(STORAGE_KEY);
        }
        catch {
            // Ignore unavailable storage.
        }
    }
    function openDatabase() {
        return new Promise((resolve, reject) => {
            if (!("indexedDB" in window)) {
                reject(new Error("This browser cannot hand the selected project to the drawing workspace."));
                return;
            }
            const request = indexedDB.open("planline-project-handoff", 1);
            request.onupgradeneeded = () => {
                if (!request.result.objectStoreNames.contains("pending")) {
                    request.result.createObjectStore("pending");
                }
            };
            request.onsuccess = () => resolve(request.result);
            request.onerror = () => reject(request.error || new Error("Could not prepare the project handoff."));
        });
    }
    function createHandoffId() {
        if (typeof window.crypto?.randomUUID === "function")
            return window.crypto.randomUUID();
        return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
    }
    async function queueFile(file) {
        if (PREVIEW_MODE) {
            throw new Error("The static preview does not transfer project files between pages. Open Drawing and select the project file there.");
        }
        const handoffId = createHandoffId();
        const db = await openDatabase();
        return new Promise((resolve, reject) => {
            const transaction = db.transaction("pending", "readwrite");
            transaction.objectStore("pending").put(file, `project:${handoffId}`);
            transaction.oncomplete = () => {
                db.close();
                resolve(handoffId);
            };
            transaction.onerror = () => {
                db.close();
                reject(transaction.error || new Error("Could not prepare the selected project."));
            };
            transaction.onabort = () => {
                db.close();
                reject(transaction.error || new Error("Project handoff was cancelled."));
            };
        });
    }
    async function takeQueuedFile(handoffId) {
        if (!/^[a-z0-9-]{12,80}$/i.test(handoffId) || PREVIEW_MODE)
            return null;
        const db = await openDatabase();
        return new Promise((resolve, reject) => {
            const transaction = db.transaction("pending", "readonly");
            const request = transaction.objectStore("pending").get(`project:${handoffId}`);
            let file = null;
            request.onsuccess = () => {
                file = request.result instanceof File ? request.result : null;
            };
            transaction.oncomplete = () => {
                db.close();
                resolve(file);
            };
            transaction.onerror = () => {
                db.close();
                reject(transaction.error || new Error("Could not restore the selected project."));
            };
            transaction.onabort = () => {
                db.close();
                reject(transaction.error || new Error("Project restore was cancelled."));
            };
        });
    }
    async function ackQueuedFile(handoffId) {
        if (!/^[a-z0-9-]{12,80}$/i.test(handoffId) || PREVIEW_MODE)
            return false;
        const db = await openDatabase();
        return new Promise((resolve, reject) => {
            const transaction = db.transaction("pending", "readwrite");
            transaction.objectStore("pending").delete(`project:${handoffId}`);
            transaction.oncomplete = () => {
                db.close();
                resolve(true);
            };
            transaction.onerror = () => {
                db.close();
                reject(transaction.error || new Error("Could not finish the project handoff."));
            };
            transaction.onabort = () => {
                db.close();
                reject(transaction.error || new Error("Project handoff acknowledgement was cancelled."));
            };
        });
    }
    window.PlanlineRecentProjects = { read, record, clear, queueFile, takeQueuedFile, ackQueuedFile };
})();
