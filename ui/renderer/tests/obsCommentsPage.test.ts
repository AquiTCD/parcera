import { readFileSync } from 'fs';
import path from 'path';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

// The OBS comment source is a plain page, so its script is run here against fake sockets.
const html = readFileSync(path.resolve(__dirname, '../../../src/static/obs-comments.html'), 'utf-8');
const script = html.slice(html.indexOf('<script>') + '<script>'.length, html.lastIndexOf('</script>'));

class FakeSocket {
  static opened: FakeSocket[] = [];
  onopen?: () => void;
  onmessage?: (event: { data: string }) => void;
  onclose?: (event: { code: number }) => void;
  readyState = 1;
  constructor(public url: string) {
    FakeSocket.opened.push(this);
  }
  send() {}
  receive(payload: unknown) {
    this.onmessage?.({ data: JSON.stringify(payload) });
  }
}

const socketsFor = (suffix: string) => FakeSocket.opened.filter((s) => s.url.endsWith(suffix));
const list = () => document.getElementById('comments') as HTMLElement;

describe('obs-comments.html', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    FakeSocket.opened = [];
    vi.stubGlobal('WebSocket', FakeSocket);
    document.body.innerHTML = '<div id="comments"></div>';
    new Function(script)();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('removes a test comment after its time, and keeps real ones', () => {
    const [comments] = socketsFor('/ws/comments');
    comments.receive({ type: 'comment', name: 'real', text: 'stays' });
    comments.receive({ type: 'comment', name: 'test', text: 'leaves', seconds: 10 });

    vi.advanceTimersByTime(10_000);

    expect([...list().querySelectorAll('.name')].map((e) => e.textContent)).toEqual(['real']);
  });

  it('anchors the list where the settings say', () => {
    const [comments] = socketsFor('/ws/comments');
    const settings = { type: 'settings', visible: true, background: 0.65, font_size: 28 };

    comments.receive({ ...settings, start: 'bottom' });
    expect([list().style.top, list().style.bottom]).toEqual(['auto', '0px']);
    comments.receive({ ...settings, start: 'top' });
    expect([list().style.top, list().style.bottom]).toEqual(['0px', 'auto']);
  });

  it('takes the reading back only after it was replaced', () => {
    const [comments] = socketsFor('/ws/comments');
    comments.receive({ type: 'reader_free' });
    expect(socketsFor('/ws/tts')).toHaveLength(1);

    socketsFor('/ws/tts')[0].onclose?.({ code: 4000 });
    comments.receive({ type: 'reader_free' });
    expect(socketsFor('/ws/tts')).toHaveLength(2);
  });
});
