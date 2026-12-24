/** Shared fixtures for tests that render the whole settings screen. */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { vi } from 'vitest';
import yaml from 'js-yaml';

export type Json = Record<string, any>;

export const apiMock = () => ({
  platform: 'darwin',
  getSettings: vi.fn(),
  onSettingsChanged: vi.fn(() => vi.fn()),
  getDefaultSettings: vi.fn(),
  saveSettings: vi.fn(),
  closeWindow: vi.fn(),
  restartApp: vi.fn(),
  selectDirectory: vi.fn(),
  setWindowVisible: vi.fn().mockResolvedValue(undefined),
  setWindowAlwaysOnTop: vi.fn().mockResolvedValue(undefined),
  getAvatarWindowBounds: vi.fn().mockResolvedValue(null),
  resolveLocalPath: vi.fn((p: string) => `file://${p}`),
  getLogHistory: vi.fn().mockResolvedValue([]),
  listLogDates: vi.fn().mockResolvedValue([]),
  readLogs: vi.fn().mockResolvedValue({ records: [], next_before: null }),
  onLogMessage: vi.fn(() => vi.fn()),
  checkModelCached: vi.fn().mockResolvedValue(true),
  downloadModel: vi.fn(() => vi.fn()),
  twitchStartAuth: vi.fn(),
  twitchGetAuthStatus: vi.fn().mockResolvedValue(false),
  twitchClearAuth: vi.fn(),
  twitchTestEvent: vi.fn(),
  twitchTestOverlay: vi.fn(),
  selectOverlayAsset: vi.fn(),
  getTwitchStatus: vi.fn().mockResolvedValue({ initialized: false }),
  onTwitchAuthStatus: vi.fn(() => vi.fn()),
  openTrainingWindow: vi.fn(),
  onProfilesUpdated: vi.fn(() => vi.fn()),
});

const json = (body: unknown) => ({ ok: true, status: 200, json: async () => body });

export const fetchMock = vi.fn(async (input: string, _init?: unknown) => {
  const url = String(input);
  if (url.includes('generativelanguage')) return json({ models: [{ name: 'models/m-one' }, { name: 'models/m-two' }] });
  if (url.includes('api.openai.com')) return json({ data: [{ id: 'o-one' }, { id: 'o-two' }] });
  if (url.includes('texttospeech.googleapis')) {
    return json({ voices: [{ name: 'ja-JP-A', ssmlGender: 'FEMALE' }] });
  }
  if (url.endsWith('/speakers')) return json([{ name: 'spk', styles: [{ id: 5, name: 'normal' }] }]);
  if (url.endsWith('/tts/voices')) {
    return json({ voices: [{ name: 'v-one', path: '/v/v-one.voice.gguf', size_bytes: 2048 }] });
  }
  if (url.endsWith('/config/mic-devices')) return json([{ value: 'mic-2', label: 'USB Mic' }]);
  if (url.endsWith('/training/profiles')) return json([]);
  if (url.includes('/speech/status')) return json({ ready: true, models: [] });
  if (url.endsWith('-html-path')) {
    const page = url.split('/config/')[1].replace('-html-path', '');
    return json({ file_uri: `file:///tmp/${page}.html` });
  }
  return json({});
});

export const DEFAULTS = yaml.load(
  readFileSync(resolve(__dirname, '../../../configs/settings.default.yaml'), 'utf8')
) as Json;

export const merge = (base: any, patch: any): any => {
  if (!patch || typeof patch !== 'object' || Array.isArray(patch)) return patch;
  const out: Json = { ...(base && typeof base === 'object' ? base : {}) };
  for (const [k, v] of Object.entries(patch)) out[k] = merge(out[k], v);
  return out;
};

const COMMON: Json = {
  llm: { providers: { gemini: { api_key: 'k-gemini' }, openai: { api_key: 'k-openai' } } },
  avatars: { ai: { chroma_key_enabled: true }, user: { chroma_key_enabled: true } },
  twitch: { tts: { enabled: false, voice: '' } },
};

const SCENARIOS: Record<string, Json> = {
  base: {
    llm: { provider: 'gemini' },
    stt: { provider: 'speech_cpp', fallback: { provider: '' } },
    tts: { provider: 'speech_cpp' },
    vad: { engine: 'energy' },
  },
  cloud: {
    llm: { provider: 'openai', fallback: { provider: 'gemini', providers: { gemini: { api_key: 'k-fb' } } } },
    stt: { provider: 'google', fallback: { provider: 'azure' } },
    tts: { provider: 'voicevox' },
  },
  local: {
    llm: { provider: 'local', fallback: { provider: 'local' } },
    stt: { provider: 'azure' },
    tts: { provider: 'aivisspeech' },
  },
  gtts: { tts: { provider: 'google', providers: { google: { api_key: 'k-tts' } } } },
};

export const settingsFor = (scenario: string): Json =>
  structuredClone(merge(merge(DEFAULTS, COMMON), SCENARIOS[scenario]));
