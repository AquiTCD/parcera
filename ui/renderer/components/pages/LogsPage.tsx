import React from 'react';
import type { SectionProps } from '../sections/types';
import { LogViewer } from '../logs/LogViewer';
import { SelectRow, SettingsCard, SettingsPage, SwitchRow } from '../settings/fields';

const RETENTION = [
  { value: '7', label: '7日' },
  { value: '30', label: '30日' },
  { value: '90', label: '90日' },
  { value: '0', label: '無期限（合計500MBまで）' },
];

export const LogsPage: React.FC<SectionProps> = ({ settings, updateRoot, updateNested }) => (
  <SettingsPage title="ログ" description="困ったときに確認する記録と診断。">
    <LogViewer />

    <SettingsCard title="ログの残し方">
      <SelectRow
        label="ログを残す期間"
        value={String(settings.log_retention_days ?? 30)}
        options={RETENTION}
        onChange={(v) => updateRoot('log_retention_days', Number(v))}
      />
      <SwitchRow
        label="パフォーマンス計測ログを表示（[PERF]）"
        checked={settings.profile_mode ?? false}
        onChange={(v) => updateRoot('profile_mode', v)}
      />
    </SettingsCard>

    <SettingsCard title="診断">
      <SwitchRow
        label="デバッグ情報表示"
        hint="アバターウィンドウへのピークメーター・状態テキストを表示。"
        checked={settings.avatars?.show_debug ?? false}
        onChange={(v) => updateNested('avatars', 'show_debug', v)}
      />
      <SwitchRow
        label="Silero の判定も裏でログに記録する（比較用）"
        hint="発話の検出方法が「音量で判定」のときに使えます。"
        checked={settings.vad?.shadow_silero ?? false}
        disabled={(settings.vad?.engine ?? 'energy') !== 'energy'}
        onChange={(v) => updateNested('vad', 'shadow_silero', v)}
      />
    </SettingsCard>
  </SettingsPage>
);
