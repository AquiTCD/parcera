import React from 'react';
import { DEFAULT_PORT } from '../../lib/comm';
import type { ParceraSettings } from '../../../shared/types';
import { SpeechCppVoicePicker } from './SpeechCppVoicePicker';

const DEFAULT_SPEECH_CPP_ARGS = [
  'serve',
  'irodori-tts-v5-pdd4',
  '--host',
  '127.0.0.1',
  '--port',
  '18080',
  '--codec-decoder',
  'w768-48k',
];

interface SpeechCppVoiceCardProps {
  settings: ParceraSettings;
  defaultSettings?: ParceraSettings | null;
  updateProvider: (section: 'tts', provider: string, key: string, value: any) => void;
  setStatus?: (status: { message: string; type: '' | 'success' | 'error' }) => void;
}

export const SpeechCppVoiceCard: React.FC<SpeechCppVoiceCardProps> = ({
  settings,
  defaultSettings,
  updateProvider,
  setStatus,
}) => {
  const port = settings.app?.port || DEFAULT_PORT;
  const sc = settings.tts?.providers?.speech_cpp;
  const activeVoice = sc?.voice && sc.voice !== 'none' ? sc.voice : '';
  const twitchTtsVoice = settings.twitch?.tts?.voice?.trim() || '';
  const currentArgs = Array.isArray(sc?.args)
    ? sc.args
    : Array.isArray(defaultSettings?.tts?.providers?.speech_cpp?.args)
      ? defaultSettings.tts.providers.speech_cpp.args
      : DEFAULT_SPEECH_CPP_ARGS;

  return (
    <SpeechCppVoicePicker
      port={port}
      value={activeVoice}
      currentArgs={currentArgs}
      speed={settings.tts?.settings?.speedScale}
      otherReferencedVoices={twitchTtsVoice ? [twitchTtsVoice] : []}
      setStatus={setStatus}
      onChangeVoice={(name, nextArgs) => {
        updateProvider('tts', 'speech_cpp', 'args', nextArgs);
        updateProvider('tts', 'speech_cpp', 'voice', name);
        updateProvider('tts', 'speech_cpp', 'voice_caption', '');
      }}
      onDeleteVoice={(_name, nextArgs) => {
        updateProvider('tts', 'speech_cpp', 'args', nextArgs);
        updateProvider('tts', 'speech_cpp', 'voice', '');
      }}
    />
  );
};
