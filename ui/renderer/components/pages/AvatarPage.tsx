import React from 'react';
import type { SectionProps } from '../sections/types';
import { AvatarColumn } from '../settings/visuals/AvatarColumn';
import { BreatheAnimationSettings } from '../settings/visuals/BreatheAnimationSettings';
import { WindowSettingsSection } from '../settings/WindowSettingsSection';
import { PageLink, SettingsCard, SettingsPage } from '../settings/fields';

const SIDES = [
  { type: 'ai', label: 'AIアバター パス' },
  { type: 'user', label: 'あなたのアバター パス' },
] as const;

export const AvatarPage: React.FC<SectionProps> = ({
  settings,
  defaultSettings,
  updateNested,
  handleSelectDir,
  onNavigate,
}) => (
  <SettingsPage title="アバター" description="AI とあなたの見た目。">
    <PageLink to="stream" label="配信ページの URL" onNavigate={onNavigate}>
      OBS にアバターを出すときは
    </PageLink>

    <SettingsCard title="画像">
      <div className="grid grid-cols-2 gap-4">
        {SIDES.map(({ type, label }) => (
          <AvatarColumn
            key={type}
            type={type}
            label={label}
            settings={settings}
            defaultSettings={defaultSettings}
            updateNested={updateNested}
            handleSelectDir={handleSelectDir}
          />
        ))}
      </div>
    </SettingsCard>

    <SettingsCard title="ウィンドウ">
      <div className="grid grid-cols-2 gap-4">
        {SIDES.map(({ type }) => (
          <WindowSettingsSection
            key={type}
            type={type}
            settings={settings}
            defaultSettings={defaultSettings}
            updateNested={updateNested}
          />
        ))}
      </div>
    </SettingsCard>

    <SettingsCard title="動き">
      <BreatheAnimationSettings
        settings={settings}
        defaultSettings={defaultSettings}
        updateNested={updateNested}
      />
    </SettingsCard>
  </SettingsPage>
);
