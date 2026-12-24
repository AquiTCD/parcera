import React from 'react';
import type { SectionProps } from '../sections/types';
import { TwitchOverlayCard } from '../settings/TwitchOverlayCard';
import { CommentsCard } from '../settings/blocks/CommentsCard';
import { ObsUrlsCard } from '../settings/blocks/ObsUrlsCard';
import { TwitchCard } from '../settings/blocks/TwitchCard';
import { NumberRow, SelectRow, SettingsCard, SettingsPage } from '../settings/fields';

const SPEEDS = [
  { value: 'instant', label: 'なし' },
  { value: 'fast', label: '短め' },
  { value: 'natural', label: '標準' },
  { value: 'slow', label: '長め' },
];

const LIMITS = [
  { key: 'user_cooldown', label: '同一ユーザーのクールダウン（秒）', initial: 60 },
  { key: 'global_cooldown', label: '全体のクールダウン（秒）', initial: 30 },
  { key: 'max_queue_size', label: 'キューの最大数', initial: 5 },
  { key: 'queue_expiry_seconds', label: 'メッセージの有効期限（秒）', initial: 120 },
] as const;

export const StreamPage: React.FC<SectionProps> = (props) => {
  const { settings, defaultSettings, updateNested, setStatus } = props;
  const tw = settings.twitch || {};

  return (
    <SettingsPage title="配信" description="配信の準備。Twitch と OBS の設定です。">
      <ObsUrlsCard settings={settings} setStatus={setStatus} />
      <TwitchCard {...props} />
      <CommentsCard {...props} />
      <TwitchOverlayCard
        overlay={tw.overlay || {}}
        defaults={defaultSettings?.twitch?.overlay || {}}
        onChange={(next) => updateNested('twitch', 'overlay', next)}
        setStatus={setStatus}
      />

      <SettingsCard detail title="詳細: 反応の間隔">
        <SelectRow
          label="反応までの待ち時間"
          value={tw.response_speed || 'natural'}
          options={SPEEDS}
          onChange={(v) => updateNested('twitch', 'response_speed', v)}
        />
        <div className="grid grid-cols-2 gap-4">
          {LIMITS.map(({ key, label, initial }) => (
            <NumberRow
              key={key}
              label={label}
              value={tw[key] ?? defaultSettings?.twitch?.[key] ?? initial}
              onChange={(v) => updateNested('twitch', key, v)}
            />
          ))}
        </div>
      </SettingsCard>
    </SettingsPage>
  );
};
