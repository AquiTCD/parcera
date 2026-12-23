import React from 'react';
import { api } from '../../lib/api';
import { SectionProps } from './types';
import { FieldRow } from './shared';
import { Card, CardContent, CardHeader, CardTitle } from '../ui/card';
import { Label } from '../ui/label';
import { Input } from '../ui/input';
import { Switch } from '../ui/switch';
import { Button } from '../ui/button';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '../ui/select';
import { LogViewer } from '../logs/LogViewer';

export const DeveloperSection: React.FC<SectionProps> = ({
  settings,
  defaultSettings,
  updateRoot,
  updateNested,
}) => {
  return (
    <div className="space-y-6">
      <LogViewer />

      {/* ログ設定 */}
      <Card>
        <CardHeader>
          <CardTitle>ログ設定</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <Label>パフォーマンス計測ログを表示（[PERF]）</Label>
            </div>
            <Switch
              checked={settings.profile_mode ?? false}
              onCheckedChange={(v) => updateRoot('profile_mode', v)}
            />
          </div>
          <FieldRow label="ログを残す期間">
            <Select
              value={String(settings.log_retention_days ?? 30)}
              onValueChange={(v) => updateRoot('log_retention_days', Number(v))}
            >
              <SelectTrigger>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="7">7日</SelectItem>
                <SelectItem value="30">30日</SelectItem>
                <SelectItem value="90">90日</SelectItem>
                <SelectItem value="0">無期限（合計500MBまで）</SelectItem>
              </SelectContent>
            </Select>
          </FieldRow>
        </CardContent>
      </Card>

      {/* システム設定 */}
      <Card>
        <CardHeader>
          <CardTitle>システム設定</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <FieldRow label="WebSocketポート番号" restartRequired>
            <Input
              type="number"
              value={settings.app?.port ?? defaultSettings?.app?.port ?? 8676}
              onChange={(e) => updateNested('app', 'port', Number(e.target.value))}
            />
          </FieldRow>
          <div className="flex items-center justify-end gap-3 text-xs text-muted-foreground">
            <span>ポート番号は、保存してからアプリを再起動すると反映されます。</span>
            <Button type="button" variant="outline" size="sm" onClick={() => void api.restartApp()}>
              アプリを再起動
            </Button>
          </div>

          <FieldRow label="内部音声サンプリングレート (Hz)">
            <Select
              value={String(settings.app?.ai_audio_sample_rate ?? 16000)}
              onValueChange={(v) => updateNested('app', 'ai_audio_sample_rate', Number(v))}
            >
              <SelectTrigger>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="16000">16,000 Hz（TTS標準）</SelectItem>
                <SelectItem value="24000">24,000 Hz</SelectItem>
                <SelectItem value="32000">32,000 Hz</SelectItem>
                <SelectItem value="44100">44,100 Hz（CD音質）</SelectItem>
                <SelectItem value="48000">48,000 Hz（DVD音質）</SelectItem>
              </SelectContent>
            </Select>
          </FieldRow>

          <div className="flex items-center justify-between">
            <div>
              <Label>デバッグ情報表示</Label>
              <p className="text-xs text-muted-foreground">アバターウィンドウへのピークメーター・状態テキストを表示。</p>
            </div>
            <Switch
              checked={settings.avatars?.show_debug ?? false}
              onCheckedChange={(v) => updateNested('avatars', 'show_debug', v)}
            />
          </div>
        </CardContent>
      </Card>
    </div>
  );
};

