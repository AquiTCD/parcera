/** How the settings screen asks, explains and reports. */
import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup, within, act } from '@testing-library/react';
import { TrainingTab } from '../components/settings/TrainingTab';

vi.mock('@tauri-apps/api/event', () => ({ listen: vi.fn(async () => () => {}) }));
vi.mock('@/lib/api', async () => ({ api: (await import('./settingsMocks')).apiMock() }));

import { Settings } from '../components/Settings';
import { api } from '../lib/api';
import { DEFAULTS, fetchMock, merge, settingsFor, type Json } from './settingsMocks';

Element.prototype.hasPointerCapture = () => false;
Element.prototype.releasePointerCapture = () => {};
const scrollIntoView = vi.fn();
Element.prototype.scrollIntoView = scrollIntoView;

const base = (patch: Json = {}) => merge(settingsFor('base'), patch) as Json;

const open = async (page: string, settings: Json = base()) => {
  vi.mocked(api.getSettings).mockResolvedValue(settings as never);
  render(<Settings />);
  await waitFor(() => expect(screen.queryByText(/ローディング/)).toBeNull());
  fireEvent.click(screen.getByRole('button', { name: page }));
};

const dialog = () => screen.findByRole('alertdialog');
const answer = async (name: string | RegExp) => {
  fireEvent.click(within(await dialog()).getByRole('button', { name }));
  await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
};

/** What the app reports after another window, or the server, wrote the settings. */
const changedElsewhere = (next: Json) =>
  act(() => vi.mocked(api.onSettingsChanged).mock.calls.forEach(([listener]) => listener(next as never)));

const deletes = () =>
  fetchMock.mock.calls.filter(([, init]) => (init as { method?: string } | undefined)?.method === 'DELETE');

beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal('fetch', fetchMock);
  vi.mocked(api.getDefaultSettings).mockResolvedValue(DEFAULTS as never);
  vi.mocked(api.saveSettings).mockResolvedValue({ success: true });
  vi.mocked(api.twitchGetAuthStatus).mockResolvedValue(false);
  vi.mocked(api.getTwitchStatus).mockResolvedValue({ initialized: false } as never);
});

afterEach(() => cleanup());

describe('asking before something is lost', () => {
  it('resets a page only after a yes', async () => {
    await open('キャラクター', base({ ai_profile: { name: '別の名前' } }));
    const reset = () => fireEvent.click(screen.getByRole('button', { name: 'このページを初期値に戻す' }));

    reset();
    await answer('やめる');
    expect(screen.getByDisplayValue('別の名前')).toBeInTheDocument();

    reset();
    await answer('初期値に戻す');
    await waitFor(() => expect(screen.queryByDisplayValue('別の名前')).toBeNull());
  });

  it('deletes a voice only after a yes', async () => {
    await open('キャラクター', base({ tts: { providers: { speech_cpp: { voice: 'v-one' } } } }));
    fireEvent.click(await screen.findByRole('button', { name: '削除' }));
    await answer('やめる');
    expect(deletes()).toEqual([]);

    fireEvent.click(screen.getByRole('button', { name: '削除' }));
    await answer('削除する');
    await waitFor(() => expect(deletes()).toHaveLength(1));
  });

  it('deletes a training profile only after a yes', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: unknown) =>
        String(url).endsWith('/training/profiles')
          ? { ok: true, json: async () => [{ name: 'p1', status_message: '学習済み', needs_train: false }] }
          : fetchMock(url, init)
      )
    );
    await open('キャラクター', base({ llm: { provider: 'local' } }));
    fireEvent.click(await screen.findByTitle('削除'));
    await answer('やめる');
    expect(deletes()).toEqual([]);

    fireEvent.click(screen.getByTitle('削除'));
    await answer('削除する');
    await waitFor(() => expect(deletes()).toHaveLength(1));
  });

  it('keeps the Twitch connection unless the answer is yes', async () => {
    vi.mocked(api.twitchGetAuthStatus).mockResolvedValue(true);
    await open('配信');
    fireEvent.click(await screen.findByRole('button', { name: '連携を解除' }));
    await answer('やめる');
    expect(api.twitchClearAuth).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: '連携を解除' }));
    await answer('解除する');
    await waitFor(() => expect(api.twitchClearAuth).toHaveBeenCalled());
  });

  it('deletes a downloaded model only after a yes', async () => {
    const installed = ['haas-ja-v1.5', 'irodori-v5-pdd4'].map((name) => ({ name, installed: true }));
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: unknown) => {
        const res = await fetchMock(url, init);
        if (!String(url).includes('/speech/status')) return res;
        const model = new URL(String(url)).searchParams.get('model');
        const models = [...installed, { name: model, installed: true }];
        return { ok: true, json: async () => ({ ready: true, binary_installed: true, models }) };
      })
    );
    await open('セットアップ');
    const [remove] = await screen.findAllByRole('button', { name: 'モデル削除' });
    fireEvent.click(remove);
    await answer('やめる');
    expect(deletes()).toEqual([]);

    fireEvent.click(remove);
    await answer('削除する');
    await waitFor(() => expect(deletes()).toHaveLength(1));
  });

  it('starts training only after a yes', async () => {
    const posts = vi.fn();
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: { method?: string }) => {
        const u = String(url);
        if (init?.method === 'POST' && u.endsWith('/training/run')) posts();
        const body = u.includes('/pairs')
          ? [{ id: 1, status: 'ok', instruction: 'i', input: '', output: 'o' }]
          : u.includes('/stats')
            ? { trainable: 1, total: 1, needs_train: true, status_message: '未学習' }
            : { status: 'idle' };
        return { ok: true, json: async () => body };
      })
    );
    render(<TrainingTab settings={base() as never} />);
    fireEvent.click(screen.getByRole('button', { name: /学習の実行/ }));
    const start = await screen.findByRole('button', { name: '追加学習を開始する' });
    await waitFor(() => expect(start).not.toBeDisabled());
    fireEvent.click(start);
    await answer('やめる');
    expect(posts).not.toHaveBeenCalled();

    fireEvent.click(start);
    await answer('学習を開始');
    await waitFor(() => expect(posts).toHaveBeenCalledTimes(1));
  });

  it('keeps what arrived while the reset question was open', async () => {
    await open('キャラクター', base({ ai_profile: { name: '別の名前' } }));
    const species = screen.getByDisplayValue(DEFAULTS.ai_profile.species);
    fireEvent.click(screen.getByRole('button', { name: 'このページを初期値に戻す' }));
    await dialog();
    // Stands in for work that finishes behind the question; the port is not this page's.
    changedElsewhere(base({ ai_profile: { name: '別の名前' }, app: { port: 9999 } }));
    await answer('初期値に戻す');
    await waitFor(() => expect(screen.queryByDisplayValue('別の名前')).toBeNull());
    expect(species).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '保存する' }));
    await waitFor(() => expect(api.saveSettings).toHaveBeenCalled());
    expect(vi.mocked(api.saveSettings).mock.calls[0][0].app?.port).toBe(9999);
  });
});

describe('test buttons', () => {
  const looksLikeAButton = (button: HTMLElement) => {
    expect(button.className).toContain('border');
    expect(button.querySelector('svg')).not.toBeNull();
  };

  it('are bordered and carry an icon on the character page', async () => {
    await open('キャラクター', base({ tts: { providers: { speech_cpp: { voice: 'v-one' } } } }));
    looksLikeAButton(await screen.findByRole('button', { name: '試聴' }));
    looksLikeAButton(screen.getByRole('button', { name: 'AI 発話テスト' }));
  });

  it('are bordered and carry an icon on the stream page', async () => {
    vi.mocked(api.twitchGetAuthStatus).mockResolvedValue(true);
    vi.mocked(api.getTwitchStatus).mockResolvedValue({ session_id: 's', initialized: true } as never);
    await open('配信');
    (await screen.findAllByRole('button', { name: 'テスト' })).forEach(looksLikeAButton);
    looksLikeAButton(screen.getByRole('button', { name: 'コメント表示をテスト' }));
    looksLikeAButton(screen.getByRole('button', { name: 'テスト読み上げ' }));
    screen.getAllByText('テスト表示').forEach((text) => looksLikeAButton(text.closest('button')!));
  });
});

describe('saying why', () => {
  it('shows the chosen model and how to get the list', async () => {
    await open('セットアップ', base({ llm: { providers: { gemini: { api_key: '', model: 'my-model' } } } }));
    expect(screen.getByText('my-model')).toBeInTheDocument();
    expect(screen.getByText(/APIキーを入れて「モデル取得」を押すと選べます/)).toBeInTheDocument();
  });

  it('says what Twitch still needs before connecting', async () => {
    await open('配信', base({ twitch: { client_id: '', client_secret: '' } }));
    expect(screen.getByText(/を入力して「保存する」を押すと連携できます/)).toBeInTheDocument();
  });

  it('connects to Twitch only with credentials that were saved', async () => {
    await open('配信', base({ twitch: { client_id: '', client_secret: '' } }));
    const connect = () => screen.getByRole('button', { name: 'Twitchと連携を開始' });
    fireEvent.change(screen.getByLabelText('Client ID'), { target: { value: 'id' } });
    fireEvent.change(document.querySelector('input[type="password"]')!, { target: { value: 'secret' } });
    expect(connect()).toBeDisabled();

    fireEvent.click(screen.getByRole('button', { name: '保存する' }));
    await waitFor(() => expect(connect()).not.toBeDisabled());
  });

  it('spells out the install state next to the colored dot', async () => {
    await open('セットアップ');
    expect(await screen.findAllByText('導入済み')).toHaveLength(2);
  });
});

describe('matching what the app does', () => {
  it('shows the Twitch limits the server applies when none are saved', async () => {
    vi.mocked(api.getDefaultSettings).mockResolvedValue({ ...DEFAULTS, twitch: {} } as never);
    await open('配信', base({ twitch: { global_cooldown: undefined, max_queue_size: undefined } }));
    expect(screen.getByLabelText('全体のクールダウン（秒）')).toHaveValue(10);
    expect(screen.getByLabelText('キューの最大数')).toHaveValue(3);
  });

  it('says what the volume threshold is for under each detection method', async () => {
    await open('マイク');
    expect(screen.getByText(/発話と判定する最小音量レベル/)).toBeInTheDocument();
    cleanup();
    await open('マイク', base({ vad: { engine: 'silero' } }));
    expect(screen.getByText(/聞き取りの判定には使いません/)).toBeInTheDocument();
  });
});

describe('speech.cpp speed', () => {
  const speedRow = () => screen.getByText('話速').parentElement!.parentElement!;

  it.each([
    ['キャラクター', { tts: { provider: 'speech_cpp', settings: { speedScale: 1.125 }, providers: { speech_cpp: { voice: 'v-one' } } } }],
    ['配信', { twitch: { tts: { speed: 1.125 } } }],
  ])('on %s stays within what can be time-stretched, in fine steps', async (page, saved) => {
    await open(page, base(saved));
    expect(speedRow()).toHaveTextContent('1.125');
    const slider = within(speedRow()).getByRole('slider');
    expect(slider).toHaveAttribute('aria-valuemax', '1.5');
    fireEvent.keyDown(slider, { key: 'ArrowRight' });
    expect(speedRow()).toHaveTextContent('1.150');
  });
});

describe('a speed saved above the speech.cpp range', () => {
  it.each([
    ['キャラクター', { tts: { provider: 'speech_cpp', settings: { speedScale: 1.8 }, providers: { speech_cpp: { voice: 'v-one' } } } }],
    ['配信', { twitch: { tts: { speed: 2 } } }],
  ])('shows on %s the speed that will be played', async (page, saved) => {
    await open(page, base(saved));
    expect(screen.getByText('話速').parentElement!.parentElement!).toHaveTextContent('1.500');
  });
});

describe('finding the way', () => {
  it('jumps to a part of the stream page', async () => {
    await open('配信');
    const contents = screen.getByRole('navigation', { name: 'このページの目次' });
    fireEvent.click(within(contents).getByRole('button', { name: 'イベント演出' }));
    expect(scrollIntoView).toHaveBeenCalled();
    expect((scrollIntoView.mock.contexts[0] as Element).id).toBe('stream-events');
  });

  it('opens another page from its top', async () => {
    await open('配信');
    const main = screen.getByRole('main');
    main.scrollTop = 500;
    fireEvent.click(screen.getByRole('button', { name: 'マイク' }));
    expect(main.scrollTop).toBe(0);
  });

  it('keeps the focus inside a question, and gives it back', async () => {
    await open('マイク');
    const reset = screen.getByRole('button', { name: 'このページを初期値に戻す' });
    reset.focus();
    fireEvent.click(reset);
    const [no, yes] = within(await dialog()).getAllByRole('button');
    expect(no).toHaveFocus();
    fireEvent.keyDown(no, { key: 'Tab' });
    expect(yes).toHaveFocus();
    fireEvent.keyDown(yes, { key: 'Tab' });
    expect(no).toHaveFocus();
    fireEvent.keyDown(no, { key: 'Escape' });
    await waitFor(() => expect(reset).toHaveFocus());
  });

  it('keeps details and OBS notes closed until asked for', async () => {
    await open('セットアップ');
    expect(screen.getByText('詳細').closest('details')!.open).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: '配信' }));
    const notes = screen.getAllByText('OBS の注意');
    expect(notes).toHaveLength(2);
    notes.forEach((note) => expect(note.closest('details')!.open).toBe(false));
  });
});

describe('unsaved changes', () => {
  it('are reported until they are saved', async () => {
    await open('キャラクター');
    expect(screen.queryByText('未保存の変更あり')).toBeNull();
    fireEvent.change(screen.getByDisplayValue(DEFAULTS.ai_profile.species), { target: { value: '猫' } });
    expect(screen.getByText('未保存の変更あり')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '保存する' }));
    await waitFor(() => expect(screen.queryByText('未保存の変更あり')).toBeNull());
  });

  it('stay reported when saving fails', async () => {
    vi.mocked(api.saveSettings).mockResolvedValue({ success: false, error: 'disk' });
    await open('キャラクター');
    fireEvent.change(screen.getByDisplayValue(DEFAULTS.ai_profile.species), { target: { value: '猫' } });
    fireEvent.click(screen.getByRole('button', { name: '保存する' }));
    await screen.findByText(/保存エラー/);
    expect(screen.getByText('未保存の変更あり')).toBeInTheDocument();
  });

  it('keep what was typed while saving, and clear on the echo of the save', async () => {
    let finish = () => {};
    vi.mocked(api.saveSettings).mockImplementation(
      () => new Promise((resolve) => { finish = () => resolve({ success: true }); })
    );
    await open('キャラクター');
    const field = screen.getByDisplayValue(DEFAULTS.ai_profile.species);
    fireEvent.change(field, { target: { value: '猫' } });
    fireEvent.click(screen.getByRole('button', { name: '保存する' }));
    fireEvent.change(field, { target: { value: '犬' } });
    changedElsewhere(vi.mocked(api.saveSettings).mock.calls[0][0] as Json);
    await act(async () => finish());
    expect(field).toHaveValue('犬');
    expect(screen.getByText('未保存の変更あり')).toBeInTheDocument();
  });

  it('keep an edit that was undone while saving', async () => {
    await open('キャラクター');
    const field = screen.getByDisplayValue(DEFAULTS.ai_profile.species);
    fireEvent.change(field, { target: { value: '猫' } });
    fireEvent.click(screen.getByRole('button', { name: '保存する' }));
    fireEvent.change(field, { target: { value: DEFAULTS.ai_profile.species } });
    changedElsewhere(vi.mocked(api.saveSettings).mock.calls[0][0] as Json);
    expect(field).toHaveValue(DEFAULTS.ai_profile.species);
    await waitFor(() => expect(screen.getByText('未保存の変更あり')).toBeInTheDocument());
  });

  it('are not invented by a change that lands while saving', async () => {
    let finish = () => {};
    vi.mocked(api.saveSettings).mockImplementation(
      () => new Promise((resolve) => { finish = () => resolve({ success: true }); })
    );
    await open('キャラクター');
    fireEvent.change(screen.getByDisplayValue(DEFAULTS.ai_profile.species), { target: { value: '猫' } });
    fireEvent.click(screen.getByRole('button', { name: '保存する' }));
    const sent = vi.mocked(api.saveSettings).mock.calls[0][0] as Json;
    changedElsewhere(sent);
    changedElsewhere(merge(sent, { app: { port: 9999 } }));
    await act(async () => finish());
    expect(screen.queryByText('未保存の変更あり')).toBeNull();
  });

  it('keep the edits here and take the changes made elsewhere', async () => {
    await open('キャラクター');
    fireEvent.change(screen.getByDisplayValue(DEFAULTS.ai_profile.species), { target: { value: '猫' } });
    changedElsewhere(base({ app: { port: 9999 } }));
    fireEvent.click(screen.getByRole('button', { name: '保存する' }));
    await waitFor(() => expect(api.saveSettings).toHaveBeenCalled());
    const sent = vi.mocked(api.saveSettings).mock.calls[0][0];
    expect(sent.app?.port).toBe(9999);
    expect(sent.ai_profile?.species).toBe('猫');
  });
});
