"use strict";
(() => {
    const STORAGE_KEY = "planline-recent-projects-v1";
    const PREVIEW_HANDOFF_KEY = "planline-preview-project-handoff-v1";
    const PREVIEW_MODE = window.PLANLINE_PREVIEW === true;
    const MAX_RECENTS = 8;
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
        const handoffId = createHandoffId();
        if (PREVIEW_MODE) {
            // GitHub Pages PR previews share one origin. Keep preview handoffs in
            // this tab's session storage rather than origin-wide IndexedDB.
            if (file.size > 3 * 1024 * 1024) {
                throw new Error("This preview can hand off projects up to 3 MB. Open Drawing and select larger files there.");
            }
            const bytes = new Uint8Array(await file.arrayBuffer());
            let binary = "";
            for (let offset = 0; offset < bytes.length; offset += 0x8000) {
                binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000));
            }
            const handoff = {
                handoffId,
                fileName: file.name,
                mimeType: file.type,
                lastModified: file.lastModified,
                createdAt: Date.now(),
                base64: btoa(binary)
            };
            try {
                sessionStorage.setItem(PREVIEW_HANDOFF_KEY, JSON.stringify(handoff));
            }
            catch {
                throw new Error("This browser tab could not store the selected project. Open Drawing and select the file there.");
            }
            return handoffId;
        }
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
        if (!/^[a-z0-9-]{12,80}$/i.test(handoffId))
            return null;
        if (PREVIEW_MODE) {
            let handoff = null;
            try {
                const stored = sessionStorage.getItem(PREVIEW_HANDOFF_KEY);
                if (stored)
                    handoff = JSON.parse(stored);
            }
            catch {
                sessionStorage.removeItem(PREVIEW_HANDOFF_KEY);
                return null;
            }
            if (!handoff || handoff.handoffId !== handoffId)
                return null;
            sessionStorage.removeItem(PREVIEW_HANDOFF_KEY);
            if (Date.now() - handoff.createdAt > 10 * 60 * 1000)
                return null;
            const binary = atob(handoff.base64);
            const bytes = new Uint8Array(binary.length);
            for (let index = 0; index < binary.length; index++) {
                bytes[index] = binary.charCodeAt(index);
            }
            return new File([bytes], handoff.fileName, {
                type: handoff.mimeType,
                lastModified: handoff.lastModified
            });
        }
        const db = await openDatabase();
        return new Promise((resolve, reject) => {
            const transaction = db.transaction("pending", "readwrite");
            const store = transaction.objectStore("pending");
            const request = store.get(`project:${handoffId}`);
            let file = null;
            request.onsuccess = () => {
                file = request.result instanceof File ? request.result : null;
                store.delete(`project:${handoffId}`);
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
    window.PlanlineRecentProjects = { read, record, clear, queueFile, takeQueuedFile };
})();
