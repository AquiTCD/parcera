/**
 * Behaviour of the settings pages. Which setting sits where, and what it writes,
 * is pinned by settingsInventory.test.tsx.
 */
import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';

vi.mock('@tauri-apps/api/event', () => ({ listen: vi.fn(async () => () => {}) }));
vi.mock('@/lib/api', async () => ({ api: (await import('./settingsMocks')).apiMock() }));

import { Settings } from '../components/Settings';
import { SituationPage } from '../components/pages/SituationPage';
import { CharacterPage } from '../components/pages/CharacterPage';
import { StreamPage } from '../components/pages/StreamPage';
import { SetupPage } from '../components/pages/SetupPage';
import { LogsPage } from '../components/pages/LogsPage';
import { api } from '../lib/api';
import { DEFAULTS, fetchMock, merge, settingsFor, type Json } from './settingsMocks';

Element.prototype.scrollIntoView = () => {};
Element.prototype.hasPointerCapture = () => false;
Element.prototype.releasePointerCapture = () => {};

const props = (settings: Json) => ({
  settings: settings as never,
  defaultSettings: DEFAULTS as never,
  updateRoot: vi.fn(),
  updateNested: vi.fn(),
  updateProvider: vi.fn(),
  updateTTSSettings: vi.fn(),
  updateTwitchTTSSettings: vi.fn(),
  setStatus: vi.fn(),
  handleSelectDir: vi.fn(),
  onNavigate: vi.fn(),
});

const base = (patch: Json = {}) => merge(settingsFor('base'), patch) as Json;

beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal('fetch', fetchMock);
  vi.mocked(api.twitchGetAuthStatus).mockResolvedValue(false);
  vi.mocked(api.getTwitchStatus).mockResolvedValue({ initialized: false } as never);
  vi.mocked(api.onTwitchAuthStatus).mockImplementation(() => vi.fn());
});

afterEach(() => cleanup());

describe('シチュエーション', () => {
  const presets = [
    { id: 'sf6', title: 'スト6配信', content: 'スト6の知識' },
    { id: 'gta', title: 'GTA配信', content: 'GTAの知識' },
  ];
  const withPresets = (knowledge: string) =>
    base({ knowledge, active_knowledge_preset_id: 'sf6', knowledge_presets: presets });

  it('asks for the API key only while the AI service in use has none', () => {
    const p = props(base({ llm: { providers: { gemini: { api_key: '' } } } }));
    const { unmount } = render(<SituationPage {...p} />);
    expect(screen.getByText(/AI の API キーが必要です/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /セットアップで設定する/ }));
    expect(p.onNavigate).toHaveBeenCalledWith('setup');
    unmount();

    render(<SituationPage {...props(base())} />);
    expect(screen.queryByText(/AI の API キーが必要です/)).toBeNull();
    cleanup();

    render(<SituationPage {...props(base({ llm: { provider: 'local' } }))} />);
    expect(screen.queryByText(/AI の API キーが必要です/)).toBeNull();
  });

  it('switches the text together with the preset', () => {
    const p = props(withPresets('スト6の知識'));
    render(<SituationPage {...p} />);
    fireEvent.click(screen.getByRole('combobox', { name: '知識プリセット' }));
    fireEvent.click(screen.getByRole('option', { name: 'GTA配信' }));
    expect(p.updateRoot).toHaveBeenCalledWith('active_knowledge_preset_id', 'gta');
    expect(p.updateRoot).toHaveBeenCalledWith('knowledge', 'GTAの知識');
  });

  it('creates a preset from the current text', () => {
    const p = props(base({ knowledge: '新規ゲーム知識', active_knowledge_preset_id: '', knowledge_presets: [] }));
    render(<SituationPage {...p} />);
    fireEvent.change(screen.getByPlaceholderText('プリセット名を入力（例: 雑談配信 / ゲーム攻略）'), {
      target: { value: 'スト6配信' },
    });
    fireEvent.click(screen.getByRole('button', { name: '現在の内容で新規作成' }));
    expect(p.updateRoot).toHaveBeenCalledWith(
      'knowledge_presets',
      [expect.objectContaining({ title: 'スト6配信', content: '新規ゲーム知識' })]
    );
    expect(screen.getByText('✓ 「スト6配信」を作成しました')).toBeInTheDocument();
  });

  it('overwrites only when the text changed, and deletes', () => {
    const p = props(withPresets('スト6の知識'));
    const { rerender } = render(<SituationPage {...p} />);
    expect(screen.getByRole('button', { name: 'スト6配信 に上書き' })).toBeDisabled();

    rerender(<SituationPage {...p} settings={withPresets('編集後') as never} />);
    expect(screen.getByText('未保存の変更あり')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'スト6配信 に上書き' }));
    expect(p.updateRoot).toHaveBeenCalledWith('knowledge_presets', [
      { id: 'sf6', title: 'スト6配信', content: '編集後' },
      presets[1],
    ]);

    fireEvent.click(screen.getByRole('button', { name: '削除' }));
    expect(p.updateRoot).toHaveBeenCalledWith('knowledge_presets', [presets[1]]);
    expect(p.updateRoot).toHaveBeenCalledWith('active_knowledge_preset_id', '');
  });
});

describe('キャラクター', () => {
  const speech = (extra: Json = {}) =>
    base({ tts: { provider: 'speech_cpp', providers: { speech_cpp: { voice: 'v-one' } }, ...extra } });

  it('offers tag chips when creating a voice', async () => {
    render(<CharacterPage {...props(speech())} />);
    fireEvent.click(await screen.findByText('新規作成'));
    expect(screen.getByText('テンションタグ（複数選択OK）: [excited, bright]')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '落ち着き' }));
    expect(screen.getByText('テンションタグ（複数選択OK）: [excited, bright, calm]')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '元気' }));
    expect(screen.getByText('テンションタグ（複数選択OK）: [bright, calm]')).toBeInTheDocument();
  });

  it('previews the voice and speaks a test line', async () => {
    render(<CharacterPage {...props(speech())} />);
    fireEvent.click(await screen.findByRole('button', { name: '試聴' }));
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        'http://127.0.0.1:8676/tts/voices/test',
        expect.objectContaining({ method: 'POST', body: expect.stringContaining('"voice":"v-one"') })
      )
    );
    fireEvent.change(screen.getByPlaceholderText('テスト発話テキスト'), { target: { value: 'カスタム発話テスト' } });
    fireEvent.click(screen.getByRole('button', { name: 'AI 発話テスト' }));
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        'http://127.0.0.1:8676/tts/test-ai-speech',
        expect.objectContaining({ method: 'POST', body: expect.stringContaining('"text":"カスタム発話テスト"') })
      )
    );
  });

  it('shows thinking level and training profiles according to the AI service', () => {
    const { unmount } = render(<CharacterPage {...props(base())} />);
    expect(screen.getByText('思考レベル')).toBeInTheDocument();
    expect(screen.queryByText('追加学習')).toBeNull();
    unmount();

    render(<CharacterPage {...props(base({ llm: { provider: 'local' } }))} />);
    expect(screen.queryByText('思考レベル')).toBeNull();
    expect(screen.getByRole('button', { name: '作成' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'インポート' })).toBeInTheDocument();
  });
});

describe('配信', () => {
  it('sends a test event through the app, not with fetch', async () => {
    vi.mocked(api.twitchGetAuthStatus).mockResolvedValue(true);
    vi.mocked(api.getTwitchStatus).mockResolvedValue({ session_id: 'ses-123', initialized: true } as never);
    vi.mocked(api.twitchTestEvent).mockResolvedValue({ success: true } as never);
    render(<StreamPage {...props(base())} />);
    const [button] = await screen.findAllByRole('button', { name: 'テスト' });
    fireEvent.click(button);
    await waitFor(() => expect(api.twitchTestEvent).toHaveBeenCalledWith('follow'));
    expect(fetchMock).not.toHaveBeenCalledWith(expect.stringContaining('/twitch/test-event'), expect.anything());
  });

  it('folds the credentials away only while connected and complete', async () => {
    vi.mocked(api.twitchGetAuthStatus).mockResolvedValue(true);
    const filled = base({ twitch: { client_id: 'id', client_secret: 'secret' } });
    const { container, unmount } = render(<StreamPage {...props(filled)} />);
    await screen.findByText('認証済み');
    expect(container.querySelector('details summary')?.textContent).toContain('Client ID');
    unmount();

    render(<StreamPage {...props(base({ twitch: { client_id: 'id', client_secret: '' } }))} />);
    await screen.findByText('認証済み');
    expect(screen.queryByText(/Client ID \/ Client Secret を表示/)).toBeNull();
  });

  it('keeps reading aloud off without speech.cpp, but not the on-screen comments', () => {
    const p = props(base({ tts: { provider: 'voicevox' } }));
    render(<StreamPage {...p} />);
    expect(screen.getByText(/コメント読み上げは、声の合成エンジンが/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'テスト読み上げ' })).toBeDisabled();
    fireEvent.click(screen.getByRole('switch', { name: 'コメントを画面に表示' }));
    expect(p.updateNested).toHaveBeenCalledWith('twitch', 'show_comments', false);
  });

  it('tests reading aloud with the values on screen, without Twitch auth', async () => {
    render(<StreamPage {...props(base({ twitch: { tts: { enabled: true, voice: 'reader' } } }))} />);
    fireEvent.click(screen.getByRole('button', { name: 'テスト読み上げ' }));
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        'http://127.0.0.1:8676/twitch/test-tts',
        expect.objectContaining({ method: 'POST', body: expect.stringContaining('"settings_override"') })
      )
    );
  });

  it('lists all four OBS URLs and copies the one shown', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText } });
    render(<StreamPage {...props(base())} />);
    await screen.findByText('file:///tmp/obs-comments.html');
    expect(screen.getByText('file:///tmp/obs-events.html')).toBeInTheDocument();
    expect(screen.getByText('file:///tmp/obs.html?type=ai')).toBeInTheDocument();
    expect(screen.getByText('file:///tmp/obs.html?type=user')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'コメントの URL をコピー' }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith('file:///tmp/obs-comments.html'));
  });
});

describe('セットアップ', () => {
  it('asks a local model for a token limit instead of an API key', () => {
    render(<SetupPage {...props(base({ llm: { provider: 'local' }, stt: { provider: 'speech_cpp' } }))} />);
    expect(screen.queryByText('APIキー')).toBeNull();
    expect(screen.getByText('最大出力トークン数')).toBeInTheDocument();
  });

  it('shows fallback fields only once a fallback is chosen', () => {
    const { unmount } = render(<SetupPage {...props(base())} />);
    expect(screen.queryByText('復帰チェック間隔（時間）')).toBeNull();
    unmount();

    const fallback = {
      llm: { fallback: { provider: 'openai', cooldown_seconds: 10800, providers: { openai: { api_key: 'fb-key' } } } },
    };
    render(<SetupPage {...props(base(fallback))} />);
    expect(screen.getByDisplayValue('3')).toBeInTheDocument();
    expect(screen.getByDisplayValue('fb-key')).toBeInTheDocument();
  });

  it('stays mounted after leaving, so a download is not cancelled', async () => {
    const stop = vi.fn();
    vi.mocked(api.checkModelCached).mockResolvedValue(false as never);
    vi.mocked(api.downloadModel).mockReturnValue(stop as never);
    vi.mocked(api.getSettings).mockResolvedValue(base({ llm: { provider: 'local' } }) as never);
    vi.mocked(api.getDefaultSettings).mockResolvedValue(DEFAULTS as never);
    render(<Settings />);
    await waitFor(() => expect(screen.queryByText(/ローディング/)).toBeNull());

    fireEvent.click(screen.getByRole('button', { name: 'セットアップ' }));
    fireEvent.click(await screen.findByRole('button', { name: /ダウンロード/ }));
    expect(api.downloadModel).toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'ログ' }));
    expect(stop).not.toHaveBeenCalled();
  });
});

describe('ログ', () => {
  it('shows records and no longer offers the GPU switch', async () => {
    const record = { ts: '2026-01-01T00:00:00+09:00', level: 'INFO', cat: 'conversation', src: 'x', msg: 'こんにちは' };
    vi.mocked(api.readLogs).mockResolvedValueOnce({ records: [record], next_before: null } as never);
    render(<LogsPage {...props(base())} />);
    expect(await screen.findByText('こんにちは')).toBeInTheDocument();
    expect(screen.queryByText(/GPUアクセラレーション/)).toBeNull();
  });
});
