import React, { useState, useEffect } from 'react';
import { api } from '../../lib/api';
import type { TwitchSettings } from '../../../shared/types';
import { SectionProps } from './types';
import { FieldRow, PasswordField, SliderRow } from './shared';
import { Card, CardContent, CardHeader, CardTitle } from '../ui/card';
import { Label } from '../ui/label';
import { Input } from '../ui/input';
import { Switch } from '../ui/switch';
import { Button } from '../ui/button';
import { Badge } from '../ui/badge';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '../ui/select';
import { Separator } from '../ui/separator';
import { useTwitchAuth } from '../../hooks/useTwitchAuth';
import { buildServerUrl, DEFAULT_PORT } from '../../lib/comm';
import { SpeechCppVoicePicker } from '../settings/SpeechCppVoicePicker';
import { TwitchOverlayCard } from '../settings/TwitchOverlayCard';

const DEFAULT_SPEECH_CPP_ARGS = [
  'serve',
  'irodori-tts-v5-pdd4',
  '--host',
  '127.0.0.1',
  '--port',
  '18080',
  '--codec-decoder',
  'w768-48k',
];

export const IntegrationSection: React.FC<SectionProps> = ({
  settings,
  defaultSettings,
  updateNested,
  updateProvider,
  updateTwitchTTSSettings,
  setStatus,
}) => {
  const { isAuthorized, handleStartAuth, handleClearAuth } = useTwitchAuth(setStatus);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [missingSubscriptions, setMissingSubscriptions] = useState<string[]>([]);
  const [obsTtsConnected, setObsTtsConnected] = useState(false);
  const [twitchChatConnected, setTwitchChatConnected] = useState(false);
  const [commentsFileUri, setCommentsFileUri] = useState<string | null>(null);
  const [testTtsText, setTestTtsText] = useState('これはコメント読み上げのテストです！');
  const [testTtsBusy, setTestTtsBusy] = useState(false);
  const [testEventError, setTestEventError] = useState<string | null>(null);

  const port = settings.app?.port || DEFAULT_PORT;
  const ttsProvider = settings.tts?.provider || 'aivisspeech';
  const isSpeechCpp = ttsProvider === 'speech_cpp';
  const tw = settings.twitch || {};
  const twDefault = defaultSettings?.twitch || {};
  const twTts = tw.tts || {};
  const twTtsDefault = twDefault.tts || {};
  const aiVoice = settings.tts?.providers?.speech_cpp?.voice;
  const aiVoiceClean = aiVoice && aiVoice !== 'none' ? aiVoice : '';
  const speechArgs = Array.isArray(settings.tts?.providers?.speech_cpp?.args)
    ? settings.tts.providers.speech_cpp.args
    : Array.isArray(defaultSettings?.tts?.providers?.speech_cpp?.args)
      ? defaultSettings.tts.providers.speech_cpp.args
      : DEFAULT_SPEECH_CPP_ARGS;

  const setTwTts = (key: string, value: unknown) => {
    if (updateTwitchTTSSettings) {
      updateTwitchTTSSettings(key, value);
    } else {
      updateNested('twitch', 'tts', { ...twTts, [key]: value });
    }
  };

  useEffect(() => {
    let active = true;
    const fetchTtsStatus = async () => {
      try {
        const res = await fetch(buildServerUrl(port, '/twitch/tts-status'));
        if (!res.ok) return;
        const data = await res.json();
        if (active) {
          setObsTtsConnected(Boolean(data?.obs_connected));
          setTwitchChatConnected(Boolean(data?.chat_connected));
        }
      } catch {
        // Server may be offline in tests/dev
      }
    };
    void fetchTtsStatus();
    const timer = setInterval(() => void fetchTtsStatus(), 5000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [port]);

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

  const handleTestEvent = async (type: string) => {
    setTestEventError(null);
    try {
      const res = await api.twitchTestEvent(type);
      if (res && !res.success) setTestEventError(res.error || 'テストに失敗しました');
    } catch (e) {
      setTestEventError(String(e));
    }
  };

  useEffect(() => {
    let active = true;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;
    const fetchCommentsPath = async () => {
      try {
        const res = await fetch(buildServerUrl(port, '/config/obs-comments-html-path'));
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        const uri = typeof data?.file_uri === 'string' && data.file_uri ? data.file_uri : null;
        if (active && uri) {
          setCommentsFileUri(uri);
          return;
        }
      } catch {
        // Server may still be starting up — retry until loaded.
      }
      if (active) {
        retryTimer = setTimeout(() => void fetchCommentsPath(), 2000);
      }
    };
    void fetchCommentsPath();
    return () => {
      active = false;
      if (retryTimer) clearTimeout(retryTimer);
    };
  }, [port]);

  const commentsUrl = commentsFileUri
    ? `${commentsFileUri}${port !== DEFAULT_PORT ? `${commentsFileUri.includes('?') ? '&' : '?'}port=${port}` : ''}`
    : buildServerUrl(port, '/config/obs-comments.html');

  const handleTestComment = async () => {
    try {
      const res = await api.twitchTestOverlay('comment');
      if (!res.success) setStatus({ message: res.error || 'テスト表示に失敗しました', type: 'error' });
    } catch (e) {
      setStatus({ message: `テスト表示に失敗しました: ${e}`, type: 'error' });
    }
  };

  const handleCopyCommentsUrl = async () => {
    // Call clipboard write synchronously within the click gesture (no preceding await fetch).
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(commentsUrl);
      } else {
        throw new Error('Clipboard API unavailable');
      }
      setStatus({ message: 'コメントソースURLをコピーしました', type: 'success' });
    } catch {
      try {
        const textarea = document.createElement('textarea');
        textarea.value = commentsUrl;
        textarea.style.position = 'fixed';
        textarea.style.opacity = '0';
        document.body.appendChild(textarea);
        textarea.select();
        const copied = document.execCommand('copy');
        document.body.removeChild(textarea);
        if (copied) {
          setStatus({ message: 'コメントソースURLをコピーしました', type: 'success' });
          return;
        }
      } catch {
        // Fall through to error status
      }
      setStatus({ message: 'クリップボードへのコピーに失敗しました。URLを手動でコピーしてください。', type: 'error' });
    }
  };

  const handleTestTts = async () => {
    setTestTtsBusy(true);
    try {
      const res = await fetch(buildServerUrl(port, '/twitch/test-tts'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          text: testTtsText,
          user_name: 'テストユーザー',
          settings_override: twTts,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setStatus({ message: `テスト読み上げ失敗: ${data?.detail || res.status}`, type: 'error' });
        return;
      }
      setStatus({ message: 'テスト読み上げをキューに送信しました', type: 'success' });
    } catch {
      setStatus({ message: 'テスト読み上げリクエストに失敗しました', type: 'error' });
    } finally {
      setTestTtsBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Twitch */}
      <Card>
        <CardHeader>
          <CardTitle>Twitch</CardTitle>
        </CardHeader>
        <CardContent className="space-y-6">
          {/* 有効化 */}
          <div className="flex items-center justify-between">
            <div>
              <Label className="text-sm font-medium">Twitch連携を有効にする</Label>
              <p className="text-xs text-muted-foreground">Twitchチャットへの自動応答や配信イベントへの反応を有効にします。</p>
            </div>
            <Switch
              checked={tw.enabled ?? false}
              onCheckedChange={(v) => updateNested('twitch', 'enabled', v)}
            />
          </div>

          <Separator />

          {/* 認証 */}
          <div className="space-y-4">
            <h4 className="text-sm font-semibold text-muted-foreground uppercase tracking-wide">認証</h4>
            <FieldRow label="Client ID">
              <Input
                value={tw.client_id || ''}
                onChange={(e) => updateNested('twitch', 'client_id', e.target.value)}
                placeholder="Twitch App Client ID"
              />
            </FieldRow>
            <FieldRow label="Client Secret">
              <PasswordField
                value={tw.client_secret || ''}
                onChange={(v) => updateNested('twitch', 'client_secret', v)}
                placeholder="Twitch App Client Secret"
              />
            </FieldRow>
            <p className="text-xs text-muted-foreground">
              <a
                href="https://dev.twitch.tv/console"
                target="_blank"
                rel="noopener noreferrer"
                className="underline"
              >
                Twitch Developer Console
              </a>
              のアプリ設定で OAuth Redirect URL に{' '}
              <code className="bg-muted px-1 rounded text-xs">http://localhost:8678/auth/callback</code>{' '}
              を登録してください。以前 8677 で登録していた場合は 8678 に変更してください。
            </p>
            <div className="flex items-center gap-3 mt-2">
              {isAuthorized ? (
                <>
                  <Badge variant="success">認証済み</Badge>
                  {sessionId && <Badge variant="success">EventSub 接続済み</Badge>}
                  <Button variant="outline" size="sm" onClick={handleClearAuth}>連携を解除</Button>
                </>
              ) : (
                <Button
                  onClick={handleStartAuth}
                  disabled={!tw.client_id || !tw.client_secret}
                  size="sm"
                >
                  Twitchと連携を開始
                </Button>
              )}
            </div>
          </div>

          {missingSubscriptions.length > 0 && (
            <p className="text-xs text-destructive">
              受け取れないイベントがあります: {missingSubscriptions.join(', ')}（Twitch の再連携か再起動を試してください）
            </p>
          )}

          <Separator />

          {/* 反応するイベント */}
          <div className="space-y-3">
            <h4 className="text-sm font-semibold text-muted-foreground uppercase tracking-wide">反応するイベント</h4>
            {testEventError && <p className="text-xs text-destructive">{testEventError}</p>}
            {(
              [
                { key: 'react_to_follow', label: 'フォローに反応する', eventType: 'follow' },
                { key: 'react_to_subscribe', label: 'サブスクライブに反応する', eventType: 'subscribe' },
                { key: 'react_to_raid', label: 'レイドに反応する', eventType: 'raid' },
                { key: 'react_to_bits', label: 'ビッツに反応する', eventType: '' },
              ] as Array<{ key: 'react_to_follow' | 'react_to_subscribe' | 'react_to_raid' | 'react_to_bits'; label: string; eventType: string }>
            ).map(({ key, label, eventType }) => (
              <div key={key} className="flex items-center justify-between">
                <Label>{label}</Label>
                <div className="flex items-center gap-2">
                  {eventType && sessionId && isAuthorized && (
                    <Button
                      variant="ghost"
                      size="sm"
                      className="text-xs h-7 px-2 text-muted-foreground"
                      onClick={() => handleTestEvent(eventType)}
                    >
                      テスト
                    </Button>
                  )}
                  <Switch
                    checked={tw[key] !== false}
                    onCheckedChange={(v) => updateNested('twitch', key, v)}
                  />
                </div>
              </div>
            ))}
          </div>

          <Separator />

          {/* フィルター */}
          <div className="space-y-4">
            <h4 className="text-sm font-semibold text-muted-foreground uppercase tracking-wide">フィルター</h4>
            <FieldRow label="Wake Word（正規表現）">
              <Input
                value={tw.wake_word || ''}
                onChange={(e) => updateNested('twitch', 'wake_word', e.target.value)}
                placeholder={twDefault.wake_word || ''}
              />
            </FieldRow>
            <FieldRow label="無視するユーザー">
              <Input
                value={(tw.ignored_users || []).join(', ')}
                onChange={(e) =>
                  updateNested('twitch', 'ignored_users', e.target.value.split(',').map((s) => s.trim()).filter(Boolean))
                }
                placeholder="カンマ区切り (例: Nightbot, Moobot)"
              />
            </FieldRow>
            <FieldRow label="NGワード（正規表現・カンマ区切り）">
              <Input
                value={(tw.ng_words || []).join(', ')}
                onChange={(e) =>
                  updateNested('twitch', 'ng_words', e.target.value.split(',').map((s) => s.trim()).filter(Boolean))
                }
                placeholder=""
              />
            </FieldRow>
          </div>

          <Separator />

          {/* 詳細 — 格下げカード */}
          <div className="space-y-4">
            <div className="flex items-center gap-2">
              <Separator className="flex-1" />
              <span className="text-xs text-muted-foreground/60 shrink-0">詳細</span>
              <Separator className="flex-1" />
            </div>
            <div className="rounded-lg bg-card/50 border border-border/50 p-4 space-y-4">
              <FieldRow label="反応までの待ち時間">
                <Select
                  value={tw.response_speed || 'natural'}
                  onValueChange={(v) => updateNested('twitch', 'response_speed', v)}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="instant">なし</SelectItem>
                    <SelectItem value="fast">短め</SelectItem>
                    <SelectItem value="natural">標準</SelectItem>
                    <SelectItem value="slow">長め</SelectItem>
                  </SelectContent>
                </Select>
              </FieldRow>
              <div className="grid grid-cols-2 gap-4">
                <FieldRow label="同一ユーザーのクールダウン（秒）">
                  <Input
                    type="number"
                    value={tw.user_cooldown ?? twDefault.user_cooldown ?? 60}
                    onChange={(e) => updateNested('twitch', 'user_cooldown', Number(e.target.value))}
                  />
                </FieldRow>
                <FieldRow label="全体のクールダウン（秒）">
                  <Input
                    type="number"
                    value={tw.global_cooldown ?? twDefault.global_cooldown ?? 30}
                    onChange={(e) => updateNested('twitch', 'global_cooldown', Number(e.target.value))}
                  />
                </FieldRow>
              </div>
              <div className="grid grid-cols-2 gap-4">
                <FieldRow label="キューの最大数">
                  <Input
                    type="number"
                    value={tw.max_queue_size ?? twDefault.max_queue_size ?? 5}
                    onChange={(e) => updateNested('twitch', 'max_queue_size', Number(e.target.value))}
                  />
                </FieldRow>
                <FieldRow label="メッセージの有効期限（秒）">
                  <Input
                    type="number"
                    value={tw.queue_expiry_seconds ?? twDefault.queue_expiry_seconds ?? 120}
                    onChange={(e) => updateNested('twitch', 'queue_expiry_seconds', Number(e.target.value))}
                  />
                </FieldRow>
              </div>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* コメント（画面表示と読み上げ） */}
      <Card>
        <CardHeader>
          <CardTitle>OBS コメント（表示と読み上げ）</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <FieldRow label="コメントソース">
            <div className="flex items-center gap-2">
              <code className="flex-1 truncate rounded bg-muted px-2 py-1 text-xs font-mono">{commentsUrl}</code>
              <Button variant="outline" size="sm" onClick={handleCopyCommentsUrl}>
                コピー
              </Button>
            </div>
          </FieldRow>
          <ul className="list-disc pl-4 text-xs text-muted-foreground space-y-1">
            <li>読み上げを配信に乗せるには「OBS 経由で音声を制御」を ON にしてください。</li>
            <li>OBS でソースを非表示にすると読み上げも聞こえなくなることがあります。文字だけ消すときは下のスイッチを使ってください。</li>
            <li>ソースは1つだけ作り、各シーンでは「既存を追加」で使い回してください。</li>
            <li>URL をブラウザで開くと、読み上げはそちらに移ります（閉じると OBS に戻ります）。</li>
          </ul>
          <div className="flex items-center justify-between">
            <Label htmlFor="twitch-show-comments">コメントを画面に表示</Label>
            <Switch
              id="twitch-show-comments"
              checked={tw.show_comments !== false}
              onCheckedChange={(v) => updateNested('twitch', 'show_comments', v)}
            />
          </div>
          <FieldRow label="コメントの並び">
            <Select
              value={tw.comment_start ?? twDefault.comment_start ?? 'top'}
              onValueChange={(v) => updateNested('twitch', 'comment_start', v)}
            >
              <SelectTrigger>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="top">上から下へ追加（Twitch と同じ）</SelectItem>
                <SelectItem value="bottom">下から積み上げる</SelectItem>
              </SelectContent>
            </Select>
          </FieldRow>
          <SliderRow
            label="背景の濃さ"
            value={tw.comment_background ?? twDefault.comment_background ?? 0.65}
            min={0}
            max={1}
            step={0.05}
            onChange={(v) => updateNested('twitch', 'comment_background', v)}
          />
          <SliderRow
            label="コメントの文字サイズ"
            value={tw.comment_font_size ?? twDefault.comment_font_size ?? 28}
            min={16}
            max={48}
            step={1}
            decimals={0}
            onChange={(v) => updateNested('twitch', 'comment_font_size', v)}
          />
          <p className="text-xs text-muted-foreground">
            表示サイズは OBS のブラウザソースの幅と高さで決めます（目安は幅460・高さ900）。
          </p>
          <Button variant="outline" size="sm" onClick={() => void handleTestComment()}>
            コメント表示をテスト
          </Button>

          <Separator />

          {/* コメント読み上げ */}
          <div className="space-y-4">
            <div className="flex items-center justify-between">
              <div className="space-y-0.5">
                <div className="flex items-center gap-2">
                  <h4 className="text-sm font-semibold text-muted-foreground uppercase tracking-wide">コメント読み上げ</h4>
                  {twitchChatConnected && <Badge variant="success">チャット接続済み</Badge>}
                  {obsTtsConnected && <Badge variant="success">OBS コメントソース接続済み</Badge>}
                </div>
                <p className="text-xs text-muted-foreground">
                  画面外の別人格ボイスで Twitch チャットを読み上げます（AI の口パク・マイク認識は止めません）。
                </p>
              </div>
              <Switch
                checked={Boolean(twTts.enabled)}
                disabled={!isSpeechCpp}
                onCheckedChange={(v) => setTwTts('enabled', v)}
              />
            </div>

            {!isSpeechCpp && (
              <div className="rounded-md border border-dashed border-border/80 bg-muted/20 px-3 py-2 text-xs text-muted-foreground">
                コメント読み上げは TTS エンジンに <code>speech.cpp</code> を選択しているときのみ利用できます。
                AivisSpeech / VOICEVOX 利用時は OneComme と併用してください。
              </div>
            )}

            <div className={`space-y-4 ${!isSpeechCpp ? 'opacity-60' : ''}`}>
              <SpeechCppVoicePicker
                port={port}
                label="読み上げボイス (.voice.gguf)"
                placeholder="読み上げ用ボイスを選択..."
                value={twTts.voice || ''}
                currentArgs={speechArgs}
                speed={twTts.speed ?? 1.0}
                otherReferencedVoices={aiVoiceClean ? [aiVoiceClean] : []}
                disabled={!isSpeechCpp}
                setStatus={setStatus}
                onChangeVoice={(name, nextArgs) => {
                  updateProvider('tts', 'speech_cpp', 'args', nextArgs);
                  setTwTts('voice', name);
                }}
                onDeleteVoice={(_name, nextArgs) => {
                  updateProvider('tts', 'speech_cpp', 'args', nextArgs);
                  setTwTts('voice', '');
                }}
              />

              <div className="grid grid-cols-1 gap-4">
                <FieldRow label="出力先モード">
                  <Select
                    value={twTts.output_mode || 'auto'}
                    disabled={!isSpeechCpp}
                    onValueChange={(v) => setTwTts('output_mode', v)}
                  >
                    <SelectTrigger>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="auto">自動（OBS 接続中は OBS / 未接続は本体）</SelectItem>
                      <SelectItem value="obs_only">OBS コメントソースのみ</SelectItem>
                      <SelectItem value="app_only">本体のみ（口パク無し）</SelectItem>
                    </SelectContent>
                  </Select>
                </FieldRow>
                <div className={!isSpeechCpp ? 'pointer-events-none' : ''}>
                  <SliderRow
                    label="話速"
                    value={twTts.speed ?? 1.0}
                    min={0.5}
                    max={2}
                    step={0.05}
                    onChange={(val) => setTwTts('speed', val)}
                  />
                </div>
              </div>

              {/* テスト読み上げ（認証ガード外） */}
              <div className="flex items-center gap-2">
                <Input
                  value={testTtsText}
                  disabled={!isSpeechCpp || testTtsBusy}
                  onChange={(e) => setTestTtsText(e.target.value)}
                  placeholder="テスト読み上げ文"
                />
                <Button
                  variant="outline"
                  size="sm"
                  disabled={!isSpeechCpp || testTtsBusy || !twTts.voice || twTts.voice === 'none'}
                  onClick={handleTestTts}
                >
                  テスト読み上げ
                </Button>
              </div>

              <div className="grid grid-cols-2 gap-3 pt-1">
                <div className="flex items-center justify-between rounded border px-3 py-2">
                  <Label className="text-xs">ユーザー名を読む</Label>
                  <Switch
                    checked={twTts.read_user_name !== false}
                    disabled={!isSpeechCpp}
                    onCheckedChange={(v) => setTwTts('read_user_name', v)}
                  />
                </div>
                <div className="flex items-center justify-between rounded border px-3 py-2">
                  <Label className="text-xs">URL を省略置換</Label>
                  <Switch
                    checked={twTts.replace_urls !== false}
                    disabled={!isSpeechCpp}
                    onCheckedChange={(v) => setTwTts('replace_urls', v)}
                  />
                </div>
                <div className="flex items-center justify-between rounded border px-3 py-2">
                  <Label className="text-xs">! コマンドを除外</Label>
                  <Switch
                    checked={twTts.ignore_commands !== false}
                    disabled={!isSpeechCpp}
                    onCheckedChange={(v) => setTwTts('ignore_commands', v)}
                  />
                </div>
                <div className="flex items-center justify-between rounded border px-3 py-2">
                  <Label className="text-xs">エモートを除去</Label>
                  <Switch
                    checked={twTts.strip_emotes !== false}
                    disabled={!isSpeechCpp}
                    onCheckedChange={(v) => setTwTts('strip_emotes', v)}
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-4">
                <FieldRow label="名前フォーマット">
                  <Input
                    disabled={!isSpeechCpp}
                    value={twTts.name_format ?? twTtsDefault.name_format ?? '{user}さん、{text}'}
                    onChange={(e) => setTwTts('name_format', e.target.value)}
                  />
                </FieldRow>
                <FieldRow label="URL 置換テキスト">
                  <Input
                    disabled={!isSpeechCpp}
                    value={twTts.url_replacement ?? twTtsDefault.url_replacement ?? 'URL省略'}
                    onChange={(e) => setTwTts('url_replacement', e.target.value)}
                  />
                </FieldRow>
                <FieldRow label="最大文字数（0=無制限）">
                  <Input
                    type="number"
                    min="0"
                    disabled={!isSpeechCpp}
                    value={twTts.max_chars ?? twTtsDefault.max_chars ?? 80}
                    onChange={(e) => setTwTts('max_chars', Number(e.target.value))}
                  />
                </FieldRow>
                <FieldRow label="文字数超過サフィックス">
                  <Input
                    disabled={!isSpeechCpp}
                    value={twTts.truncation_suffix ?? twTtsDefault.truncation_suffix ?? '以下略'}
                    onChange={(e) => setTwTts('truncation_suffix', e.target.value)}
                  />
                </FieldRow>
                <FieldRow label="読み上げキュー上限（0=無制限）">
                  <Input
                    type="number"
                    min="0"
                    disabled={!isSpeechCpp}
                    value={twTts.max_queue_size ?? twTtsDefault.max_queue_size ?? 20}
                    onChange={(e) => setTwTts('max_queue_size', Number(e.target.value))}
                  />
                </FieldRow>
              </div>
            </div>
          </div>

        </CardContent>
      </Card>

      <TwitchOverlayCard
        overlay={tw.overlay || {}}
        defaults={twDefault.overlay || {}}
        port={port}
        onChange={(next) => updateNested('twitch', 'overlay', next)}
        setStatus={setStatus}
      />
    </div>
  );
};

