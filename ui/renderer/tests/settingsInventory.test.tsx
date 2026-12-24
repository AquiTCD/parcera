/**
 * Every setting on the settings screen, pinned to its page, its control and the
 * config path it writes. Each row renders the real <Settings />, operates the
 * control, saves, and checks that the path changed in what gets saved.
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import yaml from 'js-yaml';

vi.mock('@tauri-apps/api/event', () => ({ listen: vi.fn(async () => () => {}) }));

vi.mock('@/lib/api', () => ({
  api: {
    platform: 'darwin',
    getSettings: vi.fn(),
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
  },
}));

import { Settings } from '../components/Settings';
import { api } from '../lib/api';
import { getDefaultsForTab } from '../components/settings/restoreDefaults';

Element.prototype.scrollIntoView = () => {};
Element.prototype.hasPointerCapture = () => false;
Element.prototype.releasePointerCapture = () => {};

const json = (body: unknown) => ({ ok: true, status: 200, json: async () => body });

const fetchMock = vi.fn(async (input: string) => {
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
  return json({});
});

type Json = Record<string, any>;

const DEFAULTS = yaml.load(
  readFileSync(resolve(__dirname, '../../../configs/settings.default.yaml'), 'utf8')
) as Json;

const merge = (base: any, patch: any): any => {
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

type Op = 'text' | 'number' | 'toggle' | 'slide' | { pick: RegExp };

interface Row {
  path: string;
  page: string;
  label: string;
  op: Op;
  nth?: number;
  scenario?: string;
  by?: 'label' | 'placeholder';
}

const CONTROL = 'input:not([type="hidden"]),textarea,[role="switch"],[role="combobox"],[role="slider"]';

/** The control that belongs to a label: the first one inside the closest wrapper that has any. */
function controlFor(row: Row): HTMLElement {
  if (row.by === 'placeholder') return screen.getAllByPlaceholderText(row.label)[row.nth ?? 0];
  let el: HTMLElement | null = screen.getAllByText(row.label)[row.nth ?? 0];
  while (el && !el.querySelector(CONTROL)) el = el.parentElement;
  return el!.querySelector<HTMLElement>(CONTROL)!;
}

const operate = async (row: Row) => {
  // Until the voice list arrives a picker has no control of its own, and the
  // lookup would climb to a neighbouring one.
  await waitFor(() => expect(screen.queryByText(/まだボイスがありません/)).toBeNull());
  const control = await waitFor(() => {
    const found = controlFor(row);
    expect(found).not.toBeNull();
    expect(found).not.toBeDisabled();
    return found;
  });
  const { op } = row;
  if (op === 'text') fireEvent.change(control, { target: { value: 'changed-value' } });
  else if (op === 'number') fireEvent.change(control, { target: { value: '7' } });
  else if (op === 'toggle') fireEvent.click(control);
  else if (op === 'slide') {
    const atMax = control.getAttribute('aria-valuenow') === control.getAttribute('aria-valuemax');
    fireEvent.keyDown(control, { key: atMax ? 'ArrowLeft' : 'ArrowRight' });
  } else {
    fireEvent.keyDown(control, { key: 'ArrowDown' });
    fireEvent.keyDown(await screen.findByRole('option', { name: op.pick }), { key: 'Enter' });
  }
};

const at = (obj: any, path: string) => path.split('.').reduce((o, k) => o?.[k], obj);

export const open = async (scenario: string, page: string) => {
  vi.mocked(api.getSettings).mockResolvedValue(settingsFor(scenario) as never);
  render(<Settings />);
  await waitFor(() => expect(screen.queryByText(/ローディング/)).not.toBeInTheDocument());
  fireEvent.click(screen.getByRole('button', { name: page }));
};

export const save = async (): Promise<Json> => {
  fireEvent.click(screen.getByRole('button', { name: '保存する' }));
  await waitFor(() => expect(api.saveSettings).toHaveBeenCalled());
  return vi.mocked(api.saveSettings).mock.calls[0][0] as unknown as Json;
};

const C = 'キャラクター';
const M = 'マイク・入力';
const I = '連携';
const A = '詳細設定';
const D = '開発者';

export const ROWS: Row[] = [
  // profile
  { path: 'ai_profile.name', page: C, label: '名前', op: 'text' },
  { path: 'ai_profile.species', page: C, label: '種族', op: 'text' },
  { path: 'ai_profile.gender', page: C, label: '性別', op: 'text' },
  { path: 'ai_profile.personality', page: C, label: '性格', op: 'text' },
  { path: 'ai_profile.tone', page: C, label: '口調', op: 'text' },
  { path: 'ai_profile.first_person', page: C, label: '一人称', op: 'text' },
  { path: 'ai_profile.hobbies', page: C, label: '趣味', op: 'text' },
  { path: 'knowledge', page: C, label: '例: 今日の配信テーマや、AIに覚えておいてほしいルール・攻略メモなど', by: 'placeholder', op: 'text' },
  { path: 'user_profile.name', page: C, label: 'あなたの名前', op: 'text' },
  { path: 'user_profile.calling', page: C, label: 'AIからの呼び方', op: 'text' },
  { path: 'user_profile.gender', page: C, label: '性別', nth: 1, op: 'text' },
  { path: 'user_profile.mode', page: C, label: '対話モード', op: { pick: /会話（チャット/ } },
  { path: 'response_sensitivity', page: C, label: '反応頻度', op: { pick: /高（よく/ } },
  { path: 'llm.providers.gemini.temperature', page: C, label: 'Temperature', op: 'slide' },

  // voice
  { path: 'tts.provider', page: C, label: 'TTSプロバイダー', op: { pick: /VOICEVOX/ } },
  { path: 'tts.providers.speech_cpp.voice', page: C, label: '固定ボイス (.voice.gguf)', op: { pick: /v-one/ } },
  { path: 'tts.settings.speedScale', page: C, label: '話速', op: 'slide' },
  { path: 'tts.providers.google.voice', page: C, label: '音声モデル', scenario: 'gtts', op: { pick: /ja-JP-A/ } },
  { path: 'tts.providers.google.speaking_rate', page: C, label: '話速 (Speaking Rate)', scenario: 'gtts', op: 'slide' },
  { path: 'tts.providers.google.pitch', page: C, label: 'ピッチ (Pitch)', scenario: 'gtts', op: 'slide' },
  { path: 'tts.providers.google.volume_gain_db', page: C, label: '音量ゲイン (Volume Gain dB)', scenario: 'gtts', op: 'slide' },
  { path: 'tts.providers.voicevox.speaker_id', page: C, label: 'キャラクター（音声モデル）', scenario: 'cloud', op: { pick: /spk/ } },
  { path: 'tts.providers.aivisspeech.style_id', page: C, label: 'キャラクター（音声モデル）', scenario: 'local', op: { pick: /spk/ } },
  { path: 'tts.settings.speedScale', page: C, label: '話速', scenario: 'local', op: 'slide' },
  { path: 'tts.settings.intonationScale', page: C, label: '抑揚', scenario: 'local', op: 'slide' },
  { path: 'tts.settings.pitchScale', page: C, label: 'ピッチ', scenario: 'local', op: 'slide' },
  { path: 'tts.settings.volumeScale', page: C, label: '出力音量', scenario: 'local', op: 'slide' },
  { path: 'tts.settings.tempoDynamicsScale', page: C, label: '話速の緩急', scenario: 'local', op: 'slide' },

  // avatar
  { path: 'avatars.ai.assets_dir', page: C, label: 'AIアバター パス', op: 'text' },
  { path: 'avatars.user.assets_dir', page: C, label: 'USERアバター パス', op: 'text' },
  { path: 'avatars.ai.flip_horizontal', page: C, label: '左右反転する', op: 'toggle' },
  { path: 'avatars.user.flip_horizontal', page: C, label: '左右反転する', nth: 1, op: 'toggle' },
  { path: 'avatars.ai.chroma_key_enabled', page: C, label: '背景透過（クロマキー）', op: 'toggle' },
  { path: 'avatars.user.chroma_key_enabled', page: C, label: '背景透過（クロマキー）', nth: 1, op: 'toggle' },
  { path: 'avatars.ai.chroma_key_color', page: C, label: 'クロマキー色', op: { pick: /ブルーバック/ } },
  { path: 'avatars.user.chroma_key_color', page: C, label: 'クロマキー色', nth: 1, op: { pick: /ブルーバック/ } },
  { path: 'app.windows.ai.visible', page: C, label: 'アバターウィンドウを表示する', op: 'toggle' },
  { path: 'app.windows.user.visible', page: C, label: 'アバターウィンドウを表示する', nth: 1, op: 'toggle' },
  { path: 'app.windows.ai.alwaysOnTop', page: C, label: '常に最前面に表示する', op: 'toggle' },
  { path: 'app.windows.ai.locked', page: C, label: '起動時にウィンドウ位置をロックする', op: 'toggle' },
  { path: 'app.windows.ai.x', page: C, label: 'X座標', op: 'number' },
  { path: 'app.windows.ai.y', page: C, label: 'Y座標', op: 'number' },
  { path: 'app.windows.ai.width', page: C, label: '幅', op: 'number' },
  { path: 'app.windows.ai.height', page: C, label: '高さ', op: 'number' },
  { path: 'app.windows.ai.control_corner', page: C, label: '操作ボタンの表示位置', op: { pick: /左上/ } },
  { path: 'avatars.breathe_scale', page: C, label: '呼吸のスケーリング幅', op: 'number' },
  { path: 'avatars.breathe_amplitude', page: C, label: '呼吸の上下動幅 (px)', op: 'number' },
  { path: 'avatars.breathe_duration', page: C, label: '呼吸の周期基準 (ms)', op: 'number' },

  // microphone
  { path: 'app.mic_device_id', page: M, label: '使用するマイク', op: { pick: /USB Mic/ } },
  { path: 'vad.start_muted', page: M, label: '起動時ミュート', op: 'toggle' },
  { path: 'vad.engine', page: M, label: '発話の検出方法', op: { pick: /Silero VAD/ } },
  { path: 'vad.shadow_silero', page: M, label: 'Silero の判定も裏でログに記録する（比較用）', op: 'toggle' },
  { path: 'vad.volume_db_threshold', page: M, label: '音量閾値 (dB)', op: 'slide' },
  { path: 'vad.silence_duration_threshold', page: M, label: '発話終了判定の無音時間 (秒)', op: 'number' },
  { path: 'vad.max_duration', page: M, label: '最大録音時間 (秒)', op: 'number' },
  { path: 'merge_request_threshold', page: M, label: '発話の結合待機時間 (秒)', op: 'number' },
  { path: 'stt.ignore_sentences', page: M, label: '無視するフレーズ', op: 'text' },

  // Twitch
  { path: 'twitch.enabled', page: I, label: 'Twitch連携を有効にする', op: 'toggle' },
  { path: 'twitch.client_id', page: I, label: 'Client ID', op: 'text' },
  { path: 'twitch.client_secret', page: I, label: 'Client Secret', op: 'text' },
  { path: 'twitch.react_to_follow', page: I, label: 'フォローに反応する', op: 'toggle' },
  { path: 'twitch.react_to_subscribe', page: I, label: 'サブスクライブに反応する', op: 'toggle' },
  { path: 'twitch.react_to_raid', page: I, label: 'レイドに反応する', op: 'toggle' },
  { path: 'twitch.react_to_bits', page: I, label: 'ビッツに反応する', op: 'toggle' },
  { path: 'twitch.wake_word', page: I, label: 'Wake Word（正規表現）', op: 'text' },
  { path: 'twitch.ignored_users', page: I, label: '無視するユーザー', op: 'text' },
  { path: 'twitch.ng_words', page: I, label: 'NGワード（正規表現・カンマ区切り）', op: 'text' },
  { path: 'twitch.response_speed', page: I, label: '反応までの待ち時間', op: { pick: /長め/ } },
  { path: 'twitch.user_cooldown', page: I, label: '同一ユーザーのクールダウン（秒）', op: 'number' },
  { path: 'twitch.global_cooldown', page: I, label: '全体のクールダウン（秒）', op: 'number' },
  { path: 'twitch.max_queue_size', page: I, label: 'キューの最大数', op: 'number' },
  { path: 'twitch.queue_expiry_seconds', page: I, label: 'メッセージの有効期限（秒）', op: 'number' },
  // comments
  { path: 'twitch.show_comments', page: I, label: 'コメントを画面に表示', op: 'toggle' },
  { path: 'twitch.comment_start', page: I, label: 'コメントの並び', op: { pick: /下から/ } },
  { path: 'twitch.comment_background', page: I, label: '背景の濃さ', op: 'slide' },
  { path: 'twitch.comment_font_size', page: I, label: 'コメントの文字サイズ', op: 'slide' },
  { path: 'twitch.tts.enabled', page: I, label: 'コメント読み上げ', op: 'toggle' },
  { path: 'twitch.tts.voice', page: I, label: '読み上げボイス (.voice.gguf)', op: { pick: /v-one/ } },
  { path: 'twitch.tts.output_mode', page: I, label: '出力先モード', op: { pick: /本体のみ/ } },
  { path: 'twitch.tts.speed', page: I, label: '話速', op: 'slide' },
  { path: 'twitch.tts.read_user_name', page: I, label: 'ユーザー名を読む', op: 'toggle' },
  { path: 'twitch.tts.replace_urls', page: I, label: 'URL を省略置換', op: 'toggle' },
  { path: 'twitch.tts.ignore_commands', page: I, label: '! コマンドを除外', op: 'toggle' },
  { path: 'twitch.tts.strip_emotes', page: I, label: 'エモートを除去', op: 'toggle' },
  { path: 'twitch.tts.name_format', page: I, label: '名前フォーマット', op: 'text' },
  { path: 'twitch.tts.url_replacement', page: I, label: 'URL 置換テキスト', op: 'text' },
  { path: 'twitch.tts.max_chars', page: I, label: '最大文字数（0=無制限）', op: 'number' },
  { path: 'twitch.tts.truncation_suffix', page: I, label: '文字数超過サフィックス', op: 'text' },
  { path: 'twitch.tts.max_queue_size', page: I, label: '読み上げキュー上限（0=無制限）', op: 'number' },
  // event effects
  { path: 'twitch.overlay.volume', page: I, label: '効果音の音量', op: 'slide' },
  { path: 'twitch.overlay.duration_seconds', page: I, label: '表示時間（秒）', op: 'slide' },
  { path: 'twitch.overlay.text_position', page: I, label: '文字の高さ（0=上、100=下）', op: 'slide' },
  { path: 'twitch.overlay.text_size', page: I, label: '文字サイズ（ソースに対する割合）', op: 'slide' },
  { path: 'twitch.overlay.text_color', page: I, label: '文字の色', op: 'text' },
  { path: 'twitch.overlay.events.follow.enabled', page: I, label: '表示する', op: 'toggle' },
  { path: 'twitch.overlay.events.follow.message', page: I, label: 'メッセージ（{name} {viewers} {months} {count}）', op: 'text' },
  { path: 'twitch.overlay.events.follow.sound', page: I, label: '効果音', op: { pick: /キラキラ/ } },
  { path: 'twitch.overlay.events.follow.transition', page: I, label: 'トランジション', op: { pick: /下からスライド/ } },

  // LLM
  { path: 'llm.provider', page: A, label: 'プロバイダー', op: { pick: /OpenAI/ } },
  { path: 'llm.providers.gemini.api_key', page: A, label: 'APIキー', op: 'text' },
  { path: 'llm.providers.gemini.model', page: A, label: 'モデル', op: { pick: /m-two/ } },
  { path: 'llm.providers.gemini.thinking_level', page: A, label: '思考レベル', op: { pick: /high（/ } },
  { path: 'llm.providers.gemini.option_split_threshold', page: A, label: '文章の分割文字数', op: 'number' },
  { path: 'llm.providers.gemini.persist_history', page: A, label: '会話履歴を保持', op: 'toggle' },
  { path: 'llm.providers.local.model', page: A, label: 'モデル', scenario: 'local', op: { pick: /Qwen3.5 4B/ } },
  { path: 'llm.providers.local.max_tokens', page: A, label: '最大出力トークン数', scenario: 'local', op: 'number' },
  // LLM fallback
  { path: 'llm.fallback.provider', page: A, label: 'フォールバック先プロバイダー', op: { pick: /OpenAI/ } },
  { path: 'llm.fallback.cooldown_seconds', page: A, label: '復帰チェック間隔（時間）', scenario: 'cloud', op: 'number' },
  { path: 'llm.fallback.providers.gemini.api_key', page: A, label: 'APIキー', nth: 1, scenario: 'cloud', op: 'text' },
  { path: 'llm.fallback.providers.gemini.model', page: A, label: 'モデル', nth: 1, scenario: 'cloud', op: { pick: /m-two/ } },
  { path: 'llm.fallback.providers.gemini.thinking_level', page: A, label: '思考レベル', nth: 1, scenario: 'cloud', op: { pick: /high（/ } },
  { path: 'llm.fallback.providers.local.model', page: A, label: 'モデル', nth: 1, scenario: 'local', op: { pick: /Qwen3.5 4B/ } },
  { path: 'llm.fallback.providers.local.max_tokens', page: A, label: '最大出力トークン数', nth: 1, scenario: 'local', op: 'number' },
  // STT
  { path: 'stt.provider', page: A, label: 'プロバイダー', nth: 1, op: { pick: /Azure/ } },
  { path: 'stt.providers.speech_cpp.keywords', page: A, label: 'カスタム語彙（カンマ区切り・最小限推奨）', op: 'text' },
  { path: 'stt.providers.speech_cpp.transcript_mode', page: A, label: '文字起こしモード', op: { pick: /verbatim/ } },
  { path: 'stt.providers.google.api_key', page: A, label: 'APIキー', nth: 2, scenario: 'cloud', op: 'text' },
  { path: 'stt.fallback.provider', page: A, label: 'フォールバック先プロバイダー', nth: 1, op: { pick: /Google Cloud STT/ } },
  { path: 'stt.fallback.cooldown_seconds', page: A, label: '復帰チェック間隔（時間）', nth: 1, scenario: 'cloud', op: 'number' },
  { path: 'stt.fallback.providers.azure.api_key', page: A, label: 'APIキー', nth: 3, scenario: 'cloud', op: 'text' },
  // TTS connection
  { path: 'tts.providers.voicevox.api_url', page: A, label: 'エンジンのAPI URL', scenario: 'cloud', op: 'text' },
  { path: 'tts.providers.voicevox.engine_path', page: A, label: 'エンジン起動パス', scenario: 'cloud', op: 'text' },
  { path: 'tts.providers.google.api_key', page: A, label: 'Google Cloud TTS APIキー', scenario: 'gtts', op: 'text' },

  // app and logs
  { path: 'profile_mode', page: D, label: 'パフォーマンス計測ログを表示（[PERF]）', op: 'toggle' },
  { path: 'log_retention_days', page: D, label: 'ログを残す期間', op: { pick: /90日/ } },
  { path: 'app.port', page: D, label: 'WebSocketポート番号', op: 'number' },
  { path: 'app.ai_audio_sample_rate', page: D, label: '内部音声サンプリングレート (Hz)', op: { pick: /48,000/ } },
  { path: 'avatars.show_debug', page: D, label: 'デバッグ情報表示', op: 'toggle' },
];

const PAGE_IDS: Record<string, string> = {
  [C]: 'character', [M]: 'mic', [I]: 'integration', [A]: 'advanced', [D]: 'developer',
};

const CREDENTIALS = [
  'llm.providers.gemini.api_key', 'llm.providers.openai.api_key',
  'llm.fallback.providers.gemini.api_key', 'llm.fallback.providers.openai.api_key',
  'stt.providers.google.api_key', 'stt.providers.azure.api_key',
  'stt.fallback.providers.google.api_key', 'stt.fallback.providers.azure.api_key',
  'tts.providers.google.api_key', 'tts.providers.speech_cpp.api_key',
  'twitch.client_id', 'twitch.client_secret',
];

/** Settings shown on a page that a reset deliberately leaves alone. */
const KEPT = (path: string) => CREDENTIALS.includes(path) || path.startsWith('app.windows.');

const put = (obj: Json, path: string, value: unknown) => {
  const keys = path.split('.');
  const last = keys.pop()!;
  keys.reduce((o, k) => (o[k] ??= {}), obj)[last] = value;
};

const reset = (page: string, current: Json) =>
  getDefaultsForTab(page, DEFAULTS as never, current as never) as unknown as Json;

describe('section reset', () => {
  it.each(ROWS.filter((r) => !KEPT(r.path)).map((r) => [`${r.path} (${r.scenario ?? 'base'})`, r] as const))(
    'restores %s from its own page only',
    (_, row) => {
      const current = settingsFor(row.scenario ?? 'base');
      put(current, row.path, 'changed');
      for (const page of Object.values(PAGE_IDS)) {
        const expected = page === PAGE_IDS[row.page] ? at(DEFAULTS, row.path) : 'changed';
        expect(at(reset(page, current), row.path), page).toEqual(expected);
      }
    }
  );

  it.each(Object.values(PAGE_IDS))('keeps credentials and hidden settings on %s', (page) => {
    const current = settingsFor('cloud');
    const kept = [
      ...CREDENTIALS,
      'app.windows.ai.visible', 'force_keywords', 'knowledge_presets',
      'llm.providers.local.adapter_path', 'tts.providers.speech_cpp.args',
    ];
    kept.forEach((path) => put(current, path, `mine:${path}`));
    const after = reset(page, current);
    kept.forEach((path) => expect(at(after, path), path).toBe(`mine:${path}`));
  });

  it('deselects the knowledge preset so the default text does not overwrite it', () => {
    const current = settingsFor('base');
    current.active_knowledge_preset_id = 'preset-1';
    expect(reset('character', current).active_knowledge_preset_id).toBe('');
  });

  it('drops the thinking level and adapter when the reset changes the model', () => {
    const current = settingsFor('local');
    put(current, 'llm.providers.local.model', 'other-model');
    put(current, 'llm.providers.local.adapter_path', '/adapters/a');
    put(current, 'llm.providers.local.thinking_level', 'high');
    const local = reset('advanced', current).llm.providers.local;
    expect(local.adapter_path).toBe('');
    expect(local.thinking_level).toBeFalsy();
  });

  it('reports a page it does not know', () => {
    expect(getDefaultsForTab('nope', DEFAULTS as never, settingsFor('base') as never)).toBeNull();
  });
});

beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal('fetch', fetchMock);
  vi.mocked(api.getDefaultSettings).mockResolvedValue(DEFAULTS as never);
  vi.mocked(api.saveSettings).mockResolvedValue({ success: true });
});

afterEach(() => cleanup());

describe('settings inventory', () => {
  it.each(ROWS.map((r) => [`${r.path} (${r.scenario ?? 'base'})`, r] as const))('%s', async (_, row) => {
    const scenario = row.scenario ?? 'base';
    await open(scenario, row.page);
    await operate(row);
    const saved = await save();
    expect(at(saved, row.path)).not.toEqual(at(settingsFor(scenario), row.path));
  });

  it('clears the thinking level when the model changes', async () => {
    const settings = merge(settingsFor('base'), { llm: { providers: { gemini: { thinking_level: 'high' } } } });
    vi.mocked(api.getSettings).mockResolvedValue(settings as never);
    render(<Settings />);
    await waitFor(() => expect(screen.queryByText(/ローディング/)).not.toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: A }));
    await operate({ path: '', page: A, label: 'モデル', op: { pick: /m-two/ } });
    expect((await save()).llm.providers.gemini.thinking_level).toBe('');
  });

  it('registers the picked voice in the speech server arguments too', async () => {
    await open('base', C);
    await operate({ path: '', page: C, label: '固定ボイス (.voice.gguf)', op: { pick: /v-one/ } });
    const speech = (await save()).tts.providers.speech_cpp;
    expect(speech.voice).toBe('v-one');
    expect(speech.args).toContain('v-one=/v/v-one.voice.gguf');
  });
});
