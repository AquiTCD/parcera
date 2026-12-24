/** The "is the model there" check keeps retrying only for the model on screen. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderHook, act, cleanup } from '@testing-library/react';

vi.mock('../lib/api', () => ({ api: { checkModelCached: vi.fn(), downloadModel: vi.fn(), reloadModel: vi.fn() } }));

import { useModelDownloader } from '../components/settings/controls/ModelDownloader';

const fetchMock = vi.fn();
const ports = () => fetchMock.mock.calls.map(([url]) => new URL(String(url)).port);

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(console, 'log').mockImplementation(() => {});
  fetchMock.mockReset().mockResolvedValue({ ok: false });
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

describe('useModelDownloader', () => {
  it('drops the retries of a port that was changed', async () => {
    const { rerender } = renderHook(({ port }) => useModelDownloader('m', port), {
      initialProps: { port: 1111 },
    });
    await wait(2000);
    rerender({ port: 2222 });
    fetchMock.mockClear();
    await wait(6000);
    expect(new Set(ports())).toEqual(new Set(['2222']));
  });

  it('stops retrying once unmounted', async () => {
    const { unmount } = renderHook(() => useModelDownloader('m', 1111));
    await wait(2000);
    unmount();
    fetchMock.mockClear();
    await wait(6000);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
