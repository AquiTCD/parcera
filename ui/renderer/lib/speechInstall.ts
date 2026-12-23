import { buildServerUrl } from './comm';

export interface InstallProgress {
  step: string;
  progress?: number;
  status?: string;
  message?: string;
  error?: string;
}

/**
 * Downloads the speech.cpp binary (if missing) and one model, reporting progress.
 * Throws unless the server confirms that everything arrived.
 */
export async function installSpeechModel(
  port: number,
  model: string,
  onProgress: (progress: InstallProgress) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(
    buildServerUrl(port, `/speech/install?model=${encodeURIComponent(model)}`),
    { signal },
  );
  if (!res.ok || !res.body) throw new Error(`HTTP ${res.status}`);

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
      const payload: InstallProgress = JSON.parse(line.slice(6));
      if (payload.status === 'error') throw new Error(payload.error || 'ダウンロードに失敗しました');
      if (payload.status === 'complete') completed = true;
      onProgress(payload);
    }
  }
  if (!completed) throw new Error('ダウンロードが途中で終了しました');
}

/** Starts the managed engine for one role; throws if it did not start. */
export async function startSpeechEngine(port: number, role: 'tts' | 'stt'): Promise<void> {
  const path = role === 'tts' ? '/speech/start' : '/speech/stt/start';
  const res = await fetch(buildServerUrl(port, path), { method: 'POST' });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail || `HTTP ${res.status}`);
}
