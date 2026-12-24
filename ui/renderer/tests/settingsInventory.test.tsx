/**
 * Every setting on the settings screen, pinned to its page, its control and the
 * config path it writes. Each row renders the real <Settings />, operates the
 * control, saves, and checks that the path changed in what gets saved.
 */
import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';

vi.mock('@tauri-apps/api/event', () => ({ listen: vi.fn(async () => () => {}) }));
vi.mock('@/lib/api', async () => ({ api: (await import('./settingsMocks')).apiMock() }));

import { Settings } from '../components/Settings';
import { api } from '../lib/api';
import { getDefaultsForTab } from '../components/settings/restoreDefaults';
import { DEFAULTS, fetchMock, merge, settingsFor, type Json } from './settingsMocks';
import { C, PAGE_IDS, ROWS, U, type Row } from './settingsRows';

Element.prototype.scrollIntoView = () => {};
Element.prototype.hasPointerCapture = () => false;
Element.prototype.releasePointerCapture = () => {};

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

const open = async (settings: Json, page: string) => {
  vi.mocked(api.getSettings).mockResolvedValue(settings as never);
  render(<Settings />);
  await waitFor(() => expect(screen.queryByText(/ローディング/)).not.toBeInTheDocument());
  fireEvent.click(screen.getByRole('button', { name: page }));
};

const save = async (): Promise<Json> => {
  fireEvent.click(screen.getByRole('button', { name: '保存する' }));
  await waitFor(() => expect(api.saveSettings).toHaveBeenCalled());
  return vi.mocked(api.saveSettings).mock.calls[0][0] as unknown as Json;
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
    expect(reset('situation', current).active_knowledge_preset_id).toBe('');
  });

  it('drops the thinking level and adapter when the reset changes the model', () => {
    const current = settingsFor('local');
    put(current, 'llm.providers.local.model', 'other-model');
    put(current, 'llm.providers.local.adapter_path', '/adapters/a');
    put(current, 'llm.providers.local.thinking_level', 'high');
    const local = reset('setup', current).llm.providers.local;
    expect(local.adapter_path).toBe('');
    expect(local.thinking_level).toBeFalsy();
  });

  it('resets the model of the AI service the setup page shows afterwards too', () => {
    const current = settingsFor('cloud');
    put(current, 'llm.providers.gemini.model', 'custom-gemini');
    put(current, 'llm.providers.openai.model', 'custom-openai');
    const after = reset('setup', current);
    expect(after.llm.provider).toBe(DEFAULTS.llm.provider);
    expect(after.llm.providers.gemini.model).toBe(DEFAULTS.llm.providers.gemini.model);
    expect(after.llm.providers.openai.model).toBe(DEFAULTS.llm.providers.openai.model);
  });

  it('leaves values that the page does not show', () => {
    const current = settingsFor('cloud');
    put(current, 'llm.providers.gemini.option_split_threshold', 123);
    put(current, 'llm.providers.openai.max_tokens', 456);
    put(current, 'llm.providers.local.max_tokens', 400);
    expect(reset('character', current).llm.providers.gemini.option_split_threshold).toBe(123);
    expect(reset('setup', current).llm.providers.openai.max_tokens).toBe(456);
    expect(reset('setup', current).llm.providers.local.max_tokens).toBe(400);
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
    await open(settingsFor(scenario), row.page);
    await operate(row);
    const saved = await save();
    expect(at(saved, row.path)).not.toEqual(at(settingsFor(scenario), row.path));
  });

  it('clears the thinking level when the model changes', async () => {
    const settings = merge(settingsFor('base'), { llm: { providers: { gemini: { thinking_level: 'high' } } } });
    await open(settings, U);
    await operate({ path: '', page: U, label: 'モデル', op: { pick: /m-two/ } });
    expect((await save()).llm.providers.gemini.thinking_level).toBe('');
  });

  it('registers the picked voice in the speech server arguments too', async () => {
    await open(settingsFor('base'), C);
    await operate({ path: '', page: C, label: '固定ボイス (.voice.gguf)', op: { pick: /v-one/ } });
    const speech = (await save()).tts.providers.speech_cpp;
    expect(speech.voice).toBe('v-one');
    expect(speech.args).toContain('v-one=/v/v-one.voice.gguf');
  });
});
