import { describe, it, expect, vi, beforeEach } from 'vitest';

const createdOptions: AudioContextOptions[] = [];
let mockFreqBins: number[] = [];

class MockAudioContext {
  sampleRate: number;
  destination = {};
  constructor(options: AudioContextOptions = {}) {
    createdOptions.push(options);
    this.sampleRate = options.sampleRate ?? 48000;
  }
  createAnalyser() {
    return {
      fftSize: 512,
      smoothingTimeConstant: 0.2,
      connect: vi.fn(),
      getFloatFrequencyData: (buf: Float32Array) => {
        buf.fill(-120);
        for (let i = 0; i < Math.min(buf.length, mockFreqBins.length); i++) {
          buf[i] = mockFreqBins[i];
        }
      },
      getFloatTimeDomainData: (buf: Float32Array) => buf.fill(0),
    };
  }
  createGain() {
    return {
      gain: { value: 0 },
      connect: vi.fn(),
    };
  }
}

describe('audio.ts sample-rate decoupling & vowel centroid cap', () => {
  beforeEach(() => {
    vi.resetModules();
    createdOptions.length = 0;
    mockFreqBins = [];
    vi.stubGlobal('AudioContext', MockAudioContext);
  });

  it('uses 48000Hz for AI playback window by default', async () => {
    const { state } = await import('../../lib/state');
    const { initAudioContext } = await import('../../lib/audio');
    state.avatarType = 'ai';
    state.settings = { app: { ai_audio_sample_rate: 16000 } };

    initAudioContext();
    expect(createdOptions[0]?.sampleRate).toBe(48000);
  });

  it('keeps 16000Hz for User mic capture window', async () => {
    const { state } = await import('../../lib/state');
    const { initAudioContext } = await import('../../lib/audio');
    state.avatarType = 'user';
    state.settings = { app: { ai_audio_sample_rate: 16000, ai_playback_sample_rate: 48000 } };

    initAudioContext();
    expect(createdOptions[0]?.sampleRate).toBe(16000);
  });

  it('ignores energy above 8kHz when classifying vowels at 48kHz', async () => {
    const { state } = await import('../../lib/state');
    const { initAudioContext, getVowel } = await import('../../lib/audio');
    state.avatarType = 'ai';
    state.settings = { app: { ai_playback_sample_rate: 48000 } };

    initAudioContext();
    // 256 bins over 0..24000 Hz => 93.75 Hz per bin.
    // Strong energy at ~937 Hz (bin 10 -> vowel 'o') and huge sibilance at ~15 kHz (bin 160).
    mockFreqBins = new Array(256).fill(-120);
    mockFreqBins[10] = -10;
    mockFreqBins[160] = 0;

    expect(getVowel()).toBe('o');
  });
});
