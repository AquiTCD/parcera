import { useState, useEffect, useCallback } from 'react';
import { api } from '../api';
import type { ParceraSettings } from '../../../shared/types';
import type { OpResult } from '../bridge';
import { replaceRemovedProviders } from '../legacyProviders';

export function useSettings() {
  const [settings, setSettings] = useState<ParceraSettings | null>(null);

  useEffect(() => {
    const show = (s: ParceraSettings) => setSettings(replaceRemovedProviders(s));
    api.getSettings().then(show);
    const unsub = api.onSettingsChanged(show);
    return unsub;
  }, []);

  const saveSettings = useCallback(
    (s: ParceraSettings): Promise<OpResult> => api.saveSettings(s),
    []
  );

  const updateSetting = useCallback(
    (key: string, value: unknown): Promise<OpResult> => api.updateSetting(key, value),
    []
  );

  const getDefaultSettings = useCallback(
    (): Promise<ParceraSettings> => api.getDefaultSettings(),
    []
  );

  return { settings, setSettings, saveSettings, updateSetting, getDefaultSettings };
}
