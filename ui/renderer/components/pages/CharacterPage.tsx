import React from 'react';
import type { SectionProps } from '../sections/types';
import { SliderRow } from '../sections/shared';
import { DEFAULT_PORT } from '../../lib/comm';
import { LocalLLMProfileManager } from '../settings/LocalLLMProfileManager';
import { AboutYouCard, PersonalityCard } from '../settings/blocks/ProfileCards';
import { VoiceCard } from '../settings/blocks/VoiceCard';
import { LLM_PROVIDER_NAMES, THINKING_LEVELS, UNSET } from '../settings/constants';
import { SelectRow, SettingsCard, SettingsPage, SwitchRow } from '../settings/fields';

export const CharacterPage: React.FC<SectionProps> = (props) => {
  const { settings, updateProvider, setStatus } = props;
  const provider = settings.llm?.provider || 'gemini';
  const llm = settings.llm?.providers?.[provider];

  return (
    <SettingsPage title="キャラクター" description="どんな子にするか。">
      <PersonalityCard {...props} />
      <AboutYouCard {...props} />
      <VoiceCard {...props} />

      {provider === 'local' && (
        <LocalLLMProfileManager
          settings={settings}
          updateProvider={updateProvider}
          port={settings.app?.port || DEFAULT_PORT}
          setStatus={setStatus}
        />
      )}

      <SettingsCard
        detail
        title={`詳細: 返答の調子（${LLM_PROVIDER_NAMES[provider] ?? provider} 用）`}
        description="AI の提供元を変えると、この値も切り替わります。"
      >
        <SliderRow
          label="Temperature"
          description="表現のランダム性。高いほど独創的・多様な表現になります。"
          value={llm?.temperature ?? 0.7}
          min={0}
          max={2}
          step={0.05}
          onChange={(v) => updateProvider('llm', provider, 'temperature', v)}
        />
        {provider !== 'local' && (
          <SelectRow
            label="思考レベル"
            hint="思考が深いほど精度は上がりますが応答が遅くなります。非対応モデルでは自動的にデフォルト設定へフォールバックします。"
            value={llm?.thinking_level || UNSET}
            options={THINKING_LEVELS}
            onChange={(v) => updateProvider('llm', provider, 'thinking_level', v === UNSET ? '' : v)}
          />
        )}
        <SwitchRow
          label="会話履歴を保持"
          hint="有効にすると文脈精度が上がりますが、トークン消費・コスト・応答速度に影響します。長時間使用では定期的なリセットを推奨。"
          checked={llm?.persist_history ?? false}
          onChange={(v) => updateProvider('llm', provider, 'persist_history', v)}
        />
      </SettingsCard>
    </SettingsPage>
  );
};
