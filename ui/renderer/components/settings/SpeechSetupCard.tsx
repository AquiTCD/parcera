import React, { useCallback, useEffect, useState } from 'react';
import { Button } from '../ui/button';
import { buildServerUrl } from '../../lib/comm';
import { installSpeechModel, startSpeechEngine } from '../../lib/speechInstall';

type Role = 'tts' | 'stt';

interface SetupStatus {
  platform_supported: boolean;
  binary_installed: boolean;
  /** `stopped`: the files are there but no engine is running them. */
  items: { role: Role; model: string; installed: boolean; stopped: boolean }[];
  needed: boolean;
  /** A download is running, possibly one started before this window was opened. */
  installing: boolean;
  /** The server is still bringing engines up. */
  starting: boolean;
}

const ROLE_LABEL: Record<Role, string> = { tts: '読み上げ（TTS）', stt: '音声認識（STT）' };
/** Failed polls before saying so; the server takes a few seconds to come up. */
const SLOW_AFTER = 15;

interface SpeechSetupCardProps {
  port: number;
  retryMs?: number;
}

/** First-run setup: fetches whatever the chosen speech.cpp providers are missing. */
export const SpeechSetupCard: React.FC<SpeechSetupCardProps> = ({ port, retryMs = 2000 }) => {
  const [status, setStatus] = useState<SetupStatus | null>(null);
  const [unreachable, setUnreachable] = useState(false);
  const [dismissed, setDismissed] = useState(false);
  const [progress, setProgress] = useState<{ label: string; percent: number } | null>(null);
  const [error, setError] = useState<string | null>(null);

  const fetchStatus = useCallback(async (): Promise<SetupStatus> => {
    const res = await fetch(buildServerUrl(port, '/speech/setup'));
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const next: SetupStatus = await res.json();
    if (!Array.isArray(next?.items)) throw new Error('unexpected response');
    setStatus(next);
    return next;
  }, [port]);

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    let cancelled = false;
    let failures = 0;
    const poll = async () => {
      try {
        await fetchStatus();
        if (!cancelled) setUnreachable(false);
      } catch {
        if (cancelled) return;
        failures += 1;
        if (failures >= SLOW_AFTER) setUnreachable(true);
        timer = setTimeout(poll, retryMs);
      }
    };
    void poll();
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [fetchStatus, retryMs]);

  // Something is changing on the server without us: keep looking until it settles.
  const busyElsewhere = !progress && !!status && (status.installing || status.starting);
  useEffect(() => {
    if (!busyElsewhere) return;
    const timer = setInterval(() => void fetchStatus().catch(() => {}), retryMs);
    return () => clearInterval(timer);
  }, [busyElsewhere, fetchStatus, retryMs]);

  const run = async () => {
    setError(null);
    setProgress({ label: '準備中...', percent: 0 });
    try {
      const current = await fetchStatus();
      const missing = current.items.filter((item) => !item.installed);
      // One at a time: the server refuses concurrent downloads.
      for (const item of missing) {
        await installSpeechModel(port, item.model, (event) => {
          setProgress({
            label: event.message || `${ROLE_LABEL[item.role]}を準備中...`,
            percent: Math.max(event.progress ?? 0, 0),
          });
        });
      }
      // Ask the server what is not running rather than remembering it here: this
      // window may have been closed while an earlier download finished.
      const failures: string[] = [];
      const latest = missing.length ? await fetchStatus() : current;
      for (const item of latest.items.filter((i) => i.stopped)) {
        setProgress({ label: `${ROLE_LABEL[item.role]}のエンジンを起動中...`, percent: 100 });
        await startSpeechEngine(port, item.role).catch((e) => {
          failures.push(`${ROLE_LABEL[item.role]}: ${e instanceof Error ? e.message : e}`);
        });
      }
      await fetchStatus();
      if (failures.length) setError(failures.join(' / '));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      await fetchStatus().catch(() => {});
    } finally {
      setProgress(null);
    }
  };

  if (dismissed) return null;
  if (!status) {
    return unreachable ? (
      <div className="px-6 py-2 text-xs text-muted-foreground border-b border-border">
        サーバーの応答を待っています。続く場合は開発者セクションのログを確認してください。
      </div>
    ) : null;
  }
  const stopped = status.items.filter((item) => item.stopped);
  if (!status.needed && !stopped.length && !error && !progress) return null;

  const missing = status.items.filter((item) => !item.installed);
  const waiting = !progress && status.installing;

  return (
    <div className="mx-6 mt-4 rounded-lg border border-amber-500/50 bg-muted/30 p-4 space-y-2 shrink-0">
      <div className="text-sm font-medium">音声エンジンのセットアップ</div>
      <div className="text-xs text-muted-foreground space-y-0.5">
        {!status.binary_installed && <div>・speech.cpp 本体（約 7 MB）</div>}
        {missing.map((item) => (
          <div key={item.role}>・{ROLE_LABEL[item.role]}モデル `{item.model}`</div>
        ))}
        {stopped.map((item) => (
          <div key={item.role}>・{ROLE_LABEL[item.role]}エンジンが起動していません</div>
        ))}
        {waiting && <div>ダウンロード中です。終わるまでお待ちください。</div>}
        {!status.platform_supported && (
          <div className="text-amber-500">自動ダウンロードは Apple Silicon Mac のみ対応しています。</div>
        )}
      </div>

      {progress ? (
        <div className="space-y-1.5">
          <div className="flex justify-between text-xs text-muted-foreground">
            <span className="truncate">{progress.label}</span>
            <span className="tabular-nums shrink-0">{progress.percent}%</span>
          </div>
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted">
            <div className="h-full bg-primary" style={{ width: `${progress.percent}%` }} />
          </div>
        </div>
      ) : waiting ? null : (
        <div className="flex items-center justify-end gap-2">
          <Button type="button" variant="ghost" size="sm" onClick={() => setDismissed(true)}>
            あとで
          </Button>
          <Button type="button" size="sm" onClick={() => void run()} disabled={!status.platform_supported}>
            {error ? '再試行' : status.needed ? 'ダウンロードして起動' : '起動'}
          </Button>
        </div>
      )}

      {error && <div className="text-xs text-destructive">{error}</div>}
    </div>
  );
};
