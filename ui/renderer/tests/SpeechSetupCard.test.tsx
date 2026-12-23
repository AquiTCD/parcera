import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, afterEach } from 'vitest';
import { SpeechSetupCard } from '../components/settings/SpeechSetupCard';

const sse = (...events: object[]) =>
  new Response(events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join(''));
const done = () => sse({ step: 'done', status: 'complete', progress: 100 });
const json = (body: object, status = 200) => new Response(JSON.stringify(body), { status });

/** `stopped` defaults to false: the server has the engine running (or still starting). */
function setup(
  binary: boolean,
  tts: boolean,
  stt: boolean,
  extra: { stopped?: string[]; installing?: boolean } = {},
) {
  const item = (role: string, installed: boolean) => ({
    role,
    model: `${role}-model`,
    installed,
    stopped: extra.stopped?.includes(role) ?? false,
  });
  return {
    platform_supported: true,
    binary_installed: binary,
    items: [item('tts', tts), item('stt', stt)],
    needed: !binary || !tts || !stt,
    installing: extra.installing ?? false,
    starting: false,
  };
}

/** Answers by path; each path takes a queue of responses, the last one repeating. */
function fakeServer(routes: Record<string, Array<() => Response>>) {
  const calls: string[] = [];
  vi.stubGlobal('fetch', vi.fn(async (input: string) => {
    const url = new URL(input);
    const key = url.pathname + url.search;
    calls.push(key);
    const queue = routes[key];
    if (!queue) throw new Error(`unexpected ${key}`);
    return (queue.length > 1 ? queue.shift()! : queue[0])();
  }));
  return calls;
}

const install = (model: string) => `/speech/install?model=${model}`;
const started = () => json({ started: true });

afterEach(() => vi.unstubAllGlobals());

describe('SpeechSetupCard', () => {
  it('stays hidden when nothing is missing', async () => {
    const calls = fakeServer({ '/speech/setup': [() => json(setup(true, true, true))] });
    render(<SpeechSetupCard port={1} />);

    await waitFor(() => expect(calls).toHaveLength(1));
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('downloads only what is missing and starts only those engines', async () => {
    const calls = fakeServer({
      '/speech/setup': [
        () => json(setup(true, true, false)),
        () => json(setup(true, true, false)),
        () => json(setup(true, true, true, { stopped: ['stt'] })),
        () => json(setup(true, true, true)),
      ],
      [install('stt-model')]: [done],
      '/speech/stt/start': [started],
    });
    render(<SpeechSetupCard port={1} />);
    fireEvent.click(await screen.findByRole('button', { name: 'ダウンロードして起動' }));

    await waitFor(() => expect(calls).toContain('/speech/stt/start'));
    expect(calls).not.toContain(install('tts-model'));
    expect(calls).not.toContain('/speech/start');
    await waitFor(() => expect(screen.queryByRole('button')).toBeNull());
  });

  it('can retry after a download fails partway', async () => {
    const calls = fakeServer({
      '/speech/setup': [
        () => json(setup(false, false, false)),
        () => json(setup(false, false, false)),
        () => json(setup(true, true, false)),
        () => json(setup(true, true, false)),
        () => json(setup(true, true, true, { stopped: ['tts', 'stt'] })),
        () => json(setup(true, true, true)),
      ],
      [install('tts-model')]: [done],
      [install('stt-model')]: [() => sse({ step: 'error', status: 'error', error: 'disk full' }), done],
      '/speech/start': [started],
      '/speech/stt/start': [started],
    });
    render(<SpeechSetupCard port={1} />);
    fireEvent.click(await screen.findByRole('button', { name: 'ダウンロードして起動' }));
    expect(await screen.findByText(/disk full/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '再試行' }));

    // The TTS model arrived the first time but its engine was never started.
    await waitFor(() => expect(calls).toContain('/speech/start'));
    await waitFor(() => expect(calls).toContain('/speech/stt/start'));
    expect(calls.filter((c) => c === install('tts-model'))).toHaveLength(1);
  });

  it('offers to start an engine left unstarted by an earlier download', async () => {
    const calls = fakeServer({
      '/speech/setup': [
        () => json(setup(true, true, true, { stopped: ['tts'] })),
        () => json(setup(true, true, true, { stopped: ['tts'] })),
        () => json(setup(true, true, true)),
      ],
      '/speech/start': [started],
    });
    render(<SpeechSetupCard port={1} />);
    fireEvent.click(await screen.findByRole('button', { name: '起動' }));

    await waitFor(() => expect(calls).toContain('/speech/start'));
    await waitFor(() => expect(screen.queryByRole('button')).toBeNull());
  });

  it('waits for a download already running instead of offering another', async () => {
    fakeServer({
      '/speech/setup': [
        () => json(setup(false, false, false, { installing: true })),
        () => json(setup(true, true, true, { stopped: ['stt'] })),
      ],
    });
    render(<SpeechSetupCard port={1} retryMs={20} />);
    expect(await screen.findByText(/ダウンロード中です/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'ダウンロードして起動' })).toBeNull();

    expect(await screen.findByRole('button', { name: '起動' })).toBeTruthy();
  });

  it('still starts speech recognition when the voice engine fails to start', async () => {
    const calls = fakeServer({
      '/speech/setup': [
        () => json(setup(true, true, true, { stopped: ['tts', 'stt'] })),
        () => json(setup(true, true, true, { stopped: ['tts', 'stt'] })),
        () => json(setup(true, true, true, { stopped: ['tts'] })),
      ],
      '/speech/start': [() => json({ detail: 'port in use' }, 500)],
      '/speech/stt/start': [started],
    });
    render(<SpeechSetupCard port={1} />);
    fireEvent.click(await screen.findByRole('button', { name: '起動' }));

    expect(await screen.findByText(/port in use/)).toBeTruthy();
    expect(calls).toContain('/speech/stt/start');
  });

  it('shows an engine that did not start, even though the files are all there', async () => {
    fakeServer({
      '/speech/setup': [
        () => json(setup(true, true, false)),
        () => json(setup(true, true, false)),
        () => json(setup(true, true, true, { stopped: ['stt'] })),
      ],
      [install('stt-model')]: [done],
      '/speech/stt/start': [() => json({ detail: 'port in use' }, 500)],
    });
    render(<SpeechSetupCard port={1} />);
    fireEvent.click(await screen.findByRole('button', { name: 'ダウンロードして起動' }));

    expect(await screen.findByText(/port in use/)).toBeTruthy();
    expect(screen.getByRole('button', { name: '再試行' })).toBeTruthy();
  });

  it('can be put off', async () => {
    fakeServer({ '/speech/setup': [() => json(setup(false, false, false))] });
    render(<SpeechSetupCard port={1} />);
    fireEvent.click(await screen.findByRole('button', { name: 'あとで' }));

    expect(screen.queryByRole('button')).toBeNull();
  });

  it('keeps asking until the server answers', async () => {
    const down = () => { throw new TypeError('refused'); };
    fakeServer({ '/speech/setup': [down, down, () => json(setup(false, false, false))] });
    render(<SpeechSetupCard port={1} retryMs={5} />);

    expect(await screen.findByRole('button', { name: 'ダウンロードして起動' })).toBeTruthy();
  });
});
