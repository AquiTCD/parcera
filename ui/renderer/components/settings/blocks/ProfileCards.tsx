import React from 'react';
import type { SectionProps } from '../../sections/types';
import { SettingsCard, TextRow } from '../fields';

type Fields = ReadonlyArray<readonly [key: string, label: string]>;

const PERSONALITY: Fields[] = [
  [['name', '名前']],
  [['species', '種族'], ['gender', '性別']],
  [['personality', '性格']],
  [['tone', '口調']],
  [['first_person', '一人称'], ['hobbies', '趣味']],
];

const YOU: Fields[] = [
  [['name', 'あなたの名前'], ['calling', 'AIからの呼び方']],
  [['gender', '性別']],
];

const ProfileCard: React.FC<
  Pick<SectionProps, 'settings' | 'defaultSettings' | 'updateNested'> & {
    title: string;
    section: 'ai_profile' | 'user_profile';
    rows: Fields[];
  }
> = ({ title, section, rows, settings, defaultSettings, updateNested }) => {
  const values = (settings[section] ?? {}) as Record<string, string | undefined>;
  const defaults = (defaultSettings?.[section] ?? {}) as Record<string, string | undefined>;
  return (
    <SettingsCard title={title}>
      {rows.map((row) => (
        <div key={row[0][0]} className={row.length > 1 ? 'grid grid-cols-2 gap-4' : undefined}>
          {row.map(([key, label]) => (
            <TextRow
              key={key}
              label={label}
              value={values[key] ?? ''}
              placeholder={defaults[key]}
              onChange={(v) => updateNested(section, key, v)}
            />
          ))}
        </div>
      ))}
    </SettingsCard>
  );
};

export const PersonalityCard: React.FC<SectionProps> = (props) => (
  <ProfileCard {...props} title="性格・プロフィール" section="ai_profile" rows={PERSONALITY} />
);

export const AboutYouCard: React.FC<SectionProps> = (props) => (
  <ProfileCard {...props} title="あなたのこと" section="user_profile" rows={YOU} />
);
