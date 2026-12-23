import React from 'react';
import { ParceraSettings, STTFallbackSettings as STTFallbackConfig, STTProviderConfig } from '../../../shared/types';
import { FieldRow, PasswordField } from '../sections/shared';
import { Input } from '../ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '../ui/select';

interface STTFallbackSettingsProps {
  settings: ParceraSettings;
  updateNested: (section: keyof ParceraSettings, key: string, value: unknown) => void;
}

/**
 * Renders configuration for the optional secondary (fallback) STT recognizer
 * used when the primary STT hits rate limits or times out.
 */
export const STTFallbackSettings: React.FC<STTFallbackSettingsProps> = ({
  settings,
  updateNested,
}) => {
  const fallback: STTFallbackConfig = settings.stt?.fallback ?? {};
  const fbProvider = fallback.provider || '';
  const cooldownHours = Math.max(1, Math.round((fallback.cooldown_seconds ?? 10800) / 3600));
  const providerCfg: STTProviderConfig = (fbProvider && fallback.providers?.[fbProvider]) || {};

  const updateFallbackField = (patch: Partial<STTFallbackConfig>) => {
    updateNested('stt', 'fallback', {
      ...fallback,
      ...patch,
    });
  };

  const updateFallbackProviderField = (field: keyof STTProviderConfig, value: unknown) => {
    if (!fbProvider) return;
    updateFallbackField({
      providers: {
        ...(fallback.providers ?? {}),
        [fbProvider]: {
          ...providerCfg,
          [field]: value,
        },
      },
    });
  };

  return (
    <div className="space-y-4 rounded-md border border-border/60 bg-muted/20 p-4">
      <div>
        <h5 className="text-sm font-semibold">フォールバックSTT（2nd）</h5>
        <p className="text-xs text-muted-foreground mt-0.5">
          1stのSTTが利用制限（429）やタイムアウトで失敗したときに自動で切り替えます（遅延ロード）。
        </p>
      </div>

      <FieldRow label="フォールバック先プロバイダー" restartRequired>
        <Select
          value={fbProvider || '__none__'}
          onValueChange={(val) => updateFallbackField({ provider: val === '__none__' ? '' : val })}
        >
          <SelectTrigger aria-label="フォールバックSTTプロバイダー">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="__none__">使用しない（1stのみ）</SelectItem>
            <SelectItem value="google">Google Cloud STT</SelectItem>
            <SelectItem value="azure">Azure Speech to Text</SelectItem>
          </SelectContent>
        </Select>
      </FieldRow>

      {fbProvider && (
        <>
          <FieldRow label="復帰チェック間隔（時間）">
            <Input
              type="number"
              min={1}
              value={cooldownHours}
              onChange={(e) => {
                const hours = Math.max(1, Number(e.target.value) || 1);
                updateFallbackField({ cooldown_seconds: hours * 3600 });
              }}
            />
            <p className="text-xs text-muted-foreground mt-1">
              2ndへ切り替え後、この時間だけ1stをスキップし、経過後に1stへの復帰を再試行します。
            </p>
          </FieldRow>

          {(fbProvider === 'google' || fbProvider === 'azure') && (
            <FieldRow label="APIキー">
              <PasswordField
                value={providerCfg.api_key ?? ''}
                onChange={(v) => updateFallbackProviderField('api_key', v)}
              />
            </FieldRow>
          )}
        </>
      )}
    </div>
  );
};
