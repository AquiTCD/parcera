import React from 'react';
import type { SectionProps } from '../sections/types';
import { KnowledgePresetsCard } from '../settings/KnowledgePresetsCard';
import { PageLink, SelectRow, SettingsCard, SettingsPage } from '../settings/fields';

const MODES = [
  { value: 'soliloquy', label: '独り言（観戦者モード）' },
  { value: 'conversation', label: '会話（チャットモード）' },
];

const SENSITIVITIES = [
  { value: 'high', label: '高（よく返事する）' },
  { value: 'medium', label: '中（バランス）' },
  { value: 'low', label: '低（控えめ）' },
];

/** Whether the AI service in use still lacks the key it cannot talk without. */
const needsApiKey = (settings: SectionProps['settings']) => {
  const provider = settings.llm?.provider || 'gemini';
  return (provider === 'gemini' || provider === 'openai') && !settings.llm?.providers?.[provider]?.api_key;
};

export const SituationPage: React.FC<SectionProps> = ({ settings, updateRoot, updateNested, setStatus, onNavigate }) => (
  <SettingsPage title="シチュエーション" description="今どんな状況で話すか。よく変える設定です。">
    {needsApiKey(settings) && (
      <div className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2">
        <PageLink to="setup" label="セットアップで設定する" onNavigate={onNavigate}>
          会話を始めるには AI の API キーが必要です。
        </PageLink>
      </div>
    )}

    <KnowledgePresetsCard settings={settings} updateRoot={updateRoot} setStatus={setStatus} />

    <SettingsCard title="会話のしかた">
      <SelectRow
        label="対話モード"
        value={settings.user_profile?.mode || 'soliloquy'}
        options={MODES}
        onChange={(v) => updateNested('user_profile', 'mode', v)}
      />
      <SelectRow
        label="反応頻度"
        value={settings.response_sensitivity || 'medium'}
        options={SENSITIVITIES}
        onChange={(v) => updateRoot('response_sensitivity', v)}
      />
    </SettingsCard>
  </SettingsPage>
);
