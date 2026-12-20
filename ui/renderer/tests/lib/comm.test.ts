import { describe, it, expect, vi, beforeEach } from 'vitest';
import {
  buildWsUrl,
  buildServerUrl,
  DEFAULT_PORT,
  buildPlaybackDonePayload,
  handleServerMessage,
  __getQueueDebugStateForTest,
  __resetQueueStateForTest,
} from '../../lib/comm';
import { state } from '../../lib/state';
import * as audio from '../../lib/audio';

describe('comm URL builders', () => {
  describe('DEFAULT_PORT', () => {
    it('is 8676 (matches Python server default)', () => {
      expect(DEFAULT_PORT).toBe(8676);
    });
  });

  describe('buildWsUrl', () => {
    it('builds WebSocket URL with given port', () => {
      expect(buildWsUrl(8676)).toBe('ws://127.0.0.1:8676/ws');
    });

    it('uses 127.0.0.1 not localhost', () => {
      expect(buildWsUrl(8676)).toContain('127.0.0.1');
      expect(buildWsUrl(8676)).not.toContain('localhost');
    });

    it('uses DEFAULT_PORT when called with DEFAULT_PORT', () => {
      expect(buildWsUrl(DEFAULT_PORT)).toBe(`ws://127.0.0.1:${DEFAULT_PORT}/ws`);
    });
  });

  describe('buildServerUrl', () => {
    it('builds HTTP URL with port and path', () => {
      expect(buildServerUrl(8676, '/health')).toBe('http://127.0.0.1:8676/health');
    });

    it('uses 127.0.0.1 not localhost', () => {
      expect(buildServerUrl(8676, '/health')).toContain('127.0.0.1');
      expect(buildServerUrl(8676, '/health')).not.toContain('localhost');
    });

    it('handles paths without leading slash', () => {
      const url = buildServerUrl(8676, 'health');
      expect(url).toBe('http://127.0.0.1:8676/health');
    });

    it('handles nested paths', () => {
      expect(buildServerUrl(9999, '/twitch/status')).toBe('http://127.0.0.1:9999/twitch/status');
    });
  });
});

describe('playback_done and twitch_tts_play handling', () => {
  const fakeWavBase64 = 'A'.repeat(120);
  let sent: string[];
  let mockSocket: WebSocket;

  beforeEach(() => {
    vi.restoreAllMocks();
    sent = [];
    mockSocket = {
      readyState: WebSocket.OPEN,
      send: (payload: string) => sent.push(payload),
    } as unknown as WebSocket;
    __resetQueueStateForTest(mockSocket);
  });

  it('formats AIAvatarRequest-compatible playback_done payload', () => {
    const raw = buildPlaybackDonePayload('parcera-session', 'u-123', 'ai');
    expect(JSON.parse(raw)).toEqual({
      type: 'playback_done',
      session_id: 'parcera-session',
      metadata: { utterance_id: 'u-123', channel: 'ai' },
    });
  });

  it('does not flush in-flight audio on start/thinking and does not ack early while decoding', async () => {
    let resolveDecode!: (buf: AudioBuffer) => void;
    const decodePromise = new Promise<AudioBuffer>((resolve) => {
      resolveDecode = resolve;
    });
    const fakeSource = {
      buffer: null as AudioBuffer | null,
      onended: null as null | (() => void),
      connect: vi.fn(),
      start: vi.fn(),
      stop: vi.fn(),
    };
    const fakeCtx = {
      state: 'running',
      destination: {},
      decodeAudioData: vi.fn(() => decodePromise),
      createBufferSource: vi.fn(() => fakeSource),
    } as unknown as AudioContext;
    const fakeAnalyser = {} as AnalyserNode;

    vi.spyOn(audio, 'getContext').mockReturnValue(fakeCtx);
    vi.spyOn(audio, 'getAnalyser').mockReturnValue(fakeAnalyser);
    vi.spyOn(audio, 'connectToAnalyser').mockImplementation(() => {});

    await handleServerMessage({ type: 'chunk', utterance_id: 'u1', audio_data: fakeWavBase64 });
    // Decoding is still pending, queueLength is 0, currentSource is null.
    expect(__getQueueDebugStateForTest().isDecoding).toBe(true);

    // Arrival of final during decode MUST NOT send playback_done prematurely.
    await handleServerMessage({ type: 'final', utterance_id: 'u1', text: 'done' });
    expect(sent).toHaveLength(0);

    // Arrival of thinking for next turn must NOT stop/flush audio.
    await handleServerMessage({ type: 'thinking', text: 'next', utterance_id: 'u2' });
    expect(fakeSource.stop).not.toHaveBeenCalled();

    // Finish decoding and playback -> ack fires once.
    resolveDecode({ duration: 0.1 } as AudioBuffer);
    await Promise.resolve();
    await Promise.resolve();
    expect(fakeSource.start).toHaveBeenCalledTimes(1);
    expect(sent).toHaveLength(0);

    fakeSource.onended?.();
    await Promise.resolve();
    expect(sent).toHaveLength(1);
    expect(JSON.parse(sent[0])).toEqual({
      type: 'playback_done',
      session_id: 'parcera-session',
      metadata: { utterance_id: 'u1', channel: 'ai' },
    });
  });

  it('plays twitch_tts_play directly to destination without analyser or isAIPlaying', async () => {
    const dest = { kind: 'dest' };
    const fakeSource = {
      buffer: null as AudioBuffer | null,
      onended: null as null | (() => void),
      connect: vi.fn(),
      start: vi.fn(),
    };
    const fakeCtx = {
      state: 'running',
      destination: dest,
      decodeAudioData: vi.fn(async () => ({ duration: 0.1 } as AudioBuffer)),
      createBufferSource: vi.fn(() => fakeSource),
    } as unknown as AudioContext;
    const connectSpy = vi.spyOn(audio, 'connectToAnalyser').mockImplementation(() => {});
    vi.spyOn(audio, 'getContext').mockReturnValue(fakeCtx);

    const playPromise = handleServerMessage({
      type: 'twitch_tts_play',
      utterance_id: 'tts-42',
      audio_data: fakeWavBase64,
      text: 'テスト',
    });
    await Promise.resolve();
    await Promise.resolve();
    await playPromise;

    expect(state.isAIPlaying).toBe(false);
    expect(connectSpy).not.toHaveBeenCalled();
    expect(fakeSource.connect).toHaveBeenCalledWith(dest);

    fakeSource.onended?.();
    expect(sent).toHaveLength(1);
    expect(JSON.parse(sent[0])).toEqual({
      type: 'playback_done',
      session_id: 'parcera-session',
      metadata: { utterance_id: 'tts-42', channel: 'tts' },
    });
  });

  it('releases queue and sends ack if AudioContext or analyser is unavailable', async () => {
    vi.spyOn(audio, 'getContext').mockReturnValue(null);
    vi.spyOn(audio, 'getAnalyser').mockReturnValue(null);

    await handleServerMessage({ type: 'chunk', utterance_id: 'u-null', audio_data: fakeWavBase64 });
    await handleServerMessage({ type: 'final', utterance_id: 'u-null' });

    expect(__getQueueDebugStateForTest().isProcessingQueue).toBe(false);
    expect(state.isAIPlaying).toBe(false);
    expect(sent).toHaveLength(1);
    expect(JSON.parse(sent[0]).metadata).toEqual({ utterance_id: 'u-null', channel: 'ai' });
  });

  it('ignores mid-turn thinking(t2) between chunk1 end and final(t1) so t1 ack is not lost', async () => {
    const fakeSource = {
      buffer: null as AudioBuffer | null,
      onended: null as null | (() => void),
      connect: vi.fn(),
      start: vi.fn(),
    };
    const fakeCtx = {
      state: 'running',
      destination: {},
      decodeAudioData: vi.fn(async () => ({ duration: 0.1 } as AudioBuffer)),
      createBufferSource: vi.fn(() => fakeSource),
    } as unknown as AudioContext;
    vi.spyOn(audio, 'getContext').mockReturnValue(fakeCtx);
    vi.spyOn(audio, 'getAnalyser').mockReturnValue({} as AnalyserNode);
    vi.spyOn(audio, 'connectToAnalyser').mockImplementation(() => {});

    await handleServerMessage({ type: 'chunk', utterance_id: 't1', audio_data: fakeWavBase64 });
    await Promise.resolve();
    await Promise.resolve();
    // Chunk1 finishes before final(t1) arrives -> queue is idle, turnFinalReceived is still false.
    fakeSource.onended?.();
    await Promise.resolve();
    expect(sent).toHaveLength(0);

    // Next turn's thinking arrives during the idle gap -> MUST NOT overwrite t1.
    await handleServerMessage({ type: 'thinking', utterance_id: 't2', text: 'next' });
    // Now final(t1) arrives -> ack fires for t1!
    await handleServerMessage({ type: 'final', utterance_id: 't1', text: 'done' });
    expect(sent).toHaveLength(1);
    expect(JSON.parse(sent[0]).metadata).toEqual({ utterance_id: 't1', channel: 'ai' });
  });
});
