/// <reference types="vite/client" />

interface DesktopDisplayInfo {
  index: number;
  id: string;
  name: string;
  width: number;
  height: number;
  primary: boolean;
}

interface WingmanDesktopBridge {
  isElectron: boolean;
  checkOllama: () => Promise<{ running: boolean; message: string | null }>;
  onOllamaStatus: (
    callback: (status: { running: boolean; message: string | null }) => void,
  ) => () => void;
  getDisplays: () => Promise<DesktopDisplayInfo[]>;
  onDisplaysChanged: (
    callback: (displays: DesktopDisplayInfo[]) => void,
  ) => () => void;
}

interface Window {
  wingmanDesktop?: WingmanDesktopBridge;
}

