import React, { useEffect, useRef, useState } from 'react';
import { api } from '../../lib/api';
import type {
  TwitchOverlayEventKey,
  TwitchOverlayEventSettings,
  TwitchOverlaySettings,
} from '../../../shared/types';
import type { SectionProps } from '../sections/types';
import { FieldRow, SliderRow } from '../sections/shared';
import { Card, CardContent, CardHeader, CardTitle } from '../ui/card';
import { Label } from '../ui/label';
import { Input } from '../ui/input';
import { Switch } from '../ui/switch';
import { Button } from '../ui/button';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '../ui/select';
import { buildServerUrl, DEFAULT_PORT } from '../../lib/comm';

const EVENTS: Array<{ key: TwitchOverlayEventKey; label: string }> = [
  { key: 'follow', label: 'フォロー' },
  { key: 'subscribe', label: 'サブスク（新規）' },
  { key: 'resubscribe', label: 'サブスク（継続）' },
  { key: 'gift', label: 'ギフトサブ' },
  { key: 'raid', label: 'レイド' },
  { key: 'bits', label: 'ビッツ' },
  { key: 'first_in_stream', label: '初コメント（配信ごと）' },
  { key: 'first_ever', label: 'はじめまして（人生初コメント）' },
];

const SOUNDS = [
  { value: 'chime', label: 'チャイム' },
  { value: 'bell', label: 'ベル' },
  { value: 'pop', label: 'ポップ' },
  { value: 'sparkle', label: 'キラキラ' },
  { value: 'fanfare', label: 'ファンファーレ' },
  { value: 'none', label: 'なし' },
];

const TRANSITIONS = [
  { value: 'fade', label: 'フェード' },
  { value: 'pop', label: 'ポップ' },
  { value: 'slide_up', label: '下からスライド' },
  { value: 'slide_down', label: '上からスライド' },
];

const CUSTOM = 'custom';

const fileName = (path: string) => path.split(/[\\/]/).pop() || path;

/** file:// URI of a browser source page, falling back to the HTTP URL. */
function useSourceUrl(port: number, page: 'obs-events'): string {
  const [fileUri, setFileUri] = useState<string | null>(null);
  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const load = async () => {
      try {
        const res = await fetch(buildServerUrl(port, `/config/${page}-html-path`));
        const data = res.ok ? await res.json() : null;
        if (active && data?.file_uri) {
          setFileUri(data.file_uri);
          return;
        }
      } catch {
        // Server may still be starting up.
      }
      if (active) timer = setTimeout(() => void load(), 2000);
    };
    void load();
    return () => {
      active = false;
      if (timer) clearTimeout(timer);
    };
  }, [port, page]);

  if (!fileUri) return buildServerUrl(port, `/config/${page}.html`);
  return port === DEFAULT_PORT ? fileUri : `${fileUri}?port=${port}`;
}

interface Props {
  overlay: TwitchOverlaySettings;
  defaults: TwitchOverlaySettings;
  port: number;
  onChange: (next: TwitchOverlaySettings) => void;
  setStatus: SectionProps['setStatus'];
}

export const TwitchOverlayCard: React.FC<Props> = ({ overlay, defaults, port, onChange, setStatus }) => {
  const eventsUrl = useSourceUrl(port, 'obs-events');

  const latest = useRef(overlay);
  latest.current = overlay;

  const eventOf = (key: TwitchOverlayEventKey, from = overlay): TwitchOverlayEventSettings => ({
    ...defaults.events?.[key],
    ...from.events?.[key],
  });

  const setEvent = (key: TwitchOverlayEventKey, patch: TwitchOverlayEventSettings) => {
    const current = latest.current;
    onChange({
      ...current,
      events: { ...current.events, [key]: { ...eventOf(key, current), ...patch } },
    });
  };

  const copy = async (url: string) => {
    try {
      await navigator.clipboard.writeText(url);
      setStatus({ message: 'URLをコピーしました', type: 'success' });
    } catch {
      setStatus({ message: 'コピーに失敗しました。URLを手動でコピーしてください。', type: 'error' });
    }
  };

  const test = async (key: string, overrides?: Record<string, unknown>) => {
    try {
      const res = await api.twitchTestOverlay(key, overrides);
      if (!res.success) setStatus({ message: res.error || 'テスト表示に失敗しました', type: 'error' });
    } catch (e) {
      setStatus({ message: `テスト表示に失敗しました: ${e}`, type: 'error' });
    }
  };

  const pick = async (key: TwitchOverlayEventKey, kind: 'image' | 'sound') => {
    const path = await api.selectOverlayAsset(kind);
    if (path) setEvent(key, kind === 'image' ? { image: path } : { sound: path });
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle>OBS イベント演出</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <FieldRow label="演出ソース">
          <div className="flex items-center gap-2">
            <code className="flex-1 truncate rounded bg-muted px-2 py-1 text-xs font-mono">{eventsUrl}</code>
            <Button variant="outline" size="sm" onClick={() => copy(eventsUrl)}>演出URLをコピー</Button>
          </div>
        </FieldRow>
        <ul className="list-disc pl-4 text-xs text-muted-foreground space-y-1">
          <li>演出ソースは1つだけ作り、各シーンでは「既存を追加」で使い回してください。</li>
          <li>演出はソースいっぱいに出ます。大きさと位置は OBS 側で決めてください。</li>
          <li>効果音を配信に乗せるには「OBS 経由で音声を制御」を ON にしてください。</li>
        </ul>

        <SliderRow
          label="効果音の音量"
          value={overlay.volume ?? defaults.volume ?? 0.6}
          min={0}
          max={1}
          step={0.05}
          onChange={(volume) => onChange({ ...overlay, volume })}
        />
        <SliderRow
          label="表示時間（秒）"
          value={overlay.duration_seconds ?? defaults.duration_seconds ?? 5}
          min={1}
          max={20}
          step={1}
          onChange={(duration_seconds) => onChange({ ...overlay, duration_seconds })}
        />
        <SliderRow
          label="文字の高さ（0=上、100=下）"
          value={overlay.text_position ?? defaults.text_position ?? 90}
          min={0}
          max={100}
          step={1}
          decimals={0}
          onChange={(text_position) => onChange({ ...overlay, text_position })}
        />
        <SliderRow
          label="文字サイズ（ソースに対する割合）"
          value={overlay.text_size ?? defaults.text_size ?? 6}
          min={2}
          max={20}
          step={1}
          decimals={0}
          unit="%"
          onChange={(text_size) => onChange({ ...overlay, text_size })}
        />
        <div className="flex items-center justify-between">
          <Label htmlFor="overlay-text-color" className="text-sm font-medium">文字の色</Label>
          <input
            id="overlay-text-color"
            type="color"
            className="h-8 w-14 cursor-pointer rounded border bg-transparent"
            value={overlay.text_color ?? defaults.text_color ?? '#ffffff'}
            onChange={(e) => onChange({ ...overlay, text_color: e.target.value })}
          />
        </div>

        <p className="text-xs text-muted-foreground">画像・音声ファイル・音量・表示時間は、保存後に反映されます。</p>

        {EVENTS.map(({ key, label }) => {
          const event = eventOf(key);
          const sound = event.sound || 'chime';
          const isCustom = !SOUNDS.some((s) => s.value === sound);
          return (
            <details key={key} className="rounded border px-3 py-2">
              <summary className="cursor-pointer text-sm">
                {label}
                {event.enabled === false && <span className="ml-2 text-xs text-muted-foreground">OFF</span>}
              </summary>
              <div className="space-y-3 pt-3">
                <div className="flex items-center justify-between">
                  <Label className="text-xs">表示する</Label>
                  <Switch checked={event.enabled !== false} onCheckedChange={(v) => setEvent(key, { enabled: v })} />
                </div>
                <FieldRow label="メッセージ（{name} {viewers} {months} {count}）">
                  <Input value={event.message ?? ''} placeholder="空欄ならメッセージなし" onChange={(e) => setEvent(key, { message: e.target.value })} />
                </FieldRow>
                <FieldRow label="画像（PNG / GIF / WebP）">
                  <div className="flex items-center gap-2">
                    <span className="flex-1 truncate text-xs text-muted-foreground">
                      {event.image ? fileName(event.image) : 'なし'}
                    </span>
                    <Button variant="outline" size="sm" onClick={() => pick(key, 'image')}>選択</Button>
                    {event.image && (
                      <Button variant="ghost" size="sm" onClick={() => setEvent(key, { image: '' })}>解除</Button>
                    )}
                  </div>
                </FieldRow>
                <FieldRow label="効果音">
                  <div className="flex items-center gap-2">
                    <Select
                      value={isCustom ? CUSTOM : sound}
                      onValueChange={(v) => v !== CUSTOM && setEvent(key, { sound: v })}
                    >
                      <SelectTrigger><SelectValue /></SelectTrigger>
                      <SelectContent>
                        {SOUNDS.map((s) => <SelectItem key={s.value} value={s.value}>{s.label}</SelectItem>)}
                        {isCustom && <SelectItem value={CUSTOM}>{fileName(sound)}</SelectItem>}
                      </SelectContent>
                    </Select>
                    <Button variant="outline" size="sm" onClick={() => pick(key, 'sound')}>ファイル</Button>
                  </div>
                </FieldRow>
                <FieldRow label="トランジション">
                  <Select
                    value={event.transition || 'fade'}
                    onValueChange={(v) => setEvent(key, { transition: v as TwitchOverlayEventSettings['transition'] })}
                  >
                    <SelectTrigger><SelectValue /></SelectTrigger>
                    <SelectContent>
                      {TRANSITIONS.map((t) => <SelectItem key={t.value} value={t.value}>{t.label}</SelectItem>)}
                    </SelectContent>
                  </Select>
                </FieldRow>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => test(key, {
                    message: event.message,
                    sound: isCustom ? undefined : sound,
                    transition: event.transition,
                    text_position: overlay.text_position,
                    text_size: overlay.text_size,
                    text_color: overlay.text_color,
                  })}
                >
                  テスト表示
                </Button>
              </div>
            </details>
          );
        })}
      </CardContent>
    </Card>
  );
};
