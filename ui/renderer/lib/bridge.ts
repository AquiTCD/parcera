import type { ParceraSettings, LogRecord, LogFilter, LogPage } from '../../shared/types';

export type Rect = { x: number; y: number; width: number; height: number };

export type LogEntry = LogRecord;

export type TwitchStatus = {
  initialized: boolean;
  user?: { display_name: string; login: string };
  session_id?: string;
  missing_subscriptions?: string[];
};

export type OpResult = { success: boolean; error?: string; restart_required?: boolean };

export type DownloadProgress = {
  status: 'downloading' | 'complete' | 'error';
  progress?: number;
  downloaded_mb?: number;
  total_mb?: number;
  file?: string;
  error?: string;
};

/**
 * Platform-agnostic API surface for Parcera.
 * Implementation: tauri-bridge.ts (uses @tauri-apps/api)
 */
export interface ParceraAPI {
  readonly platform: string;

  // Settings
  getSettings(): Promise<ParceraSettings>;
  getDefaultSettings(): Promise<ParceraSettings>;
  restartApp(): Promise<void>;
  saveSettings(settings: ParceraSettings): Promise<OpResult>;
  updateSetting(key: string, value: unknown): Promise<OpResult>;
  reloadSettings(): Promise<ParceraSettings>;
  onSettingsChanged(cb: (s: ParceraSettings) => void): () => void;

  // Window
  resizeWindow(width: number, height: number): void;
  setResizable(resizable: boolean): void;
  closeWindow(): void;
  getWindowBounds(): Promise<Rect | null>;
  saveWindowBounds(type: 'user' | 'ai'): Promise<OpResult>;
  getAvatarWindowBounds(type: 'user' | 'ai'): Promise<Rect | null>;
  setWindowVisible(type: 'user' | 'ai', visible: boolean): Promise<void>;
  setWindowAlwaysOnTop(type: 'user' | 'ai', alwaysOnTop: boolean): Promise<void>;

  // FS / Dialog
  selectDirectory(currentPath?: string): Promise<string | null>;
  resolveLocalPath(filePath: string): string;

  // Logs
  getLogHistory(): Promise<LogEntry[]>;
  listLogDates(): Promise<string[]>;
  readLogs(date: string, filter: LogFilter, before: number | null, limit: number): Promise<LogPage>;
  /** Number of records written, or null if the save dialog was cancelled. */
  exportLogs(date: string, filter: LogFilter): Promise<number | null>;
  onLogMessage(cb: (log: LogEntry) => void): () => void;

  // Models (HTTP direct calls to Python backend)
  checkModelCached(modelName: string, port?: number): Promise<boolean>;
  downloadModel(modelName: string, onProgress: (p: DownloadProgress) => void, port?: number): () => void;
  reloadModel(port?: number): Promise<OpResult>;

  // Twitch
  twitchStartAuth(): Promise<void>;
  twitchGetAuthStatus(): Promise<boolean>;
  twitchClearAuth(): Promise<boolean>;
  twitchTestEvent(eventType: string): Promise<OpResult>;
  twitchTestOverlay(key: string, overrides?: Record<string, unknown>): Promise<OpResult>;
  selectOverlayAsset(kind: 'image' | 'sound'): Promise<string | null>;
  getTwitchStatus(): Promise<TwitchStatus>;
  onTwitchAuthStatus(cb: (status: { success: boolean }) => void): () => void;

  // Profiles / Training
  openTrainingWindow(profile: string): void;
  broadcastProfilesUpdated(): void;
  onProfilesUpdated(cb: () => void): () => void;
  onTrainingProfileChanged(cb: (profile: string) => void): () => void;
}
