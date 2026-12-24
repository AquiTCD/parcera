import React, { useEffect, useState } from 'react';
import type { SectionProps } from '../sections/types';
import { SliderRow } from '../sections/shared';
import { buildServerUrl, DEFAULT_PORT } from '../../lib/comm';
import { Hint, ListRow, NumberRow, SelectRow, SettingsCard, SettingsPage, SwitchRow } from '../settings/fields';

const SYSTEM_DEFAULT = { value: 'default', label: 'システムデフォルト' };

const ENGINES = [
  { value: 'energy', label: '音量で判定（下の閾値を使う）' },
  { value: 'silero', label: 'Silero VAD で判定（声かどうかを見る）' },
];

const TRANSCRIPT_MODES = [
  { value: 'intended', label: 'intended（意図重視・読みやすく整形）' },
  { value: 'verbatim', label: 'verbatim（逐語）' },
];

export const MicPage: React.FC<SectionProps> = ({
  settings,
  defaultSettings,
  updateRoot,
  updateNested,
  updateProvider,
}) => {
  const [devices, setDevices] = useState([SYSTEM_DEFAULT]);
  const port = settings.app?.port || DEFAULT_PORT;

  useEffect(() => {
    fetch(buildServerUrl(port, '/config/mic-devices'))
      .then((r) => r.json())
      .then((list: { value: string; label: string }[]) => {
        if (list.length > 0) setDevices([SYSTEM_DEFAULT, ...list]);
      })
      .catch(() => {/* server not yet ready — keep default only */});
  }, [port]);

  const vad = settings.vad;
  const defaults = defaultSettings?.vad;
  const speechCpp = (settings.stt?.provider || 'speech_cpp') === 'speech_cpp';
  const stt = settings.stt?.providers?.speech_cpp;
  const silence = vad?.silence_duration_threshold ?? defaults?.silence_duration_threshold ?? 0.8;
  const maxDuration = vad?.max_duration ?? defaults?.max_duration ?? 30;
  const merge = settings.merge_request_threshold ?? defaultSettings?.merge_request_threshold ?? 0.5;

  return (
    <SettingsPage title="マイク" description="聞き取りがうまくいかないときはここ。">
      <SettingsCard title="マイク">
        <SelectRow
          label="使用するマイク"
          value={settings.app?.mic_device_id ?? 'default'}
          options={devices}
          onChange={(v) => updateNested('app', 'mic_device_id', v)}
        />
        <SwitchRow
          label="起動時ミュート"
          checked={vad?.start_muted ?? false}
          onChange={(v) => updateNested('vad', 'start_muted', v)}
        />
      </SettingsCard>

      <SettingsCard title="聞き取り">
        <SelectRow
          label="発話の検出方法"
          value={vad?.engine ?? 'energy'}
          options={ENGINES}
          onChange={(v) => updateNested('vad', 'engine', v)}
        />
        <SliderRow
          label="音量閾値 (dB)"
          description={
            vad?.engine === 'silero'
              ? 'Silero VAD では聞き取りの判定には使いません。あなたのアバターの口の動きと、Silero が使えないときの判定に使います。'
              : '発話と判定する最小音量レベル。0 に近いほど反応が鈍くなります。'
          }
          value={vad?.volume_db_threshold ?? defaults?.volume_db_threshold ?? -20}
          min={-60}
          max={0}
          step={1}
          unit=" dB"
          onChange={(v) => updateNested('vad', 'volume_db_threshold', v)}
        />
        <div className="grid grid-cols-2 gap-4">
          <NumberRow
            label="発話終了判定の無音時間 (秒)"
            step="0.1"
            value={silence}
            onChange={(v) => updateNested('vad', 'silence_duration_threshold', v)}
          />
          <NumberRow
            label="最大録音時間 (秒)"
            step="1"
            value={maxDuration}
            onChange={(v) => updateNested('vad', 'max_duration', v)}
          />
        </div>
        <NumberRow
          label="発話の結合待機時間 (秒)"
          step="0.1"
          value={merge}
          onChange={(v) => updateRoot('merge_request_threshold', v)}
        />
      </SettingsCard>

      <SettingsCard title="言葉">
        {speechCpp && (
          <ListRow
            label="認識させたい単語（カンマ区切り・最小限推奨）"
            hint="単語数を増やすと 1 語あたりのブーストが弱まります（例: 「パルセラ」など最優先の造語のみ）。"
            placeholder="パルセラ"
            value={stt?.keywords ?? []}
            onChange={(v) => updateProvider('stt', 'speech_cpp', 'keywords', v)}
          />
        )}
        <ListRow
          label="無視するフレーズ"
          placeholder="カンマ区切りで複数指定"
          value={settings.stt?.ignore_sentences ?? []}
          onChange={(v) => updateNested('stt', 'ignore_sentences', v)}
        />
      </SettingsCard>

      {speechCpp && (
        <SettingsCard detail title="詳細">
          <SelectRow
            label="文字起こしモード"
            value={stt?.transcript_mode ?? 'intended'}
            options={TRANSCRIPT_MODES}
            onChange={(v) => updateProvider('stt', 'speech_cpp', 'transcript_mode', v)}
          />
          <Hint>認識させたい単語と文字起こしモードは、認識エンジンが speech.cpp のときだけ使われます。</Hint>
        </SettingsCard>
      )}
    </SettingsPage>
  );
};
