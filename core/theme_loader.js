"use strict";

// lightweight electron theme loader (v6): async file io, zero retained css heap, deduplicated injection
const electron = require("electron");
const fs = require("fs");
const path = require("path");

(function initAgyThemeStudio() {
  try {
    const app = electron && electron.app;
    if (!app) return;

    const themeDir = path.join(process.resourcesPath || "", "agy-theme-studio");
    const defaultCssPath = path.join(themeDir, "theme.css");
    const statusPath = path.join(themeDir, "loader-status.json");
    const getCssPath = () => process.env.AGY_THEME_CSS || defaultCssPath;

    const LOCAL_UI_RE = /^https?:\/\/(127\.0\.0\.1|localhost)(:\d+)?(\/|$)/i;
    const targets = new Map(); // wc.id -> { wc, cssKey, chain, lastUrl, appliedStamp, appliedOrigin }
    const bootedAt = new Date().toISOString();

    let lastStamp = "";
    let lastCssBytes = 0;
    let debounceTimer = null;
    let watcher = null;
    let lastInjectAt = "";
    let lastError = "";
    let pollBusy = false;

    async function readCssMeta() {
      const cssPath = getCssPath();
      try {
        const st = await fs.promises.stat(cssPath);
        return { path: cssPath, stamp: `${st.mtimeMs}:${st.size}`, size: st.size };
      } catch (_err) {
        return { path: cssPath, stamp: "", size: 0 };
      }
    }

    function hasThemeSync() {
      try {
        const st = fs.statSync(getCssPath());
        return st.size > 0;
      } catch (_err) {
        return false;
      }
    }

    function hookTitleBarOverlay(ctor) {
      if (!ctor || !ctor.prototype || typeof ctor.prototype.setTitleBarOverlay !== "function") {
        return;
      }
      if (ctor.prototype.__agyThemeOverlayHooked) return;
      const orig = ctor.prototype.setTitleBarOverlay;
      ctor.prototype.__agyThemeOverlayHooked = true;
      ctor.prototype.setTitleBarOverlay = function patchedSetTitleBarOverlay(opts) {
        try {
          if (opts && typeof opts === "object" && (lastCssBytes > 0 || hasThemeSync())) {
            const alignedHeight = Math.min(52, Math.max(44, (Number(opts.height) || 38) + 6));
            return orig.call(this, { ...opts, color: "#00000000", height: alignedHeight });
          }
        } catch (_err) {
          // fallback to original options if anything fails
        }
        return orig.call(this, opts);
      };
    }

    function syncTransparentTitleBarOverlay() {
      if (process.platform !== "win32") return;
      if (lastCssBytes <= 0 && !hasThemeSync()) return;
      const seen = new Set();
      for (const ctor of [electron.BaseWindow, electron.BrowserWindow]) {
        if (!ctor || typeof ctor.getAllWindows !== "function") continue;
        try {
          for (const win of ctor.getAllWindows()) {
            if (!win || seen.has(win) || (typeof win.isDestroyed === "function" && win.isDestroyed())) {
              continue;
            }
            seen.add(win);
            if (typeof win.setTitleBarOverlay === "function") {
              try {
                win.setTitleBarOverlay({ color: "#00000000", height: 44 });
              } catch (_e) {
                // ignore windows without titlebaroverlay or with custom html controls
              }
            }
          }
        } catch (_e) {
          // ignore window enumeration errors
        }
      }
    }

    if (process.platform === "win32") {
      hookTitleBarOverlay(electron.BaseWindow);
      hookTitleBarOverlay(electron.BrowserWindow);
    }

    function writeStatus(cssBytes) {
      if (typeof cssBytes === "number") lastCssBytes = cssBytes;
      const urls = [];
      let activeTargets = 0;
      for (const entry of targets.values()) {
        if (entry.wc && !entry.wc.isDestroyed() && entry.cssKey) {
          activeTargets += 1;
          if (entry.lastUrl) urls.push(entry.lastUrl);
        }
      }
      const payload = {
        loaderVersion: 6,
        bootedAt,
        lastInjectAt,
        activeTargets,
        urls,
        cssBytes: lastCssBytes,
        lastError,
      };
      fs.promises.writeFile(statusPath, JSON.stringify(payload, null, 2), "utf8").catch(() => {});
    }

    function shouldStyleWebContents(wc, url) {
      if (!wc || wc.isDestroyed()) return false;
      try {
        if (typeof wc.getType === "function" && wc.getType() === "webview") {
          return false;
        }
        if (electron.session && wc.session && wc.session !== electron.session.defaultSession) {
          return false;
        }
      } catch (_err) {
        return false;
      }
      if (!url || typeof url !== "string") return false;
      const low = url.toLowerCase();
      if (
        low.startsWith("devtools://") ||
        low.startsWith("about:") ||
        low.startsWith("data:") ||
        low.startsWith("chrome-extension:")
      ) {
        return false;
      }
      return LOCAL_UI_RE.test(url);
    }

    function pageIdentity(url) {
      try {
        const u = new URL(url);
        return u.origin + u.pathname;
      } catch (_e) {
        return String(url || "").split("#")[0];
      }
    }

    function queueApply(entry, force) {
      if (!entry || !entry.wc || entry.wc.isDestroyed()) return;
      entry.chain = entry.chain
        .then(async () => {
          const wc = entry.wc;
          if (!wc || wc.isDestroyed()) return;
          let url = "";
          try {
            url = wc.getURL();
          } catch (_e) {
            return;
          }
          if (!shouldStyleWebContents(wc, url)) return;

          const meta = await readCssMeta();
          const originPath = pageIdentity(url);
          if (!force && entry.cssKey && entry.appliedStamp === meta.stamp && entry.appliedOrigin === originPath) {
            return;
          }

          let css = "";
          if (meta.stamp) {
            try {
              css = await fs.promises.readFile(meta.path, "utf8");
            } catch (_e) {
              css = "";
            }
          }
          lastStamp = meta.stamp;

          const prevKey = entry.cssKey;
          entry.cssKey = null;
          if (prevKey) {
            try {
              await wc.removeInsertedCSS(prevKey);
            } catch (_e) {
              // ignore stale css key after navigation
            }
          }

          if (!css) {
            entry.appliedStamp = "";
            entry.appliedOrigin = "";
            writeStatus(0);
            return;
          }

          try {
            const byteLen = Buffer.byteLength(css, "utf8");
            entry.cssKey = await wc.insertCSS(css);
            entry.lastUrl = url.split("#")[0];
            entry.appliedStamp = meta.stamp;
            entry.appliedOrigin = originPath;
            lastInjectAt = new Date().toISOString();
            lastError = "";
            syncTransparentTitleBarOverlay();
            writeStatus(byteLen);
          } catch (err) {
            entry.appliedStamp = "";
            lastError = err && err.message ? String(err.message) : String(err);
            console.error("[agy-theme] insertCSS failed:", lastError);
            writeStatus();
          }
        })
        .catch((err) => {
          lastError = err && err.message ? String(err.message) : String(err);
        });
    }

    function attachWebContents(wc) {
      if (!wc || wc.isDestroyed() || typeof wc.id !== "number") return;
      if (targets.has(wc.id)) return;

      const entry = { wc, cssKey: null, chain: Promise.resolve(), lastUrl: "", appliedStamp: "", appliedOrigin: "" };
      targets.set(wc.id, entry);

      wc.on("did-start-navigation", (_ev, _url, isInPlace) => {
        if (!isInPlace) {
          entry.appliedStamp = "";
        }
      });
      wc.on("dom-ready", () => {
        queueApply(entry, false);
      });
      wc.on("did-finish-load", () => {
        queueApply(entry, false);
      });
      wc.on("did-navigate-in-page", () => {
        if (!entry.cssKey) {
          queueApply(entry, false);
        }
      });
      wc.once("destroyed", () => {
        targets.delete(wc.id);
      });

      try {
        const curUrl = wc.getURL();
        if (shouldStyleWebContents(wc, curUrl)) {
          queueApply(entry, false);
        }
      } catch (_e) {
        // ignore early url check before navigation
      }
    }

    function refreshAll() {
      for (const entry of Array.from(targets.values())) {
        if (!entry.wc || entry.wc.isDestroyed()) {
          targets.delete(entry.wc ? entry.wc.id : -1);
          continue;
        }
        entry.appliedStamp = "";
        queueApply(entry, true);
      }
    }

    function scheduleReload() {
      if (debounceTimer) clearTimeout(debounceTimer);
      debounceTimer = setTimeout(() => {
        debounceTimer = null;
        refreshAll();
      }, 150);
    }

    function ensureWatcher() {
      if (watcher) return true;
      try {
        watcher = fs.watch(themeDir, (_event, filename) => {
          if (!filename || String(filename).toLowerCase() === "theme.css") {
            scheduleReload();
          }
        });
        watcher.on("error", () => {
          try {
            watcher.close();
          } catch (_e) {
            // ignore close error
          }
          watcher = null;
        });
        if (watcher && typeof watcher.unref === "function") watcher.unref();
        return true;
      } catch (_err) {
        watcher = null;
        return false;
      }
    }

    app.on("web-contents-created", (_ev, wc) => {
      attachWebContents(wc);
    });

    app.whenReady().then(() => {
      try {
        if (electron.webContents && typeof electron.webContents.getAllWebContents === "function") {
          for (const wc of electron.webContents.getAllWebContents()) {
            attachWebContents(wc);
          }
        }
      } catch (_e) {
        // ignore startup enumeration issues
      }
      syncTransparentTitleBarOverlay();
      writeStatus();
    });

    // fallback async stat only runs when fs.watch is unavailable (zero overhead once watching)
    const poll = setInterval(async () => {
      if (ensureWatcher() || pollBusy) return;
      pollBusy = true;
      try {
        const meta = await readCssMeta();
        if (meta.stamp !== lastStamp) {
          scheduleReload();
        }
      } finally {
        pollBusy = false;
      }
    }, 3000);
    if (typeof poll.unref === "function") poll.unref();

    ensureWatcher();
    writeStatus();
  } catch (err) {
    console.error("[agy-theme] loader init error:", err && err.message ? err.message : err);
  }
})();

// hand control immediately to antigravity's original entry point
require("./main.js");
