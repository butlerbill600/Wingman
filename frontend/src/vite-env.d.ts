/// <reference types="vite/client" />

interface WingmanDesktopBridge {
  isElectron: boolean;
  checkOllama: () => Promise<{ running: boolean; message: string | null }>;
  onOllamaStatus: (
    callback: (status: { running: boolean; message: string | null }) => void,
  ) => () => void;
}

interface Window {
  wingmanDesktop?: WingmanDesktopBridge;
}

