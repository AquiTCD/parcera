import React from 'react';
import type { SectionProps } from '../sections/types';
import { TwitchOverlayCard } from '../settings/TwitchOverlayCard';
import { CommentsCard } from '../settings/blocks/CommentsCard';
import { ObsUrlsCard } from '../settings/blocks/ObsUrlsCard';
import { TwitchCard } from '../settings/blocks/TwitchCard';
import { NumberRow, SelectRow, SettingsCard, SettingsPage } from '../settings/fields';
import { Button } from '../ui/button';

const SPEEDS = [
  { value: 'instant', label: 'なし' },
  { value: 'fast', label: '短め' },
  { value: 'natural', label: '標準' },
  { value: 'slow', label: '長め' },
];

const CONTENTS = [
  { id: 'stream-urls', label: 'URL' },
  { id: 'stream-twitch', label: 'Twitch' },
  { id: 'stream-comments', label: 'コメント' },
  { id: 'stream-events', label: 'イベント演出' },
];

const LIMITS = [
  { key: 'user_cooldown', label: '同一ユーザーのクールダウン（秒）', initial: 60 },
  { key: 'global_cooldown', label: '全体のクールダウン（秒）', initial: 10 },
  { key: 'max_queue_size', label: 'キューの最大数', initial: 3 },
  { key: 'queue_expiry_seconds', label: 'メッセージの有効期限（秒）', initial: 120 },
] as const;

export const StreamPage: React.FC<SectionProps> = (props) => {
  const { settings, defaultSettings, updateNested, setStatus } = props;
  const tw = settings.twitch || {};

  return (
    <SettingsPage title="配信" description="配信の準備。Twitch と OBS の設定です。">
      <nav aria-label="このページの目次" className="sticky -top-6 z-10 -mx-6 flex gap-2 bg-background px-6 py-2">
        {CONTENTS.map(({ id, label }) => (
          <Button
            key={id}
            type="button"
            variant="secondary"
            size="sm"
            onClick={() => document.getElementById(id)?.scrollIntoView({ block: 'start' })}
          >
            {label}
          </Button>
        ))}
      </nav>

      {/* scroll-mt keeps a heading clear of the contents bar above. */}
      <div id="stream-urls" className="scroll-mt-14">
        <ObsUrlsCard settings={settings} setStatus={setStatus} />
      </div>
      <div id="stream-twitch" className="scroll-mt-14">
        <TwitchCard {...props} />
      </div>
      <div id="stream-comments" className="scroll-mt-14">
        <CommentsCard {...props} />
      </div>
      <div id="stream-events" className="scroll-mt-14">
        <TwitchOverlayCard
          overlay={tw.overlay || {}}
          defaults={defaultSettings?.twitch?.overlay || {}}
          onChange={(next) => updateNested('twitch', 'overlay', next)}
          setStatus={setStatus}
        />
      </div>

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
