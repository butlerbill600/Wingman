const {
  app,
  BrowserWindow,
  dialog,
  ipcMain,
  nativeImage,
  screen,
  shell,
} = require("electron");
const { autoUpdater } = require("electron-updater");
const { spawn, spawnSync } = require("node:child_process");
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
let managedBackendSpawned = false;
let ollamaProcess = null;
let managedOllamaSpawned = false;
let isQuitting = false;
let backendLogStream = null;

function getProjectRoot() {
  return path.resolve(__dirname, "..");
}

function getBackendLogPath() {
  return path.join(app.getPath("userData"), "backend.log");
}

function logBackend(message) {
  const line = `[${new Date().toISOString()}] ${message}\n`;
  process.stdout.write(`[backend] ${message}\n`);
  try {
    if (!backendLogStream) {
      const logPath = getBackendLogPath();
      fs.mkdirSync(path.dirname(logPath), { recursive: true });
      backendLogStream = fs.createWriteStream(logPath, { flags: "a" });
    }
    backendLogStream.write(line);
  } catch {
    // ignore logging errors
  }
}

function getAugmentedPath() {
  const basePath = process.env.PATH || "/usr/bin:/bin:/usr/sbin:/sbin";
  return `/opt/homebrew/bin:/usr/local/bin:${basePath}`;
}

function resolveExecutable(names, extraDirs = []) {
  for (const dir of extraDirs) {
    for (const name of names) {
      const candidate = path.join(dir, name);
      if (fs.existsSync(candidate)) {
        return candidate;
      }
    }
  }
  const pathDirs = getAugmentedPath().split(path.delimiter).filter(Boolean);
  for (const dir of pathDirs) {
    for (const name of names) {
      const candidate = path.join(dir, name);
      if (fs.existsSync(candidate)) {
        return candidate;
      }
    }
  }
  return null;
}

function resolveBackendDir() {
  if (process.env.WINGMAN_BACKEND_DIR && fs.existsSync(process.env.WINGMAN_BACKEND_DIR)) {
    return process.env.WINGMAN_BACKEND_DIR;
  }

  if (app.isPackaged) {
    const packagedBackendDir = path.join(process.resourcesPath, "backend");
    if (fs.existsSync(packagedBackendDir)) {
      return packagedBackendDir;
    }
  }

  return path.join(getProjectRoot(), "backend");
}

function pythonHasUvicorn(pythonBin) {
  if (!pythonBin || !fs.existsSync(pythonBin)) {
    return false;
  }
  const check = spawnSync(pythonBin, ["-c", "import uvicorn, fastapi"], {
    stdio: "ignore",
    timeout: 5000,
  });
  return check.status === 0;
}

function runCommandLogged(bin, args, cwd) {
  return new Promise((resolve) => {
    logBackend(`Running: ${bin} ${args.join(" ")} (cwd=${cwd})`);
    const proc = spawn(bin, args, {
      cwd,
      env: { ...process.env, PATH: getAugmentedPath() },
      stdio: ["ignore", "pipe", "pipe"],
    });
    proc.stdout.on("data", (d) => logBackend(d.toString().trimEnd()));
    proc.stderr.on("data", (d) => logBackend(d.toString().trimEnd()));
    proc.on("error", (err) => {
      logBackend(`Command error: ${err.message}`);
      resolve(false);
    });
    proc.on("exit", (code) => {
      resolve(code === 0);
    });
  });
}

async function resolveBackendPython(backendDir) {
  const localVenvPython = path.join(backendDir, ".venv", "bin", "python");
  if (pythonHasUvicorn(localVenvPython)) {
    return localVenvPython;
  }

  const userVenvDir = path.join(app.getPath("userData"), "backend-venv");
  const userVenvPython = path.join(userVenvDir, "bin", "python");
  if (pythonHasUvicorn(userVenvPython)) {
    return userVenvPython;
  }

  const systemCandidates = [
    "/opt/homebrew/bin/python3",
    "/usr/local/bin/python3",
    resolveExecutable(["python3"]),
  ].filter(Boolean);

  for (const candidate of systemCandidates) {
    if (pythonHasUvicorn(candidate)) {
      return candidate;
    }
  }

  // Bootstrap a persistent venv in userData when packaged (or when system python lacks deps)
  const reqFile = path.join(backendDir, "requirements.txt");
  if (!fs.existsSync(reqFile)) {
    logBackend(`requirements.txt not found at ${reqFile}`);
    return null;
  }

  const uvBin = resolveExecutable(["uv"], ["/opt/homebrew/bin", "/usr/local/bin"]);
  if (uvBin) {
    logBackend(`Bootstrapping backend venv with uv at ${userVenvDir}...`);
    const venvOk = await runCommandLogged(
      uvBin,
      ["venv", "--python", "3.12", userVenvDir],
      backendDir,
    );
    if (venvOk) {
      const pipOk = await runCommandLogged(
        uvBin,
        ["pip", "install", "--python", userVenvPython, "-r", reqFile],
        backendDir,
      );
      if (pipOk && pythonHasUvicorn(userVenvPython)) {
        return userVenvPython;
      }
    }
  }

  const basePython = systemCandidates.find((p) => fs.existsSync(p));
  if (!basePython) {
    logBackend("No python3 binary found in /opt/homebrew/bin, /usr/local/bin, or PATH.");
    return null;
  }

  logBackend(`Bootstrapping backend venv with ${basePython} at ${userVenvDir}...`);
  const created = await runCommandLogged(basePython, ["-m", "venv", userVenvDir], backendDir);
  if (!created || !fs.existsSync(userVenvPython)) {
    return null;
  }

  const installed = await runCommandLogged(
    userVenvPython,
    ["-m", "pip", "install", "-r", reqFile],
    backendDir,
  );
  if (installed && pythonHasUvicorn(userVenvPython)) {
    return userVenvPython;
  }

  return null;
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

async function startBackend() {
  const backendDir = resolveBackendDir();
  const pythonBin = await resolveBackendPython(backendDir);

  if (!pythonBin) {
    logBackend(
      `Unable to find or bootstrap Python with uvicorn/fastapi (backendDir=${backendDir}).`,
    );
    return null;
  }

  const dataDir =
    process.env.DATA_DIR ||
    (app.isPackaged
      ? path.join(app.getPath("userData"), "data")
      : path.join(getProjectRoot(), "data"));

  const args = [
    "-m",
    "uvicorn",
    "app.main:app",
    "--app-dir",
    backendDir,
    "--host",
    BACKEND_HOST,
    "--port",
    String(BACKEND_PORT),
  ];

  logBackend(
    `Spawning FastAPI backend: bin=${pythonBin} args=${JSON.stringify(args)} cwd=${backendDir} DATA_DIR=${dataDir}`,
  );

  const child = spawn(pythonBin, args, {
    cwd: backendDir,
    env: {
      ...process.env,
      PATH: getAugmentedPath(),
      PYTHONUNBUFFERED: "1",
      DATA_DIR: dataDir,
    },
    stdio: ["ignore", "pipe", "pipe"],
  });

  child.stdout.on("data", (data) => {
    logBackend(data.toString().trimEnd());
  });
  child.stderr.on("data", (data) => {
    logBackend(data.toString().trimEnd());
  });
  child.on("error", (err) => {
    logBackend(`Backend spawn error: ${err.message}`);
    if (backendProcess === child) {
      backendProcess = null;
      managedBackendSpawned = false;
    }
  });
  child.on("exit", (code, signal) => {
    if (!isQuitting) {
      logBackend(`Backend exited unexpectedly (code=${code}, signal=${signal})`);
    } else {
      logBackend(`Backend stopped (code=${code}, signal=${signal})`);
    }
    if (backendProcess === child) {
      backendProcess = null;
    }
  });

  backendProcess = child;
  managedBackendSpawned = true;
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
  if (!managedBackendSpawned) {
    return Promise.resolve();
  }
  return terminateChild(
    () => backendProcess,
    () => {
      backendProcess = null;
      managedBackendSpawned = false;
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

function getAvailableDisplays() {
  const primary = screen.getPrimaryDisplay();
  const all = screen.getAllDisplays();
  const ordered = [
    ...all.filter((d) => d.id === primary.id),
    ...all.filter((d) => d.id !== primary.id),
  ];

  return ordered.map((display, idx) => {
    const isPrimary = display.id === primary.id;
    const width = Math.round(display.size?.width || display.bounds?.width || 0);
    const height = Math.round(display.size?.height || display.bounds?.height || 0);
    const label = display.label ? display.label.trim() : "";
    const baseName = label || `Display ${idx + 1}`;
    return {
      index: idx + 1,
      id: String(display.id),
      name: isPrimary ? `${baseName} (Primary)` : baseName,
      width,
      height,
      primary: isPrimary,
    };
  });
}

ipcMain.handle("wingman:check-ollama", async () => {
  return checkOllamaRunning();
});

ipcMain.handle("wingman:get-displays", () => {
  return getAvailableDisplays();
});

app.whenReady().then(async () => {
  const resolvedIcon = resolveAppIcon();
  if (process.platform === "darwin" && app.dock && resolvedIcon && !IS_SMOKE_TEST) {
    app.dock.setIcon(resolvedIcon.img);
  }

  let backendReady = false;

  const backendStartup = (async () => {
    try {
      await httpGetJson(`${BACKEND_URL}/api/health`, 1500);
      backendReady = true;
      logBackend(`FastAPI backend already running at ${BACKEND_URL}`);
    } catch {
      const child = await startBackend();
      if (child) {
        backendReady = await waitForUrl(`${BACKEND_URL}/api/health`, 15000, 300);
      }
    }
  })();

  const [_, ollamaStatus] = await Promise.all([
    backendStartup,
    ensureOllamaRunning(),
  ]);

  await createMainWindow(ollamaStatus);
  setupAutoUpdater();

  const notifyDisplaysChanged = () => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send("wingman:displays-changed", getAvailableDisplays());
    }
  };
  screen.on("display-added", notifyDisplaysChanged);
  screen.on("display-removed", notifyDisplaysChanged);
  screen.on("display-metrics-changed", notifyDisplaysChanged);

  if (IS_SMOKE_TEST) {
    isQuitting = true;
    const spawnedBackend = managedBackendSpawned;
    const spawnedOllama = managedOllamaSpawned;
    await Promise.all([stopBackend(), stopManagedOllama()]);
    console.log(
      JSON.stringify({
        smoke_test: "ok",
        backend_port: BACKEND_PORT,
        managed_backend_spawned: spawnedBackend,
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
    (managedBackendSpawned && Boolean(backendProcess)) ||
    (managedOllamaSpawned && Boolean(ollamaProcess));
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
  if (managedBackendSpawned && backendProcess && !backendProcess.killed) {
    backendProcess.kill("SIGTERM");
    backendProcess = null;
    managedBackendSpawned = false;
  }
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});
