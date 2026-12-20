import { describe, it, expect } from 'vitest';
import { syncAddVoiceArgs } from '../components/settings/SpeechCppVoicePicker';

describe('syncAddVoiceArgs', () => {
  const voices = [
    { name: 'ai_voice', path: '/voices/ai_voice.voice.gguf', size_bytes: 1024 },
    { name: 'reader_voice', path: '/voices/reader_voice.voice.gguf', size_bytes: 2048 },
    { name: 'old_voice', path: '/voices/old_voice.voice.gguf', size_bytes: 512 },
  ];

  it('keeps both referenced voices and prunes unreferenced --add-voice entries', () => {
    const baseArgs = [
      'serve',
      'irodori-tts-v5-pdd4',
      '--port',
      '18080',
      '--add-voice',
      'old_voice=/voices/old_voice.voice.gguf',
      '--add-voice',
      'ai_voice=/voices/ai_voice.voice.gguf',
    ];

    const next = syncAddVoiceArgs(baseArgs, ['ai_voice', 'reader_voice', 'ai_voice'], voices);
    expect(next).toEqual([
      'serve',
      'irodori-tts-v5-pdd4',
      '--port',
      '18080',
      '--add-voice',
      'ai_voice=/voices/ai_voice.voice.gguf',
      '--add-voice',
      'reader_voice=/voices/reader_voice.voice.gguf',
    ]);
  });

  it('preserves existing --add-voice path when voices list has not loaded that entry yet', () => {
    const baseArgs = [
      'serve',
      'irodori-tts-v5-pdd4',
      '--add-voice',
      'unsaved_other=/tmp/unsaved.voice.gguf',
    ];
    const next = syncAddVoiceArgs(baseArgs, ['unsaved_other', 'reader_voice'], voices);
    expect(next).toEqual([
      'serve',
      'irodori-tts-v5-pdd4',
      '--add-voice',
      'unsaved_other=/tmp/unsaved.voice.gguf',
      '--add-voice',
      'reader_voice=/voices/reader_voice.voice.gguf',
    ]);
  });
});
