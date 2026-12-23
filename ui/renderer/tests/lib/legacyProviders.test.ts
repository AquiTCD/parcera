import { describe, expect, it } from 'vitest';
import { replaceRemovedProviders } from '../../lib/legacyProviders';
import type { ParceraSettings } from '../../../shared/types';

describe('replaceRemovedProviders', () => {
  it.each(['moonshine', 'faster_whisper'])('reads %s as speech_cpp and drops it as fallback', (removed) => {
    const saved = { stt: { provider: removed, fallback: { provider: removed } } } as ParceraSettings;

    const shown = replaceRemovedProviders(saved);

    expect(shown.stt?.provider).toBe('speech_cpp');
    expect(shown.stt?.fallback?.provider).toBe('');
    expect(saved.stt?.provider).toBe(removed);
  });

  it('keeps other providers', () => {
    const saved = { stt: { provider: 'google', fallback: { provider: 'azure' } } } as ParceraSettings;

    expect(replaceRemovedProviders(saved)).toEqual(saved);
  });

  it('accepts settings without an stt section', () => {
    expect(replaceRemovedProviders({} as ParceraSettings)).toEqual({});
  });
});
