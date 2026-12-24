import React, { useState, useEffect, useCallback, useRef } from 'react';
import { api } from '../lib/api';
import { listen } from '@tauri-apps/api/event';
import type { ParceraSettings } from '../../shared/types';
import { useSettingsState } from '../lib/hooks/useSettingsState';
import { replaceRemovedProviders } from '../lib/legacyProviders';
import { SidebarLayout } from './layout/SidebarLayout';
import { SidebarNav, type NavItem } from './layout/SidebarNav';
import type { PageId, SectionProps } from './sections/types';
import { SituationPage } from './pages/SituationPage';
import { CharacterPage } from './pages/CharacterPage';
import { AvatarPage } from './pages/AvatarPage';
import { MicPage } from './pages/MicPage';
import { StreamPage } from './pages/StreamPage';
import { SetupPage } from './pages/SetupPage';
import { LogsPage } from './pages/LogsPage';
import { Button } from './ui/button';
import { getDefaultsForTab } from './settings/restoreDefaults';
import { SpeechSetupCard } from './settings/SpeechSetupCard';
import { DEFAULT_PORT } from '../lib/comm';
import { confirmAction } from '../lib/confirmAction';
import { mergeChanges, sameSettings } from '../lib/sameSettings';

const PAGES: Record<PageId, { label: string; Page: React.FC<SectionProps>; secondary?: boolean }> = {
  situation: { label: 'シチュエーション', Page: SituationPage },
  character: { label: 'キャラクター', Page: CharacterPage },
  avatar: { label: 'アバター', Page: AvatarPage },
  mic: { label: 'マイク', Page: MicPage },
  stream: { label: '配信', Page: StreamPage },
  setup: { label: 'セットアップ', Page: SetupPage, secondary: true },
  logs: { label: 'ログ', Page: LogsPage, secondary: true },
};

const NAV_ITEMS: NavItem[] = (Object.keys(PAGES) as PageId[]).map((id) => ({
  id,
  label: PAGES[id].label,
  advanced: PAGES[id].secondary,
}));

export const Settings: React.FC = () => {
  const {
    settings,
    setSettings,
    updateRoot,
    updateNested,
    updateProvider,
    updateTTSSettings,
    updateTwitchTTSSettings,
  } = useSettingsState(null);

  const [defaultSettings, setDefaultSettings] = useState<ParceraSettings | null>(null);
  // What the settings file holds, to tell whether the form has changes of its own.
  const [saved, setSaved] = useState<ParceraSettings | null>(null);
  const savedRef = useRef(saved);
  savedRef.current = saved;
  // The last thing sent to be saved; its report back is not news to the form.
  const sentRef = useRef<ParceraSettings | null>(null);
  const [status, setStatus] = useState<{ message: string; type: 'success' | 'error' | '' }>({
    message: '',
    type: '',
  });
  const [activeSection, setActiveSection] = useState<PageId>('situation');
  // Setup stays mounted once opened: unmounting it would cancel a download.
  const [setupOpened, setSetupOpened] = useState(false);
  const navigate = useCallback((page: PageId) => {
    if (page === 'setup') setSetupOpened(true);
    setActiveSection(page);
  }, []);
  const statusTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // The server keeps the port it started with until the app restarts.
  const [serverPort, setServerPort] = useState<number>();

  useEffect(() => {
    api.getSettings().then((s) => {
      const shown = replaceRemovedProviders(s);
      setSettings(shown);
      setSaved(shown);
      setServerPort(s.app?.port || DEFAULT_PORT);
    });
    api.getDefaultSettings().then(setDefaultSettings);
  }, [setSettings]);

  // The avatar windows write settings too. Take those values in,
  // so that saving here does not put the old ones back.
  useEffect(
    () =>
      api.onSettingsChanged((next) => {
        const before = savedRef.current;
        if (!before) return;
        const after = replaceRemovedProviders(next);
        savedRef.current = after;
        setSaved(after);
        // Merging our own save back would undo an edit reverted since it was sent.
        const ownSave = sentRef.current !== null && sameSettings(after, sentRef.current);
        sentRef.current = null;
        if (!ownSave) setSettings((form) => form && mergeChanges(before, after, form));
      }),
    [setSettings]
  );

  useEffect(() => {
    // The payload says what could not be applied; it stays up until a reload that worked.
    let failure = '';
    const unlisten = listen<string>('python-reload-done', (event) => {
      if (event.payload) {
        if (statusTimerRef.current) clearTimeout(statusTimerRef.current);
        failure = `保存しましたが反映できませんでした（以前の設定で動作中）: ${event.payload}`;
        setStatus({ message: failure, type: 'error' });
      } else {
        const stale = failure;
        setStatus((shown) => (shown.message === stale ? { message: '', type: '' } : shown));
      }
    });
    return () => {
      unlisten.then((fn) => fn());
      if (statusTimerRef.current) clearTimeout(statusTimerRef.current);
    };
  }, []);

  const handleRestoreDefaults = useCallback(async () => {
    const label = NAV_ITEMS.find((n) => n.id === activeSection)?.label ?? activeSection;
    const question = `「${label}」ページの設定を初期値に戻しますか？\n（「保存する」を押すまで確定しません）`;
    if (!(await confirmAction(question, { confirmLabel: '初期値に戻す' }))) return;
    if (!defaultSettings) {
      setStatus({ message: 'エラー: 初期値を取得できませんでした', type: 'error' });
      return;
    }
    const reset = settings && getDefaultsForTab(activeSection, defaultSettings, settings);
    if (!reset) {
      setStatus({ message: 'エラー: このページは初期値に戻せません', type: 'error' });
      return;
    }
    // From the form as it is now: something may have finished behind the question.
    setSettings((now) => now && (getDefaultsForTab(activeSection, defaultSettings, now) ?? now));
    setStatus({ message: '初期値をロードしました（保存で確定）', type: 'success' });
    setTimeout(() => setStatus({ message: '', type: '' }), 5000);
  }, [activeSection, defaultSettings, settings, setSettings]);

  const handleSave = useCallback(async () => {
    if (!settings) return;
    setStatus({ message: '保存中...', type: '' });
    try {
      const savedBefore = savedRef.current;
      sentRef.current = settings;
      const result = await api.saveSettings(settings);
      if (!result.success) {
        sentRef.current = null;
        setStatus({ message: '保存エラー: ' + result.error, type: 'error' });
        return;
      }
      // A change report that arrived meanwhile is newer than what was just sent.
      if (savedRef.current === savedBefore) setSaved(settings);
      // Apply avatar window visibility and always-on-top on save (fire-and-forget)
      const windows = settings.app?.windows;
      if (windows) {
        for (const type of ['user', 'ai'] as const) {
          const win = windows[type];
          if (win?.visible !== undefined) {
            api.setWindowVisible(type, win.visible).catch((e) => console.error('setWindowVisible failed:', e));
          }
          if (win?.alwaysOnTop !== undefined) {
            api.setWindowAlwaysOnTop(type, win.alwaysOnTop).catch((e) => console.error('setWindowAlwaysOnTop failed:', e));
          }
        }
      }
      if (statusTimerRef.current) clearTimeout(statusTimerRef.current);
      setStatus({ message: '設定を保存しました！', type: 'success' });
      // python-reload-done event (via useEffect) will replace this if applying fails
      statusTimerRef.current = setTimeout(() => setStatus({ message: '', type: '' }), 3000);
    } catch (e) {
      setStatus({ message: '保存エラー: ' + String(e), type: 'error' });
    }
  }, [settings]);

  const handleSelectDir = useCallback(
    async (key: 'user' | 'ai') => {
      if (!settings) return;
      const current = settings.avatars?.[key]?.assets_dir;
      const result = await api.selectDirectory(current);
      if (result) {
        updateNested('avatars', key, { ...(settings.avatars?.[key] || {}), assets_dir: result });
      }
    },
    [settings, updateNested]
  );

  if (!settings) return <div className="text-foreground p-5">ローディング中...</div>;

  const sectionProps = {
    settings,
    defaultSettings: defaultSettings || undefined,
    savedSettings: saved || undefined,
    updateRoot,
    updateNested,
    updateProvider,
    updateTTSSettings,
    updateTwitchTTSSettings,
    setStatus,
    handleSelectDir,
    onNavigate: navigate,
  };

  const ActivePage = PAGES[activeSection].Page;

  return (
    <div className="flex flex-col h-screen w-full bg-background text-foreground overflow-hidden">
      <SpeechSetupCard port={serverPort || DEFAULT_PORT} />

      {/* Main content with sidebar */}
      <div className="flex-1 overflow-hidden">
        <SidebarLayout
          pageId={activeSection}
          sidebar={
            <SidebarNav
              items={NAV_ITEMS}
              activeId={activeSection}
              onSelect={(id) => navigate(id as PageId)}
            />
          }
        >
          {activeSection !== 'setup' && <ActivePage {...sectionProps} />}
          {setupOpened && (
            <div hidden={activeSection !== 'setup'}>
              <SetupPage {...sectionProps} serverPort={serverPort} active={activeSection === 'setup'} />
            </div>
          )}
        </SidebarLayout>
      </div>

      {/* Footer action bar */}
      <div className="flex items-center gap-3 px-6 py-3 border-t border-border bg-card shrink-0">
        <Button
          variant="ghost"
          size="sm"
          className="text-xs text-muted-foreground hover:text-foreground"
          onClick={handleRestoreDefaults}
        >
          このページを初期値に戻す
        </Button>
        <div className="flex-1" />
        {saved && !sameSettings(saved, settings) && (
          <span className="text-sm text-yellow-400">未保存の変更あり</span>
        )}
        {status.message && (
          <span
            className={
              status.type === 'success'
                ? 'text-sm text-green-400'
                : status.type === 'error'
                ? 'text-sm text-red-400'
                : 'text-sm text-muted-foreground'
            }
          >
            {status.message}
          </span>
        )}
        <Button variant="outline" onClick={() => api.closeWindow()}>
          閉じる
        </Button>
        <Button onClick={handleSave}>保存する</Button>
      </div>
    </div>
  );
};
