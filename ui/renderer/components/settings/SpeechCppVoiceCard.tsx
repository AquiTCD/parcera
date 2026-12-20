import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Button } from '../ui/button';
import { Input } from '../ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '../ui/select';
import { buildServerUrl, DEFAULT_PORT } from '../../lib/comm';
import type { ParceraSettings } from '../../../shared/types';

interface SavedVoice {
  name: string;
  path: string;
  size_bytes: number;
}

interface PreviewCandidate {
  id: string;
  seed: number;
  audio_base64: string;
}

const TAG_PRESETS = [
  { label: 'なし', value: '' },
  { label: '元気・明るい ([excited, bright])', value: '[excited, bright]' },
  { label: '元気いっぱい ([cheerful, animated])', value: '[cheerful, animated]' },
  { label: 'ハイテンション ([cheerful and enthusiastic])', value: '[cheerful and enthusiastic]' },
  { label: 'ワクワク単体 ([excited])', value: '[excited]' },
  { label: 'うれしい単体 ([happy])', value: '[happy]' },
  { label: 'いたずら・小悪魔 ([playful, teasing])', value: '[playful, teasing]' },
  { label: '楽しそう ([cheerful, playful])', value: '[cheerful, playful]' },
  { label: '親しみやすい ([warm, friendly])', value: '[warm, friendly]' },
  { label: '落ち着き・解説 ([calm, measured narration])', value: '[calm, measured narration]' },
  { label: '淡々・クール ([calm, matter-of-fact])', value: '[calm, matter-of-fact]' },
  { label: '穏やか・優しい ([calm, gentle])', value: '[calm, gentle]' },
  { label: '落ち着き単体 ([calm])', value: '[calm]' },
  { label: '真剣・しっかり ([serious, firm])', value: '[serious, firm]' },
  { label: '照れ・控えめ ([shy, hesitant])', value: '[shy, hesitant]' },
  { label: 'やわらかめ ([soft, gentle])', value: '[soft, gentle]' },
  { label: 'しめやか・静か ([sad, quiet])', value: '[sad, quiet]' },
] as const;

const TAG_PRESET_VALUES = new Set<string>(TAG_PRESETS.map((p) => p.value));

function upsertAddVoiceArg(args: string[], name: string, voicePath: string): string[] {
  const out: string[] = [];
  const prefix = `${name}=`;
  let replaced = false;
  for (let i = 0; i < args.length; i++) {
    if (args[i] === '--add-voice' && i + 1 < args.length) {
      if (args[i + 1].startsWith(prefix)) {
        out.push('--add-voice', `${name}=${voicePath}`);
        replaced = true;
      } else {
        out.push(args[i], args[i + 1]);
      }
      i++;
      continue;
    }
    out.push(args[i]);
  }
  if (!replaced) {
    out.push('--add-voice', `${name}=${voicePath}`);
  }
  return out;
}

function removeAddVoiceArg(args: string[], name: string): string[] {
  const out: string[] = [];
  const prefix = `${name}=`;
  for (let i = 0; i < args.length; i++) {
    if (args[i] === '--add-voice' && i + 1 < args.length) {
      if (args[i + 1].startsWith(prefix)) {
        i++;
        continue;
      }
      out.push(args[i], args[i + 1]);
      i++;
      continue;
    }
    out.push(args[i]);
  }
  return out;
}

interface SpeechCppVoiceCardProps {
  settings: ParceraSettings;
  defaultSettings?: ParceraSettings | null;
  updateProvider: (section: 'tts', provider: string, key: string, value: any) => void;
  setStatus?: (status: { message: string; type: '' | 'success' | 'error' }) => void;
}

export const SpeechCppVoiceCard: React.FC<SpeechCppVoiceCardProps> = ({
  settings,
  defaultSettings,
  updateProvider,
  setStatus,
}) => {
  const port = settings.app?.port || DEFAULT_PORT;
  const sc = settings.tts?.providers?.speech_cpp;
  const activeVoice = sc?.voice || 'none';
  const isPresetSelected = activeVoice !== 'none';

  const [voices, setVoices] = useState<SavedVoice[]>([]);
  const [wizardOpen, setWizardOpen] = useState(false);
  const [newName, setNewName] = useState('');
  const [caption, setCaption] = useState('ハキハキと明るい若い女性');
  const [tag, setTag] = useState<string>('[excited, bright]');
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [candidates, setCandidates] = useState<PreviewCandidate[]>([]);
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);

  const fetchVoices = useCallback(async () => {
    try {
      const res = await fetch(buildServerUrl(port, '/tts/voices'));
      if (!res.ok) return;
      const data = await res.json();
      setVoices(Array.isArray(data?.voices) ? data.voices : []);
    } catch {
      // Server may be offline in tests/dev startup.
    }
  }, [port]);

  useEffect(() => {
    fetchVoices();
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

  const handleSelectVoice = (val: string) => {
    if (val === 'none') {
      updateProvider('tts', 'speech_cpp', 'voice', 'none');
      return;
    }
    const found = voices.find((v) => v.name === val);
    const currentArgs = Array.isArray(sc?.args) ? sc.args : Array.isArray(defaultSettings?.tts?.providers?.speech_cpp?.args) ? defaultSettings.tts.providers.speech_cpp.args : ['serve', 'irodori-tts-v5-pdd4', '--host', '127.0.0.1', '--port', '18080', '--codec-decoder', 'w768-48k'];
    if (found) {
      updateProvider('tts', 'speech_cpp', 'args', upsertAddVoiceArg(currentArgs, found.name, found.path));
    }
    updateProvider('tts', 'speech_cpp', 'voice', val);
    updateProvider('tts', 'speech_cpp', 'voice_caption', '');
    setStatus?.({ message: `ボイス「${val}」を選択しました（反映には再起動が必要です）`, type: 'success' });
  };

  const handleDeleteVoice = async () => {
    if (!isPresetSelected) return;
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
      const currentArgs = Array.isArray(sc?.args) ? sc.args : [];
      updateProvider('tts', 'speech_cpp', 'args', removeAddVoiceArg(currentArgs, activeVoice));
      updateProvider('tts', 'speech_cpp', 'voice', 'none');
      await fetchVoices();
      setStatus?.({ message: `ボイス「${activeVoice}」を削除しました`, type: 'success' });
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
        body: JSON.stringify({ voice_caption: caption, tag, count: 3 }),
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
      updateProvider('tts', 'speech_cpp', 'args', data.args);
      updateProvider('tts', 'speech_cpp', 'voice', data.name);
      updateProvider('tts', 'speech_cpp', 'voice_caption', '');
      setSessionId(null);
      setCandidates([]);
      setNewName('');
      setWizardOpen(false);
      await fetchVoices();
      setStatus?.({ message: `ボイス「${data.name}」を保存しました（再起動後に反映されます）`, type: 'success' });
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
          <div className="text-sm font-medium mb-1">固定ボイス (.voice.gguf)</div>
          <Select value={activeVoice} onValueChange={handleSelectVoice}>
            <SelectTrigger>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="none">指定なし (キャプション生成)</SelectItem>
              {voices.map((v) => (
                <SelectItem key={v.name} value={v.name}>
                  {v.name} ({Math.max(1, Math.round(v.size_bytes / 1024))} KB)
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <Button variant="outline" size="sm" onClick={() => setWizardOpen((o) => !o)} disabled={busy}>
          新規作成
        </Button>
        {isPresetSelected && (
          <Button variant="outline" size="sm" onClick={handleDeleteVoice} disabled={busy}>
            削除
          </Button>
        )}
      </div>

      {!isPresetSelected && !wizardOpen && (
        <div className="space-y-3">
          <div className="text-xs text-muted-foreground">
            固定ボイスを選ぶとターン跨ぎでも声ブレしなくなります（選ぶと下の自由入力は非表示になります）。
          </div>
          <div>
            <div className="text-sm font-medium mb-1">声の特徴 (voice_caption)</div>
            <Input
              value={sc?.voice_caption ?? ''}
              onChange={(e) => updateProvider('tts', 'speech_cpp', 'voice_caption', e.target.value)}
              placeholder="ハキハキと明るい若い女性"
            />
          </div>
        </div>
      )}

      {wizardOpen && (
        <div className="rounded-md border p-3 space-y-3 bg-muted/20">
          <div className="text-sm font-medium">新しい固定ボイスを作成</div>
          <div className="grid grid-cols-2 gap-3">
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
            <div>
              <div className="text-xs text-muted-foreground mb-1">テンションタグ（プリセット）</div>
              <Select
                value={TAG_PRESET_VALUES.has(tag) ? (tag || '__none__') : '__custom__'}
                onValueChange={(v) => {
                  if (v === '__none__') setTag('');
                  else if (v !== '__custom__') setTag(v);
                }}
              >
                <SelectTrigger>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {TAG_PRESETS.map((p) => (
                    <SelectItem key={p.label} value={p.value || '__none__'}>
                      {p.label}
                    </SelectItem>
                  ))}
                  <SelectItem value="__custom__">カスタム（自由入力）</SelectItem>
                </SelectContent>
              </Select>
            </div>
          </div>

          <div>
            <div className="text-xs text-muted-foreground mb-1">タグ自由入力（英語・1個でも組み合わせでもOK）</div>
            <Input
              value={tag}
              onChange={(e) => setTag(e.target.value)}
              placeholder="[excited, bright] や [calm] など"
            />
          </div>

          <div>
            <div className="text-xs text-muted-foreground mb-1">声の特徴（短め推奨）</div>
            <Input
              value={caption}
              onChange={(e) => setCaption(e.target.value)}
              placeholder="ハキハキと明るい若い女性"
            />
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
                    <Button variant="outline" size="sm" onClick={() => handlePlayCandidate(cand)}>
                      試聴
                    </Button>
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
