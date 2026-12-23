import React, { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '@/lib/api';
import { Button } from '../ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '../ui/card';
import { Label } from '../ui/label';
import { Switch } from '../ui/switch';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '../ui/select';
import type { LogFilter, LogRecord } from '../../../shared/types';

const PAGE = 200;
/** Past this many rows the newest page is read again. */
const MAX_SHOWN = 1000;

const recordKey = (r: LogRecord) => `${r.ts}|${r.src}|${r.msg}|${JSON.stringify(r.data ?? {})}`;

const PRESETS: { id: LogFilter['preset']; label: string; hint: string }[] = [
  { id: 'review', label: '確認', hint: '会話とできごと' },
  { id: 'investigate', label: '調査', hint: '無視した理由と連携も' },
  { id: 'all', label: '開発', hint: 'すべて' },
];

const CATEGORIES: [string, string][] = [
  ['conversation', '会話'],
  ['trace', '判定の記録'],
  ['integration', '連携'],
  ['lifecycle', '起動・動作'],
  ['config', '設定'],
  ['external', '外部の出力'],
];

const IGNORE_REASONS: Record<string, string> = {
  muted: 'ミュート中',
  too_short_audio: '音が短すぎる',
  ai_busy: 'AIが応答中',
  ai_busy_twitch: 'Twitchへの応答中',
  ai_busy_training: '学習中',
  ignore_sentence: '無視するフレーズ',
  short_text: '文が短すぎる',
  probability: '反応率による見送り',
  empty_result: '認識結果なし',
  stt_error: '音声認識エラー',
  ng_word: 'NGワード',
  ignored_user: '無視するユーザー',
  user_cooldown: 'ユーザーのクールダウン中',
  global_cooldown: '全体のクールダウン中',
  queue_full: '順番待ちが満杯',
  expired: '待ち時間切れ',
  no_wake_word: '呼びかけなし',
  react_disabled: '反応がオフ',
  bits_duplicate: 'ビッツの重複通知',
  duplicate_event: '重複した通知',
  tts_provider_not_speech_cpp: '読み上げ非対応のTTS',
  tts_disabled: '読み上げがオフ',
  tts_voice_not_configured: '読み上げの声が未設定',
  tts_training_busy: '学習中のため読み上げなし',
  tts_filtered_empty: '読み上げる内容なし',
  tts_coordinator_unavailable: '再生の準備ができていない',
  tts_no_client: '再生先がない',
};

/** Same rule as `LogFilter::matches` in src-tauri, for records arriving live. */
export function matchesFilter(record: LogRecord, filter: LogFilter): boolean {
  const visible = record.data?.visible === true;
  // Asking for warnings means all of them: none belong to the review view.
  const preset =
    filter.warnings_only || filter.preset === 'all'
      ? true
      : filter.preset === 'review'
        ? visible
        : visible || record.cat === 'trace' || record.cat === 'integration';
  const level = !filter.warnings_only || ['WARNING', 'ERROR', 'CRITICAL'].includes(record.level);
  return preset && level && (!filter.category || record.cat === filter.category);
}

const rowColor = (l: LogRecord) => {
  if (l.level === 'ERROR' || l.level === 'CRITICAL') return 'text-red-400';
  if (l.level === 'WARNING') return 'text-amber-400';
  if (l.cat === 'conversation') return l.data?.speaker === 'ai' ? 'text-emerald-400' : 'text-cyan-400';
  if (l.cat === 'integration') return 'text-yellow-400';
  return 'text-stone-400';
};

const today = () => {
  const d = new Date();
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
};

export const LogViewer: React.FC = () => {
  const [dates, setDates] = useState<string[]>([]);
  const [date, setDate] = useState<string | null>(null);
  const [filter, setFilter] = useState<LogFilter>({ preset: 'review', warnings_only: false, category: null });
  const [records, setRecords] = useState<LogRecord[]>([]);
  const [nextBefore, setNextBefore] = useState<number | null>(null);
  const [message, setMessage] = useState('');
  // Answers to a view the user has already left are dropped.
  const view = useRef(0);
  const scrollRef = useRef<HTMLDivElement>(null);
  const stickToEnd = useRef(true);
  const [reread, setReread] = useState(0);
  const loadingOlder = useRef(false);
  const newest = useRef<string | undefined>(undefined);
  newest.current = dates[0];

  useEffect(() => {
    api
      .listLogDates()
      .then((found) => {
        setDates(found);
        setDate(found[0] ?? today());
      })
      .catch((e) => {
        setDate(today());
        setMessage(String(e));
      });
  }, []);

  useEffect(() => {
    setRecords([]);
    setNextBefore(null);
    setMessage('');
    stickToEnd.current = true;
  }, [date, filter]);

  useEffect(() => {
    if (!date) return;
    const current = ++view.current;
    // Records arriving while the file is read are held, then added unless the page has them.
    let held: LogRecord[] | null = [];
    const unsubscribe = api.onLogMessage((record) => {
      const day = record.ts.slice(0, 10);
      if (day > date) {
        setDates((known) => (known.includes(day) ? known : [day, ...known]));
        // Follow into the new day only from the newest one.
        if (date === (newest.current ?? date)) setDate(day);
        return;
      }
      if (day !== date || !matchesFilter(record, filter)) return;
      if (held) held.push(record);
      else setRecords((shown) => [...shown, record]);
    });
    api
      .readLogs(date, filter, null, PAGE)
      .then((page) => {
        if (current !== view.current) return;
        const read = new Set(page.records.map(recordKey));
        const late = (held ?? []).filter((r) => !read.has(recordKey(r)));
        held = null;
        setRecords([...page.records, ...late]);
        setNextBefore(page.next_before);
      })
      .catch((e) => {
        held = null;
        if (current === view.current) setMessage(String(e));
      });
    return unsubscribe;
  }, [date, filter, reread]);

  useEffect(() => {
    if (records.length > MAX_SHOWN && stickToEnd.current) setReread((n) => n + 1);
  }, [records.length]);

  useEffect(() => {
    const box = scrollRef.current;
    if (box && stickToEnd.current) box.scrollTop = box.scrollHeight;
  }, [records]);

  const loadOlder = useCallback(async () => {
    if (!date || nextBefore === null || loadingOlder.current) return;
    const current = view.current;
    loadingOlder.current = true;
    stickToEnd.current = false;
    try {
      const page = await api.readLogs(date, filter, nextBefore, PAGE);
      if (current !== view.current) return;
      setRecords((shown) => [...page.records, ...shown]);
      setNextBefore(page.next_before);
    } catch (e) {
      setMessage(`読み込みに失敗しました: ${e}`);
    } finally {
      loadingOlder.current = false;
    }
  }, [date, filter, nextBefore]);

  const exportDay = async () => {
    if (!date) return;
    try {
      const count = await api.exportLogs(date, filter);
      if (count !== null) setMessage(`${count}件を書き出しました`);
    } catch (e) {
      setMessage(`書き出しに失敗しました: ${e}`);
    }
  };

  return (
    <Card>
      <CardHeader>
        <div className="flex items-center justify-between gap-2">
          <CardTitle>ログビューア</CardTitle>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" onClick={() => void exportDay()}>
              書き出し
            </Button>
            <Button variant="outline" size="sm" onClick={() => setRecords([])}>
              クリア
            </Button>
          </div>
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          {PRESETS.map((p) => (
            <Button
              key={p.id}
              size="sm"
              variant={filter.preset === p.id ? 'default' : 'outline'}
              title={p.hint}
              onClick={() => setFilter((f) => ({ ...f, preset: p.id }))}
            >
              {p.label}
            </Button>
          ))}
          <Select value={date ?? ''} onValueChange={setDate}>
            <SelectTrigger className="w-40" aria-label="日付">
              <SelectValue placeholder="日付" />
            </SelectTrigger>
            <SelectContent>
              {(dates.length ? dates : date ? [date] : []).map((d) => (
                <SelectItem key={d} value={d}>
                  {d}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select
            value={filter.category ?? 'any'}
            onValueChange={(v) => setFilter((f) => ({ ...f, category: v === 'any' ? null : v }))}
          >
            <SelectTrigger className="w-36" aria-label="種類">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="any">すべての種類</SelectItem>
              {CATEGORIES.map(([id, label]) => (
                <SelectItem key={id} value={id}>
                  {label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <div className="flex items-center gap-2">
            <Switch
              checked={filter.warnings_only}
              onCheckedChange={(v) => setFilter((f) => ({ ...f, warnings_only: v }))}
            />
            <Label>警告とエラーだけ</Label>
          </div>
        </div>

        <div
          ref={scrollRef}
          onScroll={(e) => {
            const box = e.currentTarget;
            stickToEnd.current = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
          }}
          className="log-viewer bg-stone-950 border border-border rounded-md p-3 h-96 overflow-y-auto text-xs font-mono"
        >
          {nextBefore !== null && (
            <Button variant="ghost" size="sm" className="mb-2" onClick={() => void loadOlder()}>
              さらに古いログを読み込む
            </Button>
          )}
          {records.length === 0 && <div className="text-muted-foreground/50">ログを待機中...</div>}
          {records.map((log, i) => {
            const reason = typeof log.data?.reason === 'string' ? log.data.reason : null;
            const highlight = log.level !== 'INFO' && log.level !== 'DEBUG' ? 'bg-amber-500/10' : '';
            return (
              <div key={i} data-testid="log-row" className={`mb-1 ${highlight}`}>
                <span className="text-stone-600 mr-2">{log.ts.slice(11, 19)}</span>
                {reason && (
                  <span className="mr-2 rounded bg-stone-800 px-1 text-orange-300">
                    無視: {IGNORE_REASONS[reason] ?? reason}
                  </span>
                )}
                <span className={rowColor(log)}>{log.msg}</span>
              </div>
            );
          })}
        </div>
        {message && <div className="text-xs text-muted-foreground">{message}</div>}
      </CardContent>
    </Card>
  );
};
