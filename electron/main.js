const { app, BrowserWindow, ipcMain } = require("electron");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");

const BACKEND_HOST = "127.0.0.1";
const BACKEND_PORT = Number(process.env.WINGMAN_BACKEND_PORT || 8000);
const BACKEND_URL = `http://${BACKEND_HOST}:${BACKEND_PORT}`;
const OLLAMA_TAGS_URL = "http://127.0.0.1:11434/api/tags";
const IS_SMOKE_TEST = process.argv.includes("--smoke-test");

let mainWindow = null;
let backendProcess = null;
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

  return { backendDir: path.join(process.resourcesPath, "backend"), uvicornBin: path.join(process.resourcesPath, "backend", ".venv", "bin", "uvicorn") };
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
    await httpGetJson(OLLAMA_TAGS_URL, 2000);
    return {
      running: true,
      message: null,
    };
  } catch {
    return {
      running: false,
      message:
        "Ollama does not appear to be running on 127.0.0.1:11434. Open the Ollama app or run `ollama serve` in your terminal.",
    };
  }
}

async function waitForBackend(timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      await httpGetJson(`${BACKEND_URL}/api/health`, 1500);
      return true;
    } catch {
      await new Promise((r) => setTimeout(r, 250));
    }
  }
  return false;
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

function stopBackend() {
  return new Promise((resolve) => {
    if (!backendProcess || backendProcess.killed) {
      resolve();
      return;
    }

    const child = backendProcess;
    const forceTimer = setTimeout(() => {
      if (!child.killed) {
        child.kill("SIGKILL");
      }
      resolve();
    }, 2000);

    child.once("exit", () => {
      clearTimeout(forceTimer);
      resolve();
    });

    child.kill("SIGTERM");
  });
}

async function createMainWindow() {
  mainWindow = new BrowserWindow({
    width: 1240,
    height: 840,
    minWidth: 900,
    minHeight: 620,
    show: !IS_SMOKE_TEST,
    title: "Wingman",
    backgroundColor: "#0d1117",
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

  const ollamaStatus = await checkOllamaRunning();
  mainWindow.webContents.send("wingman:ollama-status", ollamaStatus);

  mainWindow.on("closed", () => {
    mainWindow = null;
  });
}

ipcMain.handle("wingman:check-ollama", async () => {
  return checkOllamaRunning();
});

app.whenReady().then(async () => {
  let backendReady = false;
  let managedBackendSpawned = false;

  try {
    await httpGetJson(`${BACKEND_URL}/api/health`, 1000);
    backendReady = true;
  } catch {
    const child = startBackend();
    managedBackendSpawned = Boolean(child);
    backendReady = await waitForBackend(15000);
  }

  await createMainWindow();

  if (IS_SMOKE_TEST) {
    const ollama = await checkOllamaRunning();
    isQuitting = true;
    await stopBackend();
    console.log(
      JSON.stringify({
        smoke_test: "ok",
        backend_port: BACKEND_PORT,
        managed_backend_spawned: managedBackendSpawned,
        backend_ready: backendReady,
        backend_stopped: backendProcess === null || backendProcess.killed,
        ollama_running: ollama.running,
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
  if (backendProcess && !isQuitting) {
    event.preventDefault();
    isQuitting = true;
    await stopBackend();
    app.quit();
  } else {
    isQuitting = true;
  }
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});
