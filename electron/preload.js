const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("wingmanDesktop", {
  isElectron: true,
  checkOllama: () => ipcRenderer.invoke("wingman:check-ollama"),
  onOllamaStatus: (callback) => {
    const handler = (_event, status) => callback(status);
    ipcRenderer.on("wingman:ollama-status", handler);
    return () => ipcRenderer.removeListener("wingman:ollama-status", handler);
  },
});
