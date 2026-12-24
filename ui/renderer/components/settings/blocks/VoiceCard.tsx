import React from 'react';
import type { SectionProps } from '../../sections/types';
import { useGoogleVoices, useLocalSpeakers } from '../../../hooks/useTTSSpeakers';
import { buildServerUrl, DEFAULT_PORT } from '../../../lib/comm';
import { Button } from '../../ui/button';
import { Input } from '../../ui/input';
import { SliderRow } from '../../sections/shared';
import { SpeechCppVoiceCard } from '../SpeechCppVoiceCard';
import { NumberRow, PageLink, SelectRow, SettingsCard, TestButton } from '../fields';

const NONE = '__none__';

/** Sliders shared by the engines that follow the VOICEVOX API, on tts.settings. */
const ENGINE_SLIDERS = [
  { key: 'speedScale', label: '話速', min: 0.5, max: 2, step: 0.05, initial: 1.0 },
  { key: 'intonationScale', label: '抑揚', min: 0, max: 2, step: 0.1, initial: 1.0 },
  { key: 'pitchScale', label: 'ピッチ', min: -0.15, max: 0.15, step: 0.01, initial: 0 },
  { key: 'volumeScale', label: '出力音量', min: 0, max: 2, step: 0.1, initial: 1.0 },
] as const;

const GOOGLE_SLIDERS = [
  { key: 'speaking_rate', label: '話速 (Speaking Rate)', min: 0.25, max: 4, step: 0.05, initial: 1.0 },
  { key: 'pitch', label: 'ピッチ (Pitch)', min: -20, max: 20, step: 0.5, initial: 0 },
  { key: 'volume_gain_db', label: '音量ゲイン (Volume Gain dB)', min: -96, max: 16, step: 1, initial: 0 },
] as const;

export const VoiceCard: React.FC<SectionProps> = ({
  settings,
  defaultSettings,
  updateProvider,
  updateTTSSettings,
  setStatus,
  onNavigate,
}) => {
  const provider = settings.tts?.provider || 'speech_cpp';
  const port = settings.app?.port || DEFAULT_PORT;
  const local = provider === 'aivisspeech' || provider === 'voicevox' ? provider : null;

  const engineUrl = (
    (local && (settings.tts?.providers?.[local]?.api_url || defaultSettings?.tts?.providers?.[local]?.api_url)) ||
    (provider === 'aivisspeech' ? 'http://127.0.0.1:10101' : 'http://127.0.0.1:50021')
  ).replace(/\/$/, '');
  const { speakersInfo, isFetchingTTS, retrySpeakers } = useLocalSpeakers(provider, engineUrl);
  const { googleVoices, isFetchingGoogleVoice, retryGoogle } = useGoogleVoices(
    provider,
    settings.tts?.providers?.google?.api_key
  );

  const [testText, setTestText] = React.useState('こんにちは！パルセラだよ。テスト発話です！');
  const [testBusy, setTestBusy] = React.useState(false);

  const engineValue = (key: (typeof ENGINE_SLIDERS)[number]['key'] | 'tempoDynamicsScale', initial: number) =>
    settings.tts?.settings?.[key] ?? defaultSettings?.tts?.settings?.[key] ?? initial;

  const testSpeech = async () => {
    setTestBusy(true);
    try {
      const voice = settings.tts?.providers?.speech_cpp?.voice;
      const res = await fetch(buildServerUrl(port, '/tts/test-ai-speech'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          text: testText,
          voice: provider === 'speech_cpp' && voice && voice !== 'none' ? voice : undefined,
          speed: engineValue('speedScale', 1.0),
        }),
      });
      const data = await res.json().catch(() => ({}));
      setStatus(
        res.ok
          ? { message: 'AI発話テストを再生キューに送信しました', type: 'success' }
          : { message: `AI発話テスト失敗: ${data?.detail || res.status}`, type: 'error' }
      );
    } catch {
      setStatus({ message: 'AI発話テストリクエストに失敗しました', type: 'error' });
    } finally {
      setTestBusy(false);
    }
  };

  const fetchSpeakers = async () => {
    setStatus({ message: 'キャラクターリストを取得中...', type: '' });
    try {
      const res = await fetch(buildServerUrl(port, `/tts/speakers?provider=${provider}`));
      const data = await res.json();
      retrySpeakers(
        data.flatMap((speaker: any) =>
          speaker.styles.map((style: any) => ({ id: style.id, name: speaker.name, styleName: style.name }))
        )
      );
      setStatus({ message: 'キャラクターリストを更新しました', type: 'success' });
    } catch (e: any) {
      setStatus({ message: '取得エラー: ' + e.message, type: 'error' });
    }
  };

  const speakerKey = local === 'aivisspeech' ? 'style_id' : 'speaker_id';
  const speaker =
    local &&
    (settings.tts?.providers?.[local]?.style_id ?? settings.tts?.providers?.[local]?.speaker_id);
  const llmProvider = settings.llm?.provider || 'gemini';

  return (
    <SettingsCard title="声">
      <PageLink to="setup" label="セットアップで変える" onNavigate={onNavigate}>
        声を作るエンジンの切り替えや準備は
      </PageLink>

      {provider === 'speech_cpp' && (
        <>
          <SpeechCppVoiceCard
            settings={settings}
            defaultSettings={defaultSettings}
            updateProvider={updateProvider}
            setStatus={setStatus}
          />
          <SliderRow
            label="話速"
            // The value is shared with engines that go higher; show what will be played.
            value={Math.min(engineValue('speedScale', 1.0), 1.5)}
            min={0.5}
            max={1.5}
            step={0.025}
            decimals={3}
            onChange={(v) => updateTTSSettings?.('speedScale', v)}
          />
        </>
      )}

      {provider === 'google' && (
        <>
          <SelectRow
            label="音声モデル"
            value={settings.tts?.providers?.google?.voice ?? NONE}
            placeholder="-- 指定なし --"
            disabled={isFetchingGoogleVoice || !googleVoices?.length}
            options={[
              { value: NONE, label: '-- 指定なし (デフォルト) --' },
              ...(googleVoices ?? []).map((v: any) => ({ value: v.id, label: `${v.id} (${v.gender})` })),
            ]}
            onChange={(v) => updateProvider('tts', 'google', 'voice', v === NONE ? undefined : v)}
            action={<Button variant="outline" size="sm" onClick={() => retryGoogle()}>取得</Button>}
          />
          {GOOGLE_SLIDERS.map(({ key, label, initial, ...range }) => (
            <SliderRow
              key={key}
              label={label}
              value={
                settings.tts?.providers?.google?.[key] ?? defaultSettings?.tts?.providers?.google?.[key] ?? initial
              }
              {...range}
              onChange={(v) => updateProvider('tts', 'google', key, v)}
            />
          ))}
        </>
      )}

      {local && (
        <>
          <SelectRow
            label="キャラクター（音声モデル）"
            value={String(speaker ?? NONE)}
            placeholder="-- 指定なし --"
            disabled={isFetchingTTS || !speakersInfo?.length}
            options={[
              { value: NONE, label: '-- 指定なし (デフォルト) --' },
              ...(speakersInfo ?? []).map((s: any) => ({
                value: String(s.id),
                label: `${s.name} (${s.styleName}) - ID:${s.id}`,
              })),
            ]}
            onChange={(v) => updateProvider('tts', local, speakerKey, v === NONE ? undefined : Number(v))}
            action={<Button variant="outline" size="sm" onClick={fetchSpeakers}>取得</Button>}
          />
          <div className="grid grid-cols-2 gap-4">
            {ENGINE_SLIDERS.map(({ key, label, initial, ...range }) => (
              <SliderRow
                key={key}
                label={label}
                value={engineValue(key, initial)}
                {...range}
                onChange={(v) => updateTTSSettings?.(key, v)}
              />
            ))}
          </div>
          {local === 'aivisspeech' && (
            <SliderRow
              label="話速の緩急"
              description="AivisSpeech のみ有効"
              value={engineValue('tempoDynamicsScale', 1.0)}
              min={0}
              max={2}
              step={0.1}
              onChange={(v) => updateTTSSettings?.('tempoDynamicsScale', v)}
            />
          )}
        </>
      )}

      <div className="pt-2 border-t border-border/50 space-y-1.5">
        <div className="text-xs text-muted-foreground">
          AI 発話テスト（実際の AI 音声・OBS アバター口パク経路で再生）
        </div>
        <div className="flex items-center gap-2">
          <Input
            value={testText}
            disabled={testBusy}
            onChange={(e) => setTestText(e.target.value)}
            placeholder="テスト発話テキスト"
          />
          <TestButton disabled={testBusy || !testText.trim()} onClick={testSpeech}>
            AI 発話テスト
          </TestButton>
        </div>
      </div>

      {/* Only the Gemini wrapper reads the split threshold. */}
      {llmProvider === 'gemini' && (
        <div className="pt-2 border-t border-border/50">
          <NumberRow
            label="文章の分割文字数"
            hint="声が途切れる、話し始めが遅いときに調整します（Gemini を使うときの値）。"
            value={
              settings.llm?.providers?.gemini?.option_split_threshold ??
              defaultSettings?.llm?.providers?.gemini?.option_split_threshold ??
              50
            }
            onChange={(v) => updateProvider('llm', 'gemini', 'option_split_threshold', v)}
          />
        </div>
      )}
    </SettingsCard>
  );
};
