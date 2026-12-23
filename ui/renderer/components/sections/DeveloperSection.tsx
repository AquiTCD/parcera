import React, { useEffect, useRef, useState } from 'react';
import { api } from '../../lib/api';
import { SectionProps } from './types';
import { FieldRow } from './shared';
import { Card, CardContent, CardHeader, CardTitle } from '../ui/card';
import { Label } from '../ui/label';
import { Input } from '../ui/input';
import { Switch } from '../ui/switch';
import { Button } from '../ui/button';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '../ui/select';
import type { LogRecord } from '../../../shared/types';

const formatLogLine = (l: LogRecord) => `[${l.ts}] [${l.level}] [${l.cat}] ${l.msg}`;

const logColor = (l: LogRecord) => {
  if (l.level === 'ERROR' || l.level === 'CRITICAL') return 'text-red-400';
  if (l.level === 'WARNING') return 'text-amber-400';
  if (l.cat === 'conversation') return 'text-cyan-400';
  if (l.cat === 'integration') return 'text-yellow-400';
  if (l.level === 'DEBUG') return 'text-stone-600';
  return 'text-stone-400';
};

export const DeveloperSection: React.FC<SectionProps> = ({
  settings,
  defaultSettings,
  updateRoot,
  updateNested,
}) => {
  const [logs, setLogs] = useState<LogRecord[]>([]);
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    api.getLogHistory().then((history) => {
      setLogs(history.slice(-100));
    });
    return api.onLogMessage((log) => {
      setLogs((prev) => [...prev.slice(-100), log]);
    });
  }, []);

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [logs]);

  return (
    <div className="space-y-6">
      {/* ログビューア */}
      <Card>
        <CardHeader>
          <div className="flex items-center justify-between">
            <CardTitle>ログビューア</CardTitle>
            <div className="flex gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  const text = logs.map(formatLogLine).join('\n');
                  navigator.clipboard.writeText(text).catch(() => {});
                }}
              >
                コピー
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  const text = logs.map(formatLogLine).join('\n');
                  const blob = new Blob([text], { type: 'text/plain' });
                  const url = URL.createObjectURL(blob);
                  const a = document.createElement('a');
                  a.href = url;
                  const ts = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
                  a.download = `parcera-log-${ts}.txt`;
                  a.click();
                  URL.revokeObjectURL(url);
                }}
              >
                保存
              </Button>
              <Button variant="outline" size="sm" onClick={() => setLogs([])}>
                クリア
              </Button>
            </div>
          </div>
        </CardHeader>
        <CardContent>
          <div
            ref={scrollRef}
            className="log-viewer bg-stone-950 border border-border rounded-md p-3 h-64 overflow-y-auto text-xs font-mono"
          >
            {logs.length === 0 && (
              <div className="text-muted-foreground/50">ログを待機中...</div>
            )}
            {logs.map((log, i) => (
              <div key={i} className="mb-1">
                <span className="text-stone-600 mr-2">[{log.ts}]</span>
                <span className={logColor(log)}>{log.msg}</span>
              </div>
            ))}
          </div>
        </CardContent>
      </Card>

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

