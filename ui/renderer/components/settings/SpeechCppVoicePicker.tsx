import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Button } from '../ui/button';
import { Input } from '../ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '../ui/select';
import { buildServerUrl } from '../../lib/comm';
import { confirmAction } from '../../lib/confirmAction';
import { TestButton } from './fields';

export interface SavedVoice {
  name: string;
  path: string;
  size_bytes: number;
}

interface PreviewCandidate {
  id: string;
  seed: number;
  audio_base64: string;
}

export const DEFAULT_PREVIEW_TEXT = 'こんにちは！今日もよろしくね。どんなことでも気軽に話しかけてみて！';

function getPreviewTextStatus(len: number): { label: string; colorClass: string; pct: number } {
  const pct = Math.min(100, Math.round((len / 60) * 100));
  if (len === 0) return { label: '未入力（デフォルト文を使用）', colorClass: 'bg-muted-foreground/40', pct: 0 };
  if (len < 15) return { label: `短め（${len}文字・推奨15〜60）`, colorClass: 'bg-amber-500', pct };
  if (len <= 60) return { label: `ちょうど良い（${len}文字）`, colorClass: 'bg-emerald-500', pct };
  if (len <= 120) return { label: `やや長め（${len}文字・推奨15〜60）`, colorClass: 'bg-amber-500', pct: 100 };
  return { label: `長すぎ（${len}文字・120文字以内推奨）`, colorClass: 'bg-destructive', pct: 100 };
}

const TAG_OPTIONS = [
  { label: '元気', value: 'excited' },
  { label: '明るい', value: 'bright' },
  { label: '陽気', value: 'cheerful' },
  { label: '生き生き', value: 'animated' },
  { label: 'うれしい', value: 'happy' },
  { label: '熱意', value: 'enthusiastic' },
  { label: 'お茶目', value: 'playful' },
  { label: 'からかい', value: 'teasing' },
  { label: '温かい', value: 'warm' },
  { label: '親しみやすい', value: 'friendly' },
  { label: '落ち着き', value: 'calm' },
  { label: '優しい', value: 'gentle' },
  { label: '淡々', value: 'matter-of-fact' },
  { label: '真剣', value: 'serious' },
  { label: 'しっかり', value: 'firm' },
  { label: '照れ', value: 'shy' },
  { label: 'ためらい', value: 'hesitant' },
  { label: 'やわらかめ', value: 'soft' },
  { label: '静か', value: 'quiet' },
  { label: '切なめ', value: 'sad' },
  { label: '早口', value: 'fast' },
  { label: 'ゆっくり', value: 'slow' },
] as const;

/**
 * Rebuild `--add-voice` flags from the authoritative set of referenced voice names.
 * Existing paths in `baseArgs` are kept if `voices` has not loaded a matching entry yet.
 */
export function syncAddVoiceArgs(
  baseArgs: string[],
  referencedVoices: string[],
  voices: SavedVoice[],
): string[] {
  const existingMap = new Map<string, string>();
  const stripped: string[] = [];

  for (let i = 0; i < baseArgs.length; i++) {
    if (baseArgs[i] === '--add-voice' && i + 1 < baseArgs.length) {
      const entry = baseArgs[i + 1];
      const eq = entry.indexOf('=');
      if (eq > 0) {
        existingMap.set(entry.slice(0, eq), entry.slice(eq + 1));
      }
      i++;
      continue;
    }
    stripped.push(baseArgs[i]);
  }

  const knownMap = new Map<string, string>();
  for (const v of voices) {
    if (v.name && v.path) {
      knownMap.set(v.name, v.path);
    }
  }

  const seen = new Set<string>();
  for (const raw of referencedVoices) {
    const name = raw?.trim();
    if (!name || name === 'none' || seen.has(name)) continue;
    seen.add(name);
    const voicePath = knownMap.get(name) ?? existingMap.get(name);
    if (voicePath) {
      stripped.push('--add-voice', `${name}=${voicePath}`);
    }
  }

  return stripped;
}

export interface SpeechCppVoicePickerProps {
  port: number;
  value: string;
  currentArgs: string[];
  /** Voice names referenced by OTHER slots (e.g. AI voice when editing Twitch TTS voice). */
  otherReferencedVoices?: string[];
  label?: string;
  placeholder?: string;
  disabled?: boolean;
  speed?: number;
  onChangeVoice: (name: string, nextArgs: string[]) => void;
  onDeleteVoice?: (name: string, nextArgs: string[]) => void;
  setStatus?: (status: { message: string; type: '' | 'success' | 'error' }) => void;
}

export const SpeechCppVoicePicker: React.FC<SpeechCppVoicePickerProps> = ({
  port,
  value,
  currentArgs,
  otherReferencedVoices = [],
  label = '固定ボイス (.voice.gguf)',
  placeholder = 'ボイスを選択...',
  disabled = false,
  speed,
  onChangeVoice,
  onDeleteVoice,
  setStatus,
}) => {
  const activeVoice = value && value !== 'none' ? value : '';
  const [voices, setVoices] = useState<SavedVoice[]>([]);
  const isPresetSelected = Boolean(activeVoice && voices.some((v) => v.name === activeVoice));
  const isUsedByOther = Boolean(activeVoice && otherReferencedVoices.includes(activeVoice));

  const [wizardOpen, setWizardOpen] = useState(false);
  const [newName, setNewName] = useState('');
  const [caption, setCaption] = useState('');
  const [previewText, setPreviewText] = useState(DEFAULT_PREVIEW_TEXT);
  const [selectedTags, setSelectedTags] = useState<string[]>(['excited', 'bright']);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [candidates, setCandidates] = useState<PreviewCandidate[]>([]);
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const retryTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const mountedRef = useRef(true);
  const voicesLoadedRef = useRef(false);

  const composedTag = selectedTags.length > 0 ? `[${selectedTags.join(', ')}]` : '';
  const previewStatus = getPreviewTextStatus(previewText.trim().length);

  const toggleTag = (val: string) => {
    setSelectedTags((prev) =>
      prev.includes(val) ? prev.filter((t) => t !== val) : [...prev, val]
    );
  };

  const fetchVoices = useCallback(async () => {
    if (retryTimerRef.current) {
      clearTimeout(retryTimerRef.current);
      retryTimerRef.current = null;
    }
    try {
      const res = await fetch(buildServerUrl(port, '/tts/voices'));
      if (!res.ok) {
        if (!voicesLoadedRef.current && mountedRef.current) {
          retryTimerRef.current = setTimeout(() => void fetchVoices(), 2000);
        }
        return;
      }
      const data = await res.json();
      if (!mountedRef.current) return;
      voicesLoadedRef.current = true;
      setVoices(Array.isArray(data?.voices) ? data.voices : []);
    } catch {
      // Server may still be starting up — retry until initial load succeeds.
      if (!voicesLoadedRef.current && mountedRef.current) {
        retryTimerRef.current = setTimeout(() => void fetchVoices(), 2000);
      }
    }
  }, [port]);

  useEffect(() => {
    mountedRef.current = true;
    voicesLoadedRef.current = false;
    void fetchVoices();
    return () => {
      mountedRef.current = false;
      if (retryTimerRef.current) {
        clearTimeout(retryTimerRef.current);
        retryTimerRef.current = null;
      }
    };
  }, [fetchVoices]);

  const stopPreviewAudio = () => {
    if (audioRef.current) {
      audioRef.current.pause();
      audioRef.current = null;
    }
  };

  const discardSession = async (sid: string | null) => {
    if (!sid) return;
    try {
      await fetch(buildServerUrl(port, `/tts/voices/preview/${sid}`), { method: 'DELETE' });
    } catch {
      // best effort cleanup
    }
  };

  const restartSpeechServer = async (args?: string[]): Promise<boolean> => {
    try {
      const res = await fetch(buildServerUrl(port, '/speech/start'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(args ? { args } : {}),
      });
      return res.ok;
    } catch {
      return false;
    }
  };

  const handleSelectVoice = (val: string) => {
    const nextArgs = syncAddVoiceArgs(currentArgs, [...otherReferencedVoices, val], voices);
    onChangeVoice(val, nextArgs);
    void restartSpeechServer(nextArgs);
    setStatus?.({ message: `ボイス「${val}」を反映しました`, type: 'success' });
  };

  const handleDeleteVoice = async () => {
    if (!isPresetSelected) return;
    if (isUsedByOther) {
      setErrorMsg(`ボイス「${activeVoice}」は他の設定で使用中のため削除できません`);
      return;
    }
    const question = `ボイス「${activeVoice}」のファイルを削除しますか？\nこの操作は取り消せません。`;
    if (!(await confirmAction(question, { confirmLabel: '削除する' }))) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      const res = await fetch(buildServerUrl(port, `/tts/voices/${encodeURIComponent(activeVoice)}`), {
        method: 'DELETE',
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        setErrorMsg(err?.detail || '削除に失敗しました');
        return;
      }
      const nextArgs = syncAddVoiceArgs(currentArgs, otherReferencedVoices, voices);
      onDeleteVoice?.(activeVoice, nextArgs);
      await restartSpeechServer(nextArgs);
      await fetchVoices();
      setStatus?.({ message: `ボイス「${activeVoice}」を削除・反映しました`, type: 'success' });
    } finally {
      setBusy(false);
    }
  };

  const handleGeneratePreviews = async () => {
    setBusy(true);
    setErrorMsg(null);
    stopPreviewAudio();
    if (sessionId) await discardSession(sessionId);
    setCandidates([]);
    setSessionId(null);
    try {
      const res = await fetch(buildServerUrl(port, '/tts/voices/preview'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ voice_caption: caption, tag: composedTag, text: previewText, count: 3 }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setErrorMsg(data?.detail || '候補の生成に失敗しました（speech.cpp 起動中か確認してください）');
        return;
      }
      setSessionId(data.session_id);
      setCandidates(Array.isArray(data.candidates) ? data.candidates : []);
    } finally {
      setBusy(false);
    }
  };

  const handlePlayCandidate = (cand: PreviewCandidate) => {
    stopPreviewAudio();
    const audio = new Audio(`data:audio/wav;base64,${cand.audio_base64}`);
    audioRef.current = audio;
    audio.play().catch(() => {});
  };

  const handleTestSelectedVoice = async () => {
    if (!isPresetSelected) return;
    setBusy(true);
    setErrorMsg(null);
    stopPreviewAudio();
    try {
      const res = await fetch(buildServerUrl(port, '/tts/voices/test'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          voice: activeVoice,
          ...(speed !== undefined ? { speed } : {}),
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data?.audio_base64) {
        setErrorMsg(data?.detail || 'ボイスの試聴に失敗しました');
        return;
      }
      const audio = new Audio(`data:audio/wav;base64,${data.audio_base64}`);
      audioRef.current = audio;
      await audio.play().catch(() => {});
    } catch {
      setErrorMsg('ボイスの試聴リクエストに失敗しました');
    } finally {
      setBusy(false);
    }
  };

  const handleCommitCandidate = async (cand: PreviewCandidate) => {
    setBusy(true);
    setErrorMsg(null);
    stopPreviewAudio();
    try {
      const res = await fetch(buildServerUrl(port, '/tts/voices/commit'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          session_id: sessionId,
          candidate_id: cand.id,
          name: newName,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setErrorMsg(data?.detail || 'ボイスの保存に失敗しました');
        return;
      }
      // Merge only name/path into latest client-side args to avoid clobbering unsaved changes in other slots.
      const nextVoices: SavedVoice[] = [
        ...voices.filter((v) => v.name !== data.name),
        { name: data.name, path: data.path, size_bytes: 0 },
      ];
      const nextArgs = syncAddVoiceArgs(currentArgs, [...otherReferencedVoices, data.name], nextVoices);
      onChangeVoice(data.name, nextArgs);
      setSessionId(null);
      setCandidates([]);
      setNewName('');
      setWizardOpen(false);
      await restartSpeechServer(nextArgs);
      await fetchVoices();
      setStatus?.({ message: `ボイス「${data.name}」を保存・反映しました`, type: 'success' });
    } finally {
      setBusy(false);
    }
  };

  const handleCancelWizard = async () => {
    stopPreviewAudio();
    if (sessionId) await discardSession(sessionId);
    setSessionId(null);
    setCandidates([]);
    setErrorMsg(null);
    setWizardOpen(false);
  };

  return (
    <div className="space-y-4">
      <div className="flex items-end gap-2">
        <div className="flex-1">
          <div className="text-sm font-medium mb-1">{label}</div>
          {voices.length === 0 ? (
            <div className="rounded-md border border-dashed border-border/80 bg-muted/20 px-3 py-2 text-xs text-muted-foreground">
              まだボイスがありません。「新規作成」から固定ボイスを作成してください。
            </div>
          ) : (
            <Select value={activeVoice || undefined} onValueChange={handleSelectVoice} disabled={disabled}>
              <SelectTrigger>
                <SelectValue placeholder={placeholder} />
              </SelectTrigger>
              <SelectContent>
                {voices.map((v) => (
                  <SelectItem key={v.name} value={v.name}>
                    {v.name} ({Math.max(1, Math.round(v.size_bytes / 1024))} KB)
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          )}
        </div>
        <Button
          variant={voices.length === 0 ? 'default' : 'outline'}
          size="sm"
          onClick={() => setWizardOpen((o) => !o)}
          disabled={busy || disabled}
        >
          新規作成
        </Button>
        {isPresetSelected && (
          <TestButton onClick={handleTestSelectedVoice} disabled={busy || disabled}>
            試聴
          </TestButton>
        )}
        {isPresetSelected && (
          <Button
            variant="outline"
            size="sm"
            // The theme's destructive color is too dark to read as text here.
            className="text-red-400 hover:text-red-300"
            onClick={handleDeleteVoice}
            disabled={busy || disabled || isUsedByOther}
            title={isUsedByOther ? '他の設定で使用中のため削除できません' : undefined}
          >
            削除
          </Button>
        )}
      </div>

      {!wizardOpen && errorMsg && <div className="text-xs text-destructive">{errorMsg}</div>}

      {wizardOpen && (
        <div className="rounded-md border p-3 space-y-3 bg-muted/20">
          <div className="text-sm font-medium">新しい固定ボイスを作成</div>
          <div>
            <div className="text-xs text-muted-foreground mb-1">ボイス名（半角英数字・_・- のみ）</div>
            <Input
              value={newName}
              onChange={(e) => setNewName(e.target.value.replace(/[^a-zA-Z0-9_-]/g, ''))}
              maxLength={32}
              pattern="[a-zA-Z0-9_-]{1,32}"
              placeholder="Parcera"
            />
          </div>

          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <div className="text-xs text-muted-foreground">
                テンションタグ（複数選択OK）{composedTag ? `: ${composedTag}` : ': なし'}
              </div>
              {selectedTags.length > 0 && (
                <button
                  type="button"
                  className="text-xs text-muted-foreground hover:text-foreground underline"
                  onClick={() => setSelectedTags([])}
                >
                  クリア
                </button>
              )}
            </div>
            <div className="flex flex-wrap gap-1.5">
              {TAG_OPTIONS.map((opt) => {
                const active = selectedTags.includes(opt.value);
                return (
                  <button
                    key={opt.value}
                    type="button"
                    aria-pressed={active}
                    onClick={() => toggleTag(opt.value)}
                    className={`rounded-full border px-2.5 py-0.5 text-xs transition-colors ${
                      active
                        ? 'bg-primary text-primary-foreground border-primary'
                        : 'bg-background text-foreground border-input hover:bg-muted'
                    }`}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>
          </div>

          <div>
            <div className="text-xs text-muted-foreground mb-1">声の特徴（年齢と性別を入れて短め推奨）</div>
            <Input
              value={caption}
              onChange={(e) => setCaption(e.target.value)}
              placeholder="高い声で明るい10代の女性"
            />
          </div>

          <div className="space-y-1">
            <div className="flex items-center justify-between text-xs text-muted-foreground">
              <span>試聴用セリフ</span>
              <span>{previewStatus.label}</span>
            </div>
            <Input
              value={previewText}
              onChange={(e) => setPreviewText(e.target.value)}
              maxLength={150}
              placeholder={DEFAULT_PREVIEW_TEXT}
            />
            <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted">
              <div
                className={`h-full transition-all ${previewStatus.colorClass}`}
                style={{ width: `${previewStatus.pct}%` }}
              />
            </div>
          </div>

          <div className="flex gap-2">
            <Button size="sm" onClick={handleGeneratePreviews} disabled={busy || !caption.trim()}>
              {busy ? '処理中...' : '候補を3本生成'}
            </Button>
            <Button variant="outline" size="sm" onClick={handleCancelWizard} disabled={busy}>
              キャンセル
            </Button>
          </div>

          {errorMsg && <div className="text-xs text-destructive">{errorMsg}</div>}

          {candidates.length > 0 && (
            <div className="space-y-2">
              {candidates.map((cand, idx) => (
                <div key={cand.id} className="flex items-center justify-between rounded border px-2 py-1.5 bg-background">
                  <span className="text-xs">候補 {idx + 1} (seed {cand.seed})</span>
                  <div className="flex gap-2">
                    <TestButton onClick={() => handlePlayCandidate(cand)}>
                      試聴
                    </TestButton>
                    <Button size="sm" onClick={() => handleCommitCandidate(cand)} disabled={busy || !newName.trim()}>
                      この声に決定
                    </Button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
};
