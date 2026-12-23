import '@testing-library/jest-dom';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import React from 'react';

vi.mock('@/lib/api', () => ({
  api: {
    listLogDates: vi.fn(),
    readLogs: vi.fn(),
    exportLogs: vi.fn().mockResolvedValue(3),
    onLogMessage: vi.fn(),
  },
}));

import { api } from '@/lib/api';
import { LogViewer, matchesFilter } from '../components/logs/LogViewer';
import type { LogRecord } from '../../shared/types';

const record = (msg: string, extra: Partial<LogRecord> = {}): LogRecord => ({
  ts: '2026-12-02T10:00:00.000+09:00',
  level: 'INFO',
  cat: 'conversation',
  src: 'x',
  msg,
  data: { visible: true },
  ...extra,
});

let live: (r: any) => void;

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.listLogDates).mockResolvedValue(['2026-12-02', '2026-12-01']);
  vi.mocked(api.readLogs).mockResolvedValue({ records: [record('新しい')], next_before: null });
  vi.mocked(api.onLogMessage).mockImplementation((cb) => {
    live = cb;
    return () => {};
  });
});

const REVIEW = { preset: 'review', warnings_only: false, category: null };

describe('LogViewer', () => {
  it('opens on the newest day with what was said and done', async () => {
    render(<LogViewer />);
    expect(await screen.findByText('新しい')).toBeInTheDocument();
    expect(api.readLogs).toHaveBeenLastCalledWith('2026-12-02', REVIEW, null, 200);
  });

  it('reads again when the view changes', async () => {
    render(<LogViewer />);
    await screen.findByText('新しい');
    fireEvent.click(screen.getByRole('button', { name: '調査' }));
    await waitFor(() =>
      expect(api.readLogs).toHaveBeenLastCalledWith('2026-12-02', { ...REVIEW, preset: 'investigate' }, null, 200),
    );
  });

  it('loads older records in front of the ones shown', async () => {
    vi.mocked(api.readLogs)
      .mockResolvedValueOnce({ records: [record('新しい')], next_before: 7 })
      .mockResolvedValueOnce({ records: [record('古い')], next_before: null });
    render(<LogViewer />);
    fireEvent.click(await screen.findByRole('button', { name: 'さらに古いログを読み込む' }));

    await screen.findByText('古い');
    expect(api.readLogs).toHaveBeenLastCalledWith('2026-12-02', REVIEW, 7, 200);
    expect(screen.getAllByTestId('log-row').map((r) => r.textContent)).toEqual([
      expect.stringContaining('古い'),
      expect.stringContaining('新しい'),
    ]);
    expect(screen.queryByRole('button', { name: 'さらに古いログを読み込む' })).toBeNull();
  });

  it('follows new records of the day on screen that match the view', async () => {
    render(<LogViewer />);
    await screen.findByText('新しい');
    act(() => {
      live(record('いま来た'));
      live(record('裏の記録', { data: {} }));
      live(record('昨日の分', { ts: '2026-12-01T10:00:00+09:00' }));
    });
    expect(screen.getByText('いま来た')).toBeInTheDocument();
    expect(screen.queryByText('裏の記録')).toBeNull();
    expect(screen.queryByText('昨日の分')).toBeNull();
  });

  it('colors what the user said apart from what the AI said', async () => {
    vi.mocked(api.readLogs).mockResolvedValue({
      records: [
        record('[USER]: やあ', { data: { visible: true, speaker: 'user' } }),
        record('[AI]: どうも', { data: { visible: true, speaker: 'ai' } }),
      ],
      next_before: null,
    });
    render(<LogViewer />);

    expect(await screen.findByText('[USER]: やあ')).toHaveClass('text-cyan-400');
    expect(screen.getByText('[AI]: どうも')).toHaveClass('text-emerald-400');
  });

  it('says why input was ignored', async () => {
    vi.mocked(api.readLogs).mockResolvedValue({
      records: [record('Ignored', { cat: 'trace', data: { reason: 'ai_busy' } })],
      next_before: null,
    });
    render(<LogViewer />);
    expect(await screen.findByText('無視: AIが応答中')).toBeInTheDocument();
  });

  it('exports the day with the current filter', async () => {
    render(<LogViewer />);
    await screen.findByText('新しい');
    fireEvent.click(screen.getByRole('button', { name: '書き出し' }));
    await waitFor(() => expect(api.exportLogs).toHaveBeenCalledWith('2026-12-02', REVIEW));
  });

  it('keeps records that arrive while the page is loading, once each', async () => {
    let finish: (page: any) => void = () => {};
    vi.mocked(api.readLogs).mockImplementation(() => new Promise((resolve) => (finish = resolve)));
    render(<LogViewer />);
    await waitFor(() => expect(api.readLogs).toHaveBeenCalled());

    act(() => {
      live(record('読み込み済み'));
      live(record('後から来た'));
    });
    await act(async () => finish({ records: [record('読み込み済み')], next_before: null }));

    expect(screen.getAllByTestId('log-row')).toHaveLength(2);
    expect(screen.getByText('後から来た')).toBeInTheDocument();
  });

  it('loads an older page once however often the button is pressed', async () => {
    vi.mocked(api.readLogs)
      .mockResolvedValueOnce({ records: [record('新しい')], next_before: 7 })
      .mockResolvedValue({ records: [record('古い')], next_before: null });
    render(<LogViewer />);
    const more = await screen.findByRole('button', { name: 'さらに古いログを読み込む' });
    fireEvent.click(more);
    fireEvent.click(more);

    await screen.findByText('古い');
    expect(screen.getAllByText('古い')).toHaveLength(1);
  });

  it('says so when older records cannot be read', async () => {
    vi.mocked(api.readLogs)
      .mockResolvedValueOnce({ records: [record('新しい')], next_before: 7 })
      .mockRejectedValue('読めない');
    render(<LogViewer />);
    fireEvent.click(await screen.findByRole('button', { name: 'さらに古いログを読み込む' }));
    expect(await screen.findByText(/読めない/)).toBeInTheDocument();
  });

  it('reads the newest page again instead of growing without end', async () => {
    render(<LogViewer />);
    await screen.findByText('新しい');
    act(() => {
      for (let i = 0; i < 1100; i++) live(record(`${i}`));
    });
    await waitFor(() => expect(screen.getAllByTestId('log-row').length).toBeLessThan(200));
    expect(api.readLogs).toHaveBeenCalledTimes(2);
  });

  it('moves on to the new day at midnight', async () => {
    render(<LogViewer />);
    await screen.findByText('新しい');
    act(() => live(record('日付が変わった', { ts: '2026-12-03T00:00:01+09:00' })));
    await waitFor(() => expect(api.readLogs).toHaveBeenLastCalledWith('2026-12-03', REVIEW, null, 200));
  });

  it('shows warnings in every view', () => {
    const warning = record('w', { level: 'WARNING', cat: 'lifecycle', data: {} });
    expect(matchesFilter(warning, { preset: 'review', warnings_only: true, category: null })).toBe(true);
  });

  it('matches the same way the file reader does', () => {
    const trace = record('t', { cat: 'trace', data: {} });
    expect(matchesFilter(trace, { preset: 'review', warnings_only: false, category: null })).toBe(false);
    expect(matchesFilter(trace, { preset: 'investigate', warnings_only: false, category: null })).toBe(true);
    expect(matchesFilter(trace, { preset: 'all', warnings_only: true, category: null })).toBe(false);
    expect(matchesFilter(trace, { preset: 'all', warnings_only: false, category: 'lifecycle' })).toBe(false);
  });
});
