import React, { useEffect, useState } from 'react';
import type { SectionProps } from '../sections/types';
import { FieldRow, PasswordField } from '../sections/shared';
import { useLLMModels } from '../../hooks/useLLMModels';
import { api } from '../../lib/api';
import { DEFAULT_PORT } from '../../lib/comm';
import { Button } from '../ui/button';
import { Input } from '../ui/input';
import { ModelDownloaderUI, useModelDownloader } from '../settings/controls/ModelDownloader';
import { LLMFallbackSettings } from '../settings/LLMFallbackSettings';
import { STTFallbackSettings } from '../settings/STTFallbackSettings';
import { SpeechCppRuntimeCard } from '../settings/SpeechCppRuntimeCard';
import { LLM_PROVIDERS, LOCAL_MODEL_PRESETS } from '../settings/constants';
import { NumberRow, SelectRow, SettingsCard, SettingsPage, TextRow } from '../settings/fields';

const STT_ENGINES = [
  { value: 'speech_cpp', label: 'speech.cpp（ローカル・Haas-ja v1.5・推奨）' },
  { value: 'google', label: 'Google Cloud STT' },
  { value: 'azure', label: 'Azure Speech to Text' },
];

const TTS_ENGINES = [
  { value: 'speech_cpp', label: 'speech.cpp（ローカル・Irodori-TTS v5 PDD4・推奨）' },
  { value: 'aivisspeech', label: 'AivisSpeech（ローカル）' },
  { value: 'voicevox', label: 'VOICEVOX（ローカル）' },
  { value: 'google', label: 'Google Cloud TTS' },
];

const SAMPLE_RATES = [
  { value: '16000', label: '16,000 Hz（TTS標準）' },
  { value: '24000', label: '24,000 Hz' },
  { value: '32000', label: '32,000 Hz' },
  { value: '44100', label: '44,100 Hz（CD音質）' },
  { value: '48000', label: '48,000 Hz（DVD音質）' },
];

const LocalModelDownloader: React.FC<{ modelName: string; port: number }> = ({ modelName, port }) => {
  const downloader = useModelDownloader(modelName, port);
  return (
    <ModelDownloaderUI
      status={downloader.modelStatus}
      progress={downloader.progress}
      progressDetail={downloader.progressDetail}
      errorMsg={downloader.errorMsg}
      onDownload={downloader.handleDownload}
      notCachedDescription="ローカルでの推論にはモデルのダウンロードが必要です（約6GB）。安定したネット環境で実行してください。"
    />
  );
};

type SetupPageProps = SectionProps & {
  /** The port the running server listens on; the one in the form applies after a restart. */
  serverPort?: number;
  /** False while the page is kept mounted behind another one. */
  active?: boolean;
};

export const SetupPage: React.FC<SetupPageProps> = ({
  settings,
  defaultSettings,
  updateNested,
  updateProvider,
  setStatus,
  serverPort,
  active = true,
}) => {
  const llm = settings.llm?.provider || 'gemini';
  const apiKey = settings.llm?.providers?.[llm]?.api_key;
  const model: string = settings.llm?.providers?.[llm]?.model ?? '';
  const { models, error: llmError, isFetchingModels, retryModels } = useLLMModels(llm, apiKey);
  const [installing, setInstalling] = useState<'stt' | 'tts' | null>(null);

  useEffect(() => {
    // Not while hidden: it would replace the message of the page on screen.
    if (llmError && active) setStatus({ message: `モデル取得エラー: ${llmError.message}`, type: 'error' });
  }, [llmError, setStatus, active]);

  const fetchModels = () => {
    if (!apiKey) {
      setStatus({ message: 'APIキーを入力してからモデル一覧を取得してください。', type: 'error' });
      return;
    }
    retryModels();
  };

  const stt = settings.stt?.provider || 'speech_cpp';
  const tts = settings.tts?.provider || 'speech_cpp';
  const engine = tts === 'aivisspeech' || tts === 'voicevox' ? tts : null;
  const port = serverPort || settings.app?.port || DEFAULT_PORT;
  const isWindows = api.platform === 'win32';
  const localModel = settings.llm?.providers?.local?.model ?? LOCAL_MODEL_PRESETS[0].value;

  const track = (which: 'stt' | 'tts') => (busy: boolean) =>
    setInstalling((current) => (busy ? which : current === which ? null : current));

  return (
    <SettingsPage title="セットアップ" description="動かすための準備。最初に一度設定すれば、ほとんど触りません。">
      <SettingsCard title="頭脳（AI モデル）">
        <SelectRow
          label="使うAI"
          value={settings.llm?.provider ?? 'gemini'}
          options={LLM_PROVIDERS.filter((p) => !(isWindows && p.value === 'local'))}
          onChange={(v) => updateNested('llm', 'provider', v)}
        />
        {llm === 'local' ? (
          <>
            <LocalModelDownloader modelName={localModel} port={port} />
            <SelectRow
              label="モデル"
              value={localModel}
              options={LOCAL_MODEL_PRESETS}
              onChange={(v) => updateProvider('llm', 'local', 'model', v)}
            />
          </>
        ) : (
          <>
            <FieldRow label="APIキー">
              <PasswordField
                value={apiKey ?? ''}
                onChange={(v) => updateProvider('llm', llm, 'api_key', v)}
                placeholder="API Key"
                actionButton={
                  <Button variant="outline" size="sm" onClick={fetchModels} disabled={isFetchingModels}>
                    モデル取得
                  </Button>
                }
              />
            </FieldRow>
            <SelectRow
              label="モデル"
              hint={
                isFetchingModels || models?.length
                  ? undefined
                  : 'APIキーを入れて「モデル取得」を押すと選べます。'
              }
              value={model}
              placeholder="モデルを選択"
              disabled={isFetchingModels || !models?.length}
              // The chosen model stays readable before the list has arrived.
              options={[...new Set([...(model ? [model] : []), ...(models ?? [])])].map((m) => ({
                value: m,
                label: m,
              }))}
              onChange={(v) => {
                updateProvider('llm', llm, 'model', v);
                // A thinking level belongs to the model it was set for.
                if (settings.llm?.providers?.[llm]?.thinking_level) {
                  updateProvider('llm', llm, 'thinking_level', '');
                }
              }}
            />
          </>
        )}
      </SettingsCard>

      <SettingsCard title="聞き取り（音声認識）">
        <SelectRow
          label="認識エンジン"
          value={settings.stt?.provider ?? 'speech_cpp'}
          options={STT_ENGINES}
          onChange={(v) => updateNested('stt', 'provider', v)}
        />
        {stt === 'speech_cpp' && (
          <SpeechCppRuntimeCard
            settings={settings}
            model={settings.stt?.providers?.speech_cpp?.model_spec || 'haas-ja-v1.5'}
            title="speech.cpp STT ランタイム"
            modelLabel="STTモデル"
            fallbackSizeText="約684 MB"
            startEndpoint="/speech/stt/start"
            setStatus={setStatus}
            blocked={installing === 'tts'}
            onInstallingChange={track('stt')}
            port={port}
            active={active}
          />
        )}
        {(stt === 'google' || stt === 'azure') && (
          <FieldRow label="APIキー">
            <PasswordField
              value={settings.stt?.providers?.[stt]?.api_key ?? ''}
              onChange={(v) => updateProvider('stt', stt, 'api_key', v)}
            />
          </FieldRow>
        )}
      </SettingsCard>

      <SettingsCard title="声の合成">
        <SelectRow
          label="合成エンジン"
          value={settings.tts?.provider || 'speech_cpp'}
          options={TTS_ENGINES}
          onChange={(v) => updateNested('tts', 'provider', v)}
        />
        {tts === 'speech_cpp' && (
          <SpeechCppRuntimeCard
            settings={settings}
            setStatus={setStatus}
            blocked={installing === 'stt'}
            onInstallingChange={track('tts')}
            port={port}
            active={active}
          />
        )}
        {tts === 'google' && (
          <FieldRow label="Google Cloud TTS APIキー">
            <PasswordField
              value={settings.tts?.providers?.google?.api_key ?? ''}
              onChange={(v) => updateProvider('tts', 'google', 'api_key', v)}
            />
          </FieldRow>
        )}
      </SettingsCard>

      <SettingsCard title="アプリ">
        <FieldRow label="WebSocketポート番号" restartRequired htmlFor="app-port">
          <Input
            id="app-port"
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
        <SelectRow
          label="内部音声サンプリングレート (Hz)"
          value={String(settings.app?.ai_audio_sample_rate ?? 16000)}
          options={SAMPLE_RATES}
          onChange={(v) => updateNested('app', 'ai_audio_sample_rate', Number(v))}
        />
      </SettingsCard>

      <SettingsCard detail title="詳細">
        {llm === 'local' && (
          <NumberRow
            label="最大出力トークン数"
            value={settings.llm?.providers?.local?.max_tokens ?? defaultSettings?.llm?.providers?.local?.max_tokens ?? 200}
            onChange={(v) => updateProvider('llm', 'local', 'max_tokens', v)}
          />
        )}
        {engine && (
          <>
            <TextRow
              label="エンジンのAPI URL"
              value={settings.tts?.providers?.[engine]?.api_url ?? ''}
              placeholder={defaultSettings?.tts?.providers?.[engine]?.api_url}
              onChange={(v) => updateProvider('tts', engine, 'api_url', v)}
            />
            <TextRow
              label="エンジン起動パス"
              value={settings.tts?.providers?.[engine]?.engine_path ?? ''}
              placeholder="空なら自動起動しません"
              onChange={(v) => updateProvider('tts', engine, 'engine_path', v)}
            />
          </>
        )}
        <LLMFallbackSettings
          settings={settings}
          defaultSettings={defaultSettings}
          isWindows={isWindows}
          updateNested={updateNested}
          setStatus={setStatus}
        />
        <STTFallbackSettings settings={settings} updateNested={updateNested} />
      </SettingsCard>
    </SettingsPage>
  );
};
