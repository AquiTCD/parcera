import type { ParceraSettings } from '../../shared/types';

const REMOVED_STT_PROVIDERS = ['moonshine', 'faster_whisper'];

/** Shows settings naming a removed recognizer the way Python reads them (core/config.py). */
export function replaceRemovedProviders(settings: ParceraSettings): ParceraSettings {
  const stt = settings?.stt;
  if (!stt) return settings;

  const next = { ...stt };
  if (next.provider && REMOVED_STT_PROVIDERS.includes(next.provider)) {
    next.provider = 'speech_cpp';
  }
  if (next.fallback?.provider && REMOVED_STT_PROVIDERS.includes(next.fallback.provider)) {
    next.fallback = { ...next.fallback, provider: '' };
  }
  return { ...settings, stt: next };
}
