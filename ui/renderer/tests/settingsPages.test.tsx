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

  const credentials = (secret: string) => base({ twitch: { client_id: 'id', client_secret: secret } });

  it('folds the credentials away only while connected and complete', async () => {
    vi.mocked(api.twitchGetAuthStatus).mockResolvedValue(true);
    const { container, unmount } = render(<StreamPage {...props(credentials('secret'))} />);
    await screen.findByText('認証済み');
    await waitFor(() => expect(container.querySelector('details')!.open).toBe(false));
    unmount();

    const second = render(<StreamPage {...props(credentials(''))} />);
    await screen.findByText('認証済み');
    expect(second.container.querySelector('details')!.open).toBe(true);
  });

  it('keeps the secret field in place while it is being retyped', async () => {
    vi.mocked(api.twitchGetAuthStatus).mockResolvedValue(true);
    const p = props(credentials(''));
    const { container, rerender } = render(<StreamPage {...p} />);
    await screen.findByText('認証済み');
    const field = screen.getByPlaceholderText('Twitch App Client Secret');
    rerender(<StreamPage {...p} settings={credentials('n') as never} />);
    expect(field.isConnected).toBe(true);
    expect(container.querySelector('details')!.open).toBe(true);
  });

  it('adds the port to the file URLs, and falls back to HTTP without them', async () => {
    const { unmount } = render(<StreamPage {...props(base({ app: { port: 9000 } }))} />);
    await screen.findByText('file:///tmp/obs-events.html?port=9000');
    unmount();

    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false, json: async () => ({}) })));
    render(<StreamPage {...props(base())} />);
    expect(screen.getByText('http://127.0.0.1:8676/config/obs-events.html')).toBeInTheDocument();
    expect(screen.getByText('http://127.0.0.1:8676/config/obs-comments.html')).toBeInTheDocument();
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

  describe('while speech.cpp downloads', () => {
    let signals: AbortSignal[] = [];

    /** speech.cpp is not installed, and a download never finishes. */
    beforeEach(() => {
      signals = [];
      vi.stubGlobal(
        'fetch',
        vi.fn(async (url: string, init?: { signal?: AbortSignal }) => {
          if (String(url).includes('/speech/install')) {
            signals.push(init!.signal!);
            return { ok: true, status: 200, body: new ReadableStream() };
          }
          if (String(url).includes('/speech/status')) {
            return {
              ok: true,
              json: async () => ({ ready: false, platform_supported: true, binary_installed: false, models: [] }),
            };
          }
          return fetchMock(url);
        })
      );
    });

    const openSetup = async () => {
      vi.mocked(api.getSettings).mockResolvedValue(base() as never);
      vi.mocked(api.getDefaultSettings).mockResolvedValue(DEFAULTS as never);
      render(<Settings />);
      await waitFor(() => expect(screen.queryByText(/ローディング/)).toBeNull());
      fireEvent.click(screen.getByRole('button', { name: 'セットアップ' }));
      await waitFor(() => expect(screen.getAllByRole('button', { name: 'ダウンロード' })).toHaveLength(2));
    };

    /** 0 is the recognition card, 1 the synthesis card. */
    const download = async (index: number) => {
      fireEvent.click(screen.getAllByRole('button', { name: 'ダウンロード' })[index]);
      await waitFor(() => expect(signals).toHaveLength(1));
    };

    it('goes on after leaving the page', async () => {
      await openSetup();
      await download(1);
      fireEvent.click(screen.getByRole('button', { name: 'ログ' }));
      expect(signals[0].aborted).toBe(false);
    });

    it('goes on while the port field is edited', async () => {
      await openSetup();
      await download(1);
      fireEvent.change(screen.getByLabelText(/WebSocketポート番号/), { target: { value: '867' } });
      expect(signals[0].aborted).toBe(false);
    });

    it('blocks the other card, and frees it when its own card goes away', async () => {
      await openSetup();
      await download(1);
      const other = () => screen.getAllByRole('button', { name: 'ダウンロード' })[0];
      await waitFor(() => expect(other()).toBeDisabled());
      fireEvent.keyDown(screen.getByRole('combobox', { name: '合成エンジン' }), { key: 'ArrowDown' });
      fireEvent.keyDown(await screen.findByRole('option', { name: /VOICEVOX/ }), { key: 'Enter' });
      await waitFor(() => expect(other()).not.toBeDisabled());
    });
  });

  it('keeps talking to the running server while the port is being changed', async () => {
    vi.mocked(api.getSettings).mockResolvedValue(base() as never);
    vi.mocked(api.getDefaultSettings).mockResolvedValue(DEFAULTS as never);
    render(<Settings />);
    await waitFor(() => expect(screen.queryByText(/ローディング/)).toBeNull());
    fireEvent.click(screen.getByRole('button', { name: 'セットアップ' }));
    await screen.findByText('speech.cpp STT ランタイム');
    fetchMock.mockClear();

    fireEvent.change(screen.getByLabelText(/WebSocketポート番号/), { target: { value: '9999' } });
    fireEvent.click(screen.getByRole('button', { name: 'ログ' }));
    fireEvent.click(screen.getByRole('button', { name: 'セットアップ' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(fetchMock.mock.calls.filter(([u]) => String(u).includes(':9999/speech'))).toEqual([]);
  });

  it('rechecks what is installed when the page is opened again', async () => {
    vi.mocked(api.getSettings).mockResolvedValue(base() as never);
    vi.mocked(api.getDefaultSettings).mockResolvedValue(DEFAULTS as never);
    render(<Settings />);
    await waitFor(() => expect(screen.queryByText(/ローディング/)).toBeNull());
    const sttChecks = () => fetchMock.mock.calls.filter(([u]) => String(u).includes('model=haas')).length;

    fireEvent.click(screen.getByRole('button', { name: 'セットアップ' }));
    await screen.findByText('speech.cpp STT ランタイム');
    const before = sttChecks();
    fireEvent.click(screen.getByRole('button', { name: 'ログ' }));
    fireEvent.click(screen.getByRole('button', { name: 'セットアップ' }));
    await waitFor(() => expect(sttChecks()).toBeGreaterThan(before));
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
