import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';

const testOverlay = vi.fn();
vi.mock('../lib/api', () => ({
  api: { twitchTestOverlay: testOverlay, selectOverlayAsset: vi.fn() },
}));

const { TwitchOverlayCard } = await import('../components/settings/TwitchOverlayCard');

const renderCard = (onChange = vi.fn(), setStatus = vi.fn()) => {
  render(
    <TwitchOverlayCard
      overlay={{ events: { follow: { message: 'やあ {name}' } } }}
      defaults={{ events: { follow: { enabled: true, sound: 'bell', transition: 'pop' } } }}
      port={8676}
      onChange={onChange}
      setStatus={setStatus}
    />,
  );
  return { onChange, setStatus };
};

describe('TwitchOverlayCard', () => {
  beforeEach(() => {
    testOverlay.mockReset();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false }));
  });

  it('keeps default fields when one value is edited', () => {
    const { onChange } = renderCard();
    fireEvent.change(screen.getByDisplayValue('やあ {name}'), { target: { value: 'ようこそ' } });
    expect(onChange.mock.calls[0][0].events.follow).toEqual({
      enabled: true, sound: 'bell', transition: 'pop', message: 'ようこそ',
    });
  });

  it('offers the event card source, and leaves comments to their own card', async () => {
    renderCard();
    expect(screen.getByText('http://127.0.0.1:8676/config/obs-events.html')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'コメント欄をテスト' })).toBeNull();
  });

  it('sets the message height, color and size once for all events', () => {
    const { onChange } = renderCard();
    expect(screen.getByText('文字の高さ（0=上、100=下）')).toBeInTheDocument();
    expect(screen.getByText('文字サイズ（ソースに対する割合）')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('文字の色'), { target: { value: '#ff8800' } });
    expect(onChange.mock.calls[0][0].text_color).toBe('#ff8800');
  });

  it('sends unsaved values with a test and reports failures', async () => {
    testOverlay.mockResolvedValue({ success: false, error: '未接続' });
    const { setStatus } = renderCard();
    fireEvent.click(screen.getAllByText('テスト表示')[0]);
    await waitFor(() => expect(setStatus).toHaveBeenCalledWith({ message: '未接続', type: 'error' }));
    expect(testOverlay).toHaveBeenCalledWith('follow', {
      message: 'やあ {name}', sound: 'bell', transition: 'pop',
    });
  });
});
