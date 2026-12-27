const {
  app,
  BrowserWindow,
  dialog,
  ipcMain,
  nativeImage,
  shell,
} = require("electron");
const { autoUpdater } = require("electron-updater");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");

const BACKEND_HOST = "127.0.0.1";
const BACKEND_PORT = Number(process.env.WINGMAN_BACKEND_PORT || 8000);
const BACKEND_URL = `http://${BACKEND_HOST}:${BACKEND_PORT}`;
const OLLAMA_VERSION_URL = "http://127.0.0.1:11434/api/version";
const OLLAMA_APP_PATH = "/Applications/Ollama.app";
const RELEASES_LATEST_URL = "https://github.com/butlerbill600/Wingman/releases/latest";
const IS_SMOKE_TEST = process.argv.includes("--smoke-test");

let mainWindow = null;
let backendProcess = null;
let ollamaProcess = null;
let managedOllamaSpawned = false;
let isQuitting = false;

function getProjectRoot() {
  return path.resolve(__dirname, "..");
}

function resolveBackendPaths() {
  const projectRoot = getProjectRoot();
  const devBackendDir = path.join(projectRoot, "backend");
  const devUvicorn = path.join(devBackendDir, ".venv", "bin", "uvicorn");

  if (!app.isPackaged) {
    return { backendDir: devBackendDir, uvicornBin: devUvicorn };
  }

  const candidates = [
    process.env.WINGMAN_BACKEND_DIR,
    path.join(process.resourcesPath, "backend"),
    path.resolve(process.resourcesPath, "..", "..", "..", "..", "backend"),
    devBackendDir,
  ].filter(Boolean);

  for (const dir of candidates) {
    const uvicornBin = path.join(dir, ".venv", "bin", "uvicorn");
    if (fs.existsSync(uvicornBin)) {
      return { backendDir: dir, uvicornBin };
    }
  }

  return {
    backendDir: path.join(process.resourcesPath, "backend"),
    uvicornBin: path.join(process.resourcesPath, "backend", ".venv", "bin", "uvicorn"),
  };
}

function resolveOllamaBinary() {
  const candidates = [
    process.env.WINGMAN_OLLAMA_BIN,
    "/opt/homebrew/bin/ollama",
    "/usr/local/bin/ollama",
  ].filter(Boolean);

  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) {
      return candidate;
    }
  }

  const pathDirs = (process.env.PATH || "").split(path.delimiter).filter(Boolean);
  for (const dir of pathDirs) {
    const candidate = path.join(dir, "ollama");
    if (fs.existsSync(candidate)) {
      return candidate;
    }
  }

  return null;
}

function httpGetJson(url, timeoutMs = 2000) {
  return new Promise((resolve, reject) => {
    const req = http.get(url, { timeout: timeoutMs }, (res) => {
      let body = "";
      res.on("data", (chunk) => {
        body += chunk;
      });
      res.on("end", () => {
        if (res.statusCode && res.statusCode >= 200 && res.statusCode < 400) {
          try {
            resolve(JSON.parse(body));
          } catch {
            resolve({});
          }
        } else {
          reject(new Error(`HTTP ${res.statusCode}`));
        }
      });
    });
    req.on("timeout", () => {
      req.destroy(new Error("Request timed out"));
    });
    req.on("error", reject);
  });
}

async function checkOllamaRunning() {
  try {
    await httpGetJson(OLLAMA_VERSION_URL, 1500);
    return {
      running: true,
      message: null,
    };
  } catch {
    return {
      running: false,
      message:
        "Ollama does not appear to be running on 127.0.0.1:11434. Install/open Ollama or run `ollama serve` in your terminal.",
    };
  }
}

async function waitForUrl(url, timeoutMs = 15000, pollIntervalMs = 250) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      await httpGetJson(url, 1500);
      return true;
    } catch {
      await new Promise((r) => setTimeout(r, pollIntervalMs));
    }
  }
  return false;
}

function startOllama() {
  const ollamaBin = resolveOllamaBinary();
  if (ollamaBin) {
    const basePath = process.env.PATH || "/usr/bin:/bin:/usr/sbin:/sbin";
    const augmentedPath = `/opt/homebrew/bin:/usr/local/bin:${basePath}`;

    try {
      const child = spawn(ollamaBin, ["serve"], {
        env: { ...process.env, PATH: augmentedPath },
        stdio: "ignore",
      });

      child.on("error", (err) => {
        console.warn(`[ollama] Failed to start ollama serve: ${err.message}`);
        if (ollamaProcess === child) {
          ollamaProcess = null;
          managedOllamaSpawned = false;
        }
      });
      child.on("exit", (code, signal) => {
        if (!isQuitting) {
          console.warn(
            `[ollama] Managed ollama serve exited (code=${code}, signal=${signal})`,
          );
        }
        if (ollamaProcess === child) {
          ollamaProcess = null;
        }
      });

      ollamaProcess = child;
      managedOllamaSpawned = true;
      return true;
    } catch (err) {
      console.warn(`[ollama] Unable to spawn ollama serve: ${err.message}`);
      return false;
    }
  }

  if (process.platform === "darwin" && fs.existsSync(OLLAMA_APP_PATH)) {
    try {
      const launcher = spawn("open", ["-g", "-a", "Ollama"], {
        stdio: "ignore",
        detached: true,
      });
      launcher.unref();
      return true;
    } catch (err) {
      console.warn(`[ollama] Unable to launch Ollama.app: ${err.message}`);
      return false;
    }
  }

  console.warn(
    "[ollama] Neither `ollama` CLI (/opt/homebrew/bin/ollama, /usr/local/bin/ollama, PATH) nor /Applications/Ollama.app was found. Wingman will display an offline notice.",
  );
  return false;
}

async function ensureOllamaRunning() {
  const initial = await checkOllamaRunning();
  if (initial.running) {
    return initial;
  }

  const started = startOllama();
  if (!started) {
    return initial;
  }

  const ready = await waitForUrl(OLLAMA_VERSION_URL, 15000, 500);
  if (ready) {
    return { running: true, message: null };
  }
  return checkOllamaRunning();
}

function startBackend() {
  const { backendDir, uvicornBin } = resolveBackendPaths();
  if (!fs.existsSync(uvicornBin)) {
    console.error(`Wingman backend uvicorn not found at ${uvicornBin}`);
    return null;
  }

  const child = spawn(
    uvicornBin,
    [
      "app.main:app",
      "--app-dir",
      backendDir,
      "--host",
      BACKEND_HOST,
      "--port",
      String(BACKEND_PORT),
    ],
    {
      cwd: backendDir,
      env: { ...process.env, PYTHONUNBUFFERED: "1" },
      stdio: ["ignore", "pipe", "pipe"],
    },
  );

  child.stdout.on("data", (data) => {
    process.stdout.write(`[backend] ${data}`);
  });
  child.stderr.on("data", (data) => {
    process.stderr.write(`[backend] ${data}`);
  });
  child.on("exit", (code, signal) => {
    if (!isQuitting) {
      console.warn(
        `Backend process exited unexpectedly (code=${code}, signal=${signal})`,
      );
    }
    backendProcess = null;
  });

  backendProcess = child;
  return child;
}

function terminateChild(getChild, clearChild) {
  return new Promise((resolve) => {
    const child = getChild();
    if (!child || child.killed) {
      clearChild();
      resolve();
      return;
    }

    const forceTimer = setTimeout(() => {
      if (!child.killed) {
        child.kill("SIGKILL");
      }
      clearChild();
      resolve();
    }, 2000);

    child.once("exit", () => {
      clearTimeout(forceTimer);
      clearChild();
      resolve();
    });

    child.kill("SIGTERM");
  });
}

function stopBackend() {
  return terminateChild(
    () => backendProcess,
    () => {
      backendProcess = null;
    },
  );
}

function stopManagedOllama() {
  if (!managedOllamaSpawned) {
    return Promise.resolve();
  }
  return terminateChild(
    () => ollamaProcess,
    () => {
      ollamaProcess = null;
      managedOllamaSpawned = false;
    },
  );
}

function resolveAppIcon() {
  const iconPath = path.join(getProjectRoot(), "build", "icon.png");
  if (!fs.existsSync(iconPath)) {
    return null;
  }
  const img = nativeImage.createFromPath(iconPath);
  return img.isEmpty() ? null : { iconPath, img };
}

async function createMainWindow(initialOllamaStatus = null) {
  const isMac = process.platform === "darwin";
  const resolvedIcon = resolveAppIcon();

  mainWindow = new BrowserWindow({
    width: 1240,
    height: 840,
    minWidth: 900,
    minHeight: 620,
    show: !IS_SMOKE_TEST,
    title: "Wingman",
    ...(resolvedIcon ? { icon: resolvedIcon.iconPath } : {}),
    ...(isMac
      ? {
          titleBarStyle: "hiddenInset",
          trafficLightPosition: { x: 16, y: 16 },
          vibrancy: "under-window",
          visualEffectState: "active",
          backgroundColor: "#00000000",
        }
      : {
          backgroundColor: "#0d1117",
        }),
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  const devUrl = process.env.WINGMAN_DEV_URL;
  if (devUrl) {
    await mainWindow.loadURL(devUrl);
  } else {
    const indexPath = path.join(
      getProjectRoot(),
      "frontend",
      "dist",
      "index.html",
    );
    await mainWindow.loadFile(indexPath);
  }

  const ollamaStatus = initialOllamaStatus || (await checkOllamaRunning());
  mainWindow.webContents.send("wingman:ollama-status", ollamaStatus);

  mainWindow.on("closed", () => {
    mainWindow = null;
  });
}

function setupAutoUpdater() {
  if (!app.isPackaged || IS_SMOKE_TEST) {
    return;
  }

  try {
    autoUpdater.autoDownload = false;
    autoUpdater.autoInstallOnAppQuit = false;

    autoUpdater.on("update-available", async (info) => {
      try {
        const versionLabel = info && info.version ? `v${info.version}` : "a new version";
        const options = {
          type: "info",
          title: "Update Available",
          message: `Wingman ${versionLabel} is available`,
          detail:
            "A newer release is available on GitHub. Download the latest DMG to update.",
          buttons: ["Download Update", "Later"],
          defaultId: 0,
          cancelId: 1,
        };
        const result =
          mainWindow && !mainWindow.isDestroyed()
            ? await dialog.showMessageBox(mainWindow, options)
            : await dialog.showMessageBox(options);

        if (result.response === 0) {
          await shell.openExternal(RELEASES_LATEST_URL);
        }
      } catch (err) {
        console.warn("[updater] Failed to display update dialog:", err?.message || err);
      }
    });

    autoUpdater.on("error", (err) => {
      console.warn("[updater] Update check error (ignored):", err?.message || err);
    });

    autoUpdater.checkForUpdates().catch((err) => {
      console.warn("[updater] checkForUpdates failed (ignored):", err?.message || err);
    });
  } catch (err) {
    console.warn("[updater] Failed to initialize autoUpdater:", err?.message || err);
  }
}

ipcMain.handle("wingman:check-ollama", async () => {
  return checkOllamaRunning();
});

app.whenReady().then(async () => {
  const resolvedIcon = resolveAppIcon();
  if (process.platform === "darwin" && app.dock && resolvedIcon && !IS_SMOKE_TEST) {
    app.dock.setIcon(resolvedIcon.img);
  }

  let backendReady = false;
  let managedBackendSpawned = false;

  const backendStartup = (async () => {
    try {
      await httpGetJson(`${BACKEND_URL}/api/health`, 1000);
      backendReady = true;
    } catch {
      const child = startBackend();
      managedBackendSpawned = Boolean(child);
      backendReady = await waitForUrl(`${BACKEND_URL}/api/health`, 15000);
    }
  })();

  const [_, ollamaStatus] = await Promise.all([
    backendStartup,
    ensureOllamaRunning(),
  ]);

  await createMainWindow(ollamaStatus);
  setupAutoUpdater();

  if (IS_SMOKE_TEST) {
    isQuitting = true;
    const spawnedOllama = managedOllamaSpawned;
    await Promise.all([stopBackend(), stopManagedOllama()]);
    console.log(
      JSON.stringify({
        smoke_test: "ok",
        backend_port: BACKEND_PORT,
        managed_backend_spawned: managedBackendSpawned,
        backend_ready: backendReady,
        backend_stopped: backendProcess === null,
        managed_ollama_spawned: spawnedOllama,
        ollama_running: ollamaStatus.running,
        ollama_stopped: !spawnedOllama || ollamaProcess === null,
        window_loaded: Boolean(mainWindow),
      }),
    );
    app.exit(backendReady && mainWindow ? 0 : 1);
  }
});

app.on("activate", async () => {
  if (BrowserWindow.getAllWindows().length === 0) {
    await createMainWindow();
  }
});

app.on("before-quit", async (event) => {
  const hasManagedChildren =
    Boolean(backendProcess) || (managedOllamaSpawned && Boolean(ollamaProcess));
  if (hasManagedChildren && !isQuitting) {
    event.preventDefault();
    isQuitting = true;
    await Promise.all([stopBackend(), stopManagedOllama()]);
    app.quit();
  } else {
    isQuitting = true;
  }
});

app.on("will-quit", () => {
  if (managedOllamaSpawned && ollamaProcess && !ollamaProcess.killed) {
    ollamaProcess.kill("SIGTERM");
    ollamaProcess = null;
    managedOllamaSpawned = false;
  }
  if (backendProcess && !backendProcess.killed) {
    backendProcess.kill("SIGTERM");
    backendProcess = null;
  }
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});
