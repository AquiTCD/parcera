/** Connecting to Twitch and choosing what the AI reacts to. */
import React, { useEffect, useState } from 'react';
import { api } from '../../../lib/api';
import { useTwitchAuth } from '../../../hooks/useTwitchAuth';
import type { SectionProps } from '../../sections/types';
import { FieldRow, PasswordField } from '../../sections/shared';
import { Badge } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Label } from '../../ui/label';
import { Switch } from '../../ui/switch';
import { Hint, ListRow, SettingsCard, Subheading, SwitchRow, TestButton, TextRow } from '../fields';

const REACTIONS = [
  { key: 'react_to_follow', label: 'フォローに反応する', eventType: 'follow' },
  { key: 'react_to_subscribe', label: 'サブスクライブに反応する', eventType: 'subscribe' },
  { key: 'react_to_raid', label: 'レイドに反応する', eventType: 'raid' },
  { key: 'react_to_bits', label: 'ビッツに反応する', eventType: '' },
] as const;

export const TwitchCard: React.FC<SectionProps> = ({
  settings,
  defaultSettings,
  savedSettings,
  updateNested,
  setStatus,
}) => {
  const { isAuthorized, handleStartAuth, handleClearAuth } = useTwitchAuth(setStatus);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [missingSubscriptions, setMissingSubscriptions] = useState<string[]>([]);
  const [testEventError, setTestEventError] = useState<string | null>(null);
  const tw = settings.twitch || {};
  // Authorization starts from the settings file, so the credentials must be saved.
  const stored = (savedSettings ?? settings).twitch || {};
  const canConnect = Boolean(
    tw.client_id && tw.client_secret && tw.client_id === stored.client_id && tw.client_secret === stored.client_secret
  );

  // Folded away once connected. Decided when the connection changes, not on each
  // keystroke, so that the field being typed in stays where it is.
  const [credentialsOpen, setCredentialsOpen] = useState(true);
  useEffect(() => {
    setCredentialsOpen(!(isAuthorized && tw.client_id && tw.client_secret));
  }, [isAuthorized]);

  useEffect(() => {
    if (!isAuthorized) return;
    const fetchStatus = async () => {
      try {
        const status = await api.getTwitchStatus();
        if (status?.session_id) setSessionId(status.session_id);
        setMissingSubscriptions(status?.missing_subscriptions ?? []);
      } catch {
        // ignore
      }
    };
    fetchStatus();
    const interval = setInterval(() => {
      if (sessionId) clearInterval(interval);
      else fetchStatus();
    }, 10000);
    return () => clearInterval(interval);
  }, [isAuthorized, !!sessionId]);

  const testEvent = async (type: string) => {
    setTestEventError(null);
    try {
      const res = await api.twitchTestEvent(type);
      if (res && !res.success) setTestEventError(res.error || 'テストに失敗しました');
    } catch (e) {
      setTestEventError(String(e));
    }
  };

  const credentials = (
    <div className="space-y-4">
      <TextRow
        label="Client ID"
        value={tw.client_id || ''}
        placeholder="Twitch App Client ID"
        onChange={(v) => updateNested('twitch', 'client_id', v)}
      />
      <FieldRow label="Client Secret">
        <PasswordField
          value={tw.client_secret || ''}
          onChange={(v) => updateNested('twitch', 'client_secret', v)}
          placeholder="Twitch App Client Secret"
        />
      </FieldRow>
      <p className="text-xs text-muted-foreground">
        <a href="https://dev.twitch.tv/console" target="_blank" rel="noopener noreferrer" className="underline">
          Twitch Developer Console
        </a>
        のアプリ設定で OAuth Redirect URL に{' '}
        <code className="bg-muted px-1 rounded text-xs">http://localhost:8678/auth/callback</code>{' '}
        を登録してください。以前 8677 で登録していた場合は 8678 に変更してください。
      </p>
    </div>
  );

  return (
    <SettingsCard title="Twitch">
      <SwitchRow
        label="Twitch連携を有効にする"
        hint="Twitchチャットへの自動応答や配信イベントへの反応を有効にします。"
        checked={tw.enabled ?? false}
        onChange={(v) => updateNested('twitch', 'enabled', v)}
      />

      <Subheading>認証</Subheading>
      <details open={credentialsOpen} onToggle={(e) => setCredentialsOpen(e.currentTarget.open)}>
        <summary className="cursor-pointer text-xs text-muted-foreground">Client ID / Client Secret</summary>
        <div className="pt-3">{credentials}</div>
      </details>
      <div className="flex items-center gap-3">
        {isAuthorized ? (
          <>
            <Badge variant="success">認証済み</Badge>
            {sessionId && <Badge variant="success">EventSub 接続済み</Badge>}
            <Button variant="outline" size="sm" onClick={handleClearAuth}>連携を解除</Button>
          </>
        ) : (
          <Button onClick={handleStartAuth} disabled={!canConnect} size="sm">
            Twitchと連携を開始
          </Button>
        )}
      </div>
      {!isAuthorized && !canConnect && (
        <Hint>上の Client ID と Client Secret を入力して「保存する」を押すと連携できます。</Hint>
      )}
      {missingSubscriptions.length > 0 && (
        <p className="text-xs text-destructive">
          受け取れないイベントがあります: {missingSubscriptions.join(', ')}（Twitch の再連携か再起動を試してください）
        </p>
      )}

      <Subheading>反応するイベント</Subheading>
      {testEventError && <p className="text-xs text-destructive">{testEventError}</p>}
      {REACTIONS.map(({ key, label, eventType }) => (
        <div key={key} className="flex items-center justify-between">
          <Label htmlFor={key}>{label}</Label>
          <div className="flex items-center gap-2">
            {eventType && sessionId && isAuthorized && (
              <TestButton className="h-7 px-2" onClick={() => testEvent(eventType)}>
                テスト
              </TestButton>
            )}
            <Switch id={key} checked={tw[key] !== false} onCheckedChange={(v) => updateNested('twitch', key, v)} />
          </div>
        </div>
      ))}

      <Subheading>フィルター</Subheading>
      <TextRow
        label="Wake Word（正規表現）"
        value={tw.wake_word || ''}
        placeholder={defaultSettings?.twitch?.wake_word || ''}
        onChange={(v) => updateNested('twitch', 'wake_word', v)}
      />
      <ListRow
        label="無視するユーザー"
        placeholder="カンマ区切り (例: Nightbot, Moobot)"
        value={tw.ignored_users || []}
        onChange={(v) => updateNested('twitch', 'ignored_users', v)}
      />
      <ListRow
        label="NGワード（正規表現・カンマ区切り）"
        value={tw.ng_words || []}
        onChange={(v) => updateNested('twitch', 'ng_words', v)}
      />
    </SettingsCard>
  );
};
