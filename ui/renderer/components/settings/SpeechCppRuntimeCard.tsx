import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Button } from '../ui/button';
import { buildServerUrl, DEFAULT_PORT } from '../../lib/comm';
import type { ParceraSettings } from '../../../shared/types';

interface SpeechModelStatus {
  name: string;
  installed: boolean;
  size_bytes?: number | null;
  task?: string | null;
  type?: string | null;
}

interface SpeechRuntimeStatus {
  platform_supported: boolean;
  recommended_version: string;
  binary_installed: boolean;
  binary_path: string;
  binary_version?: string | null;
  model_dir: string;
  voices_dir: string;
  models: SpeechModelStatus[];
  ready: boolean;
}

interface SpeechCppRuntimeCardProps {
  settings: ParceraSettings;
  model?: string;
  title?: string;
  modelLabel?: string;
  fallbackSizeText?: string;
  startEndpoint?: string;
  autoStart?: boolean;
  setStatus?: (status: { message: string; type: '' | 'success' | 'error' }) => void;
  onReady?: () => void;
}

const DEFAULT_MODEL = 'irodori-tts-v5-pdd4';

function formatBytes(bytes?: number | null): string {
  if (!bytes || bytes <= 0) return '';
  const gb = bytes / (1024 * 1024 * 1024);
  if (gb >= 1) return `${gb.toFixed(2)} GB`;
  const mb = bytes / (1024 * 1024);
  return `${mb.toFixed(0)} MB`;
}

export const SpeechCppRuntimeCard: React.FC<SpeechCppRuntimeCardProps> = ({
  settings,
  model = DEFAULT_MODEL,
  title = 'speech.cpp ランタイム',
  modelLabel = 'TTSモデル',
  fallbackSizeText = '約1.76 GB',
  startEndpoint = '/speech/start',
  autoStart = true,
  setStatus,
  onReady,
}) => {
  const port = settings.app?.port || DEFAULT_PORT;
  const [runtime, setRuntime] = useState<SpeechRuntimeStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [installing, setInstalling] = useState(false);
  const [progressPct, setProgressPct] = useState(0);
  const [progressLabel, setProgressLabel] = useState('');
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const retryTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const mountedRef = useRef(true);
  const hasLoadedRef = useRef(false);

  const fetchStatus = useCallback(async () => {
    if (retryTimerRef.current) {
      clearTimeout(retryTimerRef.current);
      retryTimerRef.current = null;
    }
    setLoading(true);
    setErrorMsg(null);
    try {
      const res = await fetch(
        buildServerUrl(port, `/speech/status?model=${encodeURIComponent(model)}`),
      );
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      const data: SpeechRuntimeStatus = await res.json();
      if (!mountedRef.current) return;
      hasLoadedRef.current = true;
      setRuntime(data);
    } catch (e: any) {
      if (!mountedRef.current) return;
      setErrorMsg(e?.message || '状態確認に失敗しました');
      if (!hasLoadedRef.current) {
        retryTimerRef.current = setTimeout(() => {
          void fetchStatus();
        }, 2000);
      }
    } finally {
      if (mountedRef.current) setLoading(false);
    }
  }, [port, model]);

  useEffect(() => {
    mountedRef.current = true;
    hasLoadedRef.current = false;
    void fetchStatus();
    return () => {
      mountedRef.current = false;
      if (retryTimerRef.current) {
        clearTimeout(retryTimerRef.current);
        retryTimerRef.current = null;
      }
      abortRef.current?.abort();
    };
  }, [fetchStatus]);

  const handleInstall = async () => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setInstalling(true);
    setProgressPct(0);
    setProgressLabel('準備中...');
    setErrorMsg(null);

    try {
      const res = await fetch(
        buildServerUrl(port, `/speech/install?model=${encodeURIComponent(model)}`),
        { signal: controller.signal },
      );
      if (!res.ok || !res.body) {
        throw new Error(`HTTP ${res.status}`);
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      let completed = false;

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const events = buffer.split('\n\n');
        buffer = events.pop() || '';

        for (const raw of events) {
          const line = raw.split('\n').find((l) => l.startsWith('data: '));
          if (!line) continue;
          const payload = JSON.parse(line.slice(6));
          if (typeof payload.progress === 'number' && payload.progress >= 0) {
            setProgressPct(payload.progress);
          }
          if (payload.step === 'binary') {
            setProgressLabel(payload.message || 'speech バイナリをダウンロード中...');
          } else if (payload.step === 'model') {
            setProgressLabel(payload.message || `${model} をダウンロード中...`);
          } else if (payload.status === 'complete') {
            completed = true;
          } else if (payload.status === 'error') {
            throw new Error(payload.error || 'ダウンロードに失敗しました');
          }
        }
      }

      if (completed) {
        if (autoStart) {
          setProgressLabel('エンジンを起動中...');
          await fetch(buildServerUrl(port, startEndpoint), { method: 'POST' }).catch(() => {});
        }
        setStatus?.({ message: `${title} のセットアップが完了しました`, type: 'success' });
        await fetchStatus();
        onReady?.();
      }
    } catch (e: any) {
      if (e?.name !== 'AbortError') {
        const msg = e?.message || 'ダウンロードに失敗しました';
        setErrorMsg(msg);
        setStatus?.({ message: `speech.cpp エラー: ${msg}`, type: 'error' });
      }
    } finally {
      setInstalling(false);
    }
  };

  const handleDeleteModel = async () => {
    setErrorMsg(null);
    try {
      const res = await fetch(
        buildServerUrl(port, `/speech/models/${encodeURIComponent(model)}`),
        { method: 'DELETE' },
      );
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      setStatus?.({ message: `${model} を削除しました`, type: 'success' });
      await fetchStatus();
    } catch (e: any) {
      const msg = e?.message || 'モデル削除に失敗しました';
      setErrorMsg(msg);
      setStatus?.({ message: `削除エラー: ${msg}`, type: 'error' });
    }
  };

  const modelStatus = runtime?.models.find((m) => m.name === model);
  const sizeText = formatBytes(modelStatus?.size_bytes) || fallbackSizeText;

  return (
    <div className="rounded-lg border border-border/60 bg-muted/30 p-3 space-y-2.5">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <span
            className={`inline-block h-2 w-2 shrink-0 rounded-full ${
              runtime?.ready ? 'bg-emerald-500' : 'bg-amber-500'
            }`}
          />
          <span className="text-sm font-medium truncate">
            {title}
            {runtime?.ready && runtime.binary_version ? ` (${runtime.binary_version})` : ''}
          </span>
        </div>
        <div className="flex items-center gap-1.5 shrink-0">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void fetchStatus()}
            disabled={loading || installing}
          >
            再確認
          </Button>
          {modelStatus?.installed && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => void handleDeleteModel()}
              disabled={loading || installing}
            >
              モデル削除
            </Button>
          )}
        </div>
      </div>

      {runtime && !runtime.ready && !installing && (
        <div className="flex items-center justify-between gap-3 text-xs text-muted-foreground">
          <div className="space-y-0.5">
            {!runtime.binary_installed && (
              <div>・speech バイナリ未導入（約7 MB / Apple Silicon Mac）</div>
            )}
            {!modelStatus?.installed && (
              <div>・{modelLabel} `{model}` 未導入（{sizeText}）</div>
            )}
            {!runtime.platform_supported && (
              <div className="text-amber-500">
                自動ダウンロードは Apple Silicon Mac のみ対応しています。
              </div>
            )}
          </div>
          <Button
            type="button"
            size="sm"
            onClick={() => void handleInstall()}
            disabled={!runtime.platform_supported || loading}
          >
            ダウンロード
          </Button>
        </div>
      )}

      {installing && (
        <div className="space-y-1.5">
          <div className="flex items-center justify-between text-xs text-muted-foreground">
            <span className="truncate">{progressLabel}</span>
            <span className="tabular-nums shrink-0">{progressPct}%</span>
          </div>
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted">
            <div
              className="h-full bg-primary transition-all duration-150"
              style={{ width: `${progressPct}%` }}
            />
          </div>
        </div>
      )}

      {errorMsg && <div className="text-xs text-destructive">{errorMsg}</div>}
    </div>
  );
};
