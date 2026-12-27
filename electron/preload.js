const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("wingmanDesktop", {
  isElectron: true,
  checkOllama: () => ipcRenderer.invoke("wingman:check-ollama"),
  onOllamaStatus: (callback) => {
    const handler = (_event, status) => callback(status);
    ipcRenderer.on("wingman:ollama-status", handler);
    return () => ipcRenderer.removeListener("wingman:ollama-status", handler);
  },
  getDisplays: () => ipcRenderer.invoke("wingman:get-displays"),
  onDisplaysChanged: (callback) => {
    const handler = (_event, displays) => callback(displays);
    ipcRenderer.on("wingman:displays-changed", handler);
    return () => ipcRenderer.removeListener("wingman:displays-changed", handler);
  },
});
