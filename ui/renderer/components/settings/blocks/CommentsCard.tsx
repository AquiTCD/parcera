/** Twitch comments on screen and read aloud, both through one OBS source. */
import React, { useEffect, useState } from 'react';
import { api } from '../../../lib/api';
import { buildServerUrl, DEFAULT_PORT } from '../../../lib/comm';
import type { SectionProps } from '../../sections/types';
import { SliderRow } from '../../sections/shared';
import { Badge } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Input } from '../../ui/input';
import { SpeechCppVoicePicker } from '../SpeechCppVoicePicker';
import { DEFAULT_SPEECH_CPP_ARGS } from '../constants';
import { NumberRow, PageLink, SelectRow, SettingsCard, Subheading, SwitchRow, TextRow } from '../fields';

const ORDERS = [
  { value: 'top', label: '上から下へ追加（Twitch と同じ）' },
  { value: 'bottom', label: '下から積み上げる' },
];

const OUTPUTS = [
  { value: 'auto', label: '自動（OBS 接続中は OBS / 未接続は本体）' },
  { value: 'obs_only', label: 'OBS コメントソースのみ' },
  { value: 'app_only', label: '本体のみ（口パク無し）' },
];

const CLEANUPS = [
  { key: 'read_user_name', label: 'ユーザー名を読む' },
  { key: 'replace_urls', label: 'URL を省略置換' },
  { key: 'ignore_commands', label: '! コマンドを除外' },
  { key: 'strip_emotes', label: 'エモートを除去' },
] as const;

export const CommentsCard: React.FC<SectionProps> = ({
  settings,
  defaultSettings,
  updateNested,
  updateProvider,
  updateTwitchTTSSettings,
  setStatus,
  onNavigate,
}) => {
  const [obsConnected, setObsConnected] = useState(false);
  const [chatConnected, setChatConnected] = useState(false);
  const [testText, setTestText] = useState('これはコメント読み上げのテストです！');
  const [testBusy, setTestBusy] = useState(false);

  const port = settings.app?.port || DEFAULT_PORT;
  const isSpeechCpp = (settings.tts?.provider || 'speech_cpp') === 'speech_cpp';
  const tw = settings.twitch || {};
  const twDefault = defaultSettings?.twitch || {};
  const tts = tw.tts || {};
  const ttsDefault = twDefault.tts || {};
  const aiVoice = settings.tts?.providers?.speech_cpp?.voice;
  const speechArgs = Array.isArray(settings.tts?.providers?.speech_cpp?.args)
    ? settings.tts.providers.speech_cpp.args
    : Array.isArray(defaultSettings?.tts?.providers?.speech_cpp?.args)
      ? defaultSettings.tts.providers.speech_cpp.args
      : DEFAULT_SPEECH_CPP_ARGS;

  const setTts = (key: string, value: unknown) => {
    if (updateTwitchTTSSettings) updateTwitchTTSSettings(key, value);
    else updateNested('twitch', 'tts', { ...tts, [key]: value });
  };

  useEffect(() => {
    let active = true;
    const fetchStatus = async () => {
      try {
        const res = await fetch(buildServerUrl(port, '/twitch/tts-status'));
        if (!res.ok) return;
        const data = await res.json();
        if (active) {
          setObsConnected(Boolean(data?.obs_connected));
          setChatConnected(Boolean(data?.chat_connected));
        }
      } catch {
        // Server may be offline in tests/dev
      }
    };
    void fetchStatus();
    const timer = setInterval(() => void fetchStatus(), 5000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [port]);

  const testDisplay = async () => {
    try {
      const res = await api.twitchTestOverlay('comment');
      if (!res.success) setStatus({ message: res.error || 'テスト表示に失敗しました', type: 'error' });
    } catch (e) {
      setStatus({ message: `テスト表示に失敗しました: ${e}`, type: 'error' });
    }
  };

  const testReading = async () => {
    setTestBusy(true);
    try {
      const res = await fetch(buildServerUrl(port, '/twitch/test-tts'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: testText, user_name: 'テストユーザー', settings_override: tts }),
      });
      const data = await res.json().catch(() => ({}));
      setStatus(
        res.ok
          ? { message: 'テスト読み上げをキューに送信しました', type: 'success' }
          : { message: `テスト読み上げ失敗: ${data?.detail || res.status}`, type: 'error' }
      );
    } catch {
      setStatus({ message: 'テスト読み上げリクエストに失敗しました', type: 'error' });
    } finally {
      setTestBusy(false);
    }
  };

  return (
    <SettingsCard title="コメント（表示と読み上げ）">
      <ul className="list-disc pl-4 text-xs text-muted-foreground space-y-1">
        <li>読み上げを配信に乗せるには、OBS のソース設定で「OBS で音声を制御する」を ON にしてください。</li>
        <li>OBS でソースを非表示にすると読み上げも聞こえなくなることがあります。文字だけ消すときは下のスイッチを使ってください。</li>
        <li>ソースは1つだけ作り、各シーンでは「既存を追加」で使い回してください。</li>
        <li>URL をブラウザで開くと、読み上げはそちらに移ります（閉じると OBS に戻ります）。</li>
      </ul>
      <SwitchRow
        label="コメントを画面に表示"
        checked={tw.show_comments !== false}
        onChange={(v) => updateNested('twitch', 'show_comments', v)}
      />
      <SelectRow
        label="コメントの並び"
        value={tw.comment_start ?? twDefault.comment_start ?? 'top'}
        options={ORDERS}
        onChange={(v) => updateNested('twitch', 'comment_start', v)}
      />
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
      <Button variant="outline" size="sm" onClick={() => void testDisplay()}>
        コメント表示をテスト
      </Button>

      <Subheading>読み上げ</Subheading>
      <div className="flex gap-2">
        {chatConnected && <Badge variant="success">チャット接続済み</Badge>}
        {obsConnected && <Badge variant="success">OBS コメントソース接続済み</Badge>}
      </div>
      <SwitchRow
        label="コメント読み上げ"
        hint="画面外の別人格ボイスで Twitch チャットを読み上げます（AI の口パク・マイク認識は止めません）。"
        checked={Boolean(tts.enabled)}
        disabled={!isSpeechCpp}
        onChange={(v) => setTts('enabled', v)}
      />

      {!isSpeechCpp && (
        <div className="rounded-md border border-dashed border-border/80 bg-muted/20 px-3 py-2">
          <PageLink to="setup" label="セットアップで切り替える" onNavigate={onNavigate}>
            コメント読み上げは、声の合成エンジンが <code>speech.cpp</code> のときだけ使えます（AivisSpeech /
            VOICEVOX 利用時は OneComme と併用してください）。
          </PageLink>
        </div>
      )}

      <div className={`space-y-4 ${!isSpeechCpp ? 'opacity-60' : ''}`}>
        <SpeechCppVoicePicker
          port={port}
          label="読み上げボイス (.voice.gguf)"
          placeholder="読み上げ用ボイスを選択..."
          value={tts.voice || ''}
          currentArgs={speechArgs}
          speed={tts.speed ?? 1.0}
          otherReferencedVoices={aiVoice && aiVoice !== 'none' ? [aiVoice] : []}
          disabled={!isSpeechCpp}
          setStatus={setStatus}
          onChangeVoice={(name, nextArgs) => {
            updateProvider('tts', 'speech_cpp', 'args', nextArgs);
            setTts('voice', name);
          }}
          onDeleteVoice={(_name, nextArgs) => {
            updateProvider('tts', 'speech_cpp', 'args', nextArgs);
            setTts('voice', '');
          }}
        />
        <SelectRow
          label="出力先モード"
          value={tts.output_mode || 'auto'}
          disabled={!isSpeechCpp}
          options={OUTPUTS}
          onChange={(v) => setTts('output_mode', v)}
        />
        <div className={!isSpeechCpp ? 'pointer-events-none' : ''}>
          <SliderRow
            label="話速"
            value={tts.speed ?? 1.0}
            min={0.5}
            max={2}
            step={0.05}
            onChange={(v) => setTts('speed', v)}
          />
        </div>

        <div className="flex items-center gap-2">
          <Input
            value={testText}
            disabled={!isSpeechCpp || testBusy}
            onChange={(e) => setTestText(e.target.value)}
            placeholder="テスト読み上げ文"
          />
          <Button
            variant="outline"
            size="sm"
            disabled={!isSpeechCpp || testBusy || !tts.voice || tts.voice === 'none'}
            onClick={testReading}
          >
            テスト読み上げ
          </Button>
        </div>

        <div className="grid grid-cols-2 gap-3 pt-1">
          {CLEANUPS.map(({ key, label }) => (
            <div key={key} className="rounded border px-3 py-2">
              <SwitchRow
                label={label}
                checked={tts[key] !== false}
                disabled={!isSpeechCpp}
                onChange={(v) => setTts(key, v)}
              />
            </div>
          ))}
        </div>

        <div className="grid grid-cols-2 gap-4">
          <TextRow
            label="名前フォーマット"
            disabled={!isSpeechCpp}
            value={tts.name_format ?? ttsDefault.name_format ?? '{user}さん、{text}'}
            onChange={(v) => setTts('name_format', v)}
          />
          <TextRow
            label="URL 置換テキスト"
            disabled={!isSpeechCpp}
            value={tts.url_replacement ?? ttsDefault.url_replacement ?? 'URL省略'}
            onChange={(v) => setTts('url_replacement', v)}
          />
          <NumberRow
            label="最大文字数（0=無制限）"
            min="0"
            disabled={!isSpeechCpp}
            value={tts.max_chars ?? ttsDefault.max_chars ?? 80}
            onChange={(v) => setTts('max_chars', v)}
          />
          <TextRow
            label="文字数超過サフィックス"
            disabled={!isSpeechCpp}
            value={tts.truncation_suffix ?? ttsDefault.truncation_suffix ?? '以下略'}
            onChange={(v) => setTts('truncation_suffix', v)}
          />
          <NumberRow
            label="読み上げキュー上限（0=無制限）"
            min="0"
            disabled={!isSpeechCpp}
            value={tts.max_queue_size ?? ttsDefault.max_queue_size ?? 20}
            onChange={(v) => setTts('max_queue_size', v)}
          />
        </div>
      </div>
    </SettingsCard>
  );
};
