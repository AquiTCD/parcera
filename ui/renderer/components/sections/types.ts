import type { ParceraSettings } from '../../../shared/types';
import React from 'react';

export type PageId = 'situation' | 'character' | 'avatar' | 'mic' | 'stream' | 'setup' | 'logs';

export interface SectionProps {
  /** Takes the user to another page of the settings screen. */
  onNavigate?: (page: PageId) => void;
  settings: ParceraSettings;
  defaultSettings?: ParceraSettings;
  /** What is on disk, for actions that the backend carries out from there. */
  savedSettings?: ParceraSettings;
  updateRoot: (key: keyof ParceraSettings, value: unknown) => void;
  updateNested: (category: keyof ParceraSettings, key: string, value: unknown) => void;
  updateProvider: (category: 'llm' | 'stt' | 'tts', providerName: string, key: string, value: unknown) => void;
  updateTTSSettings?: (key: string, value: unknown) => void;
  updateTwitchTTSSettings?: (key: string, value: unknown) => void;
  setStatus: React.Dispatch<React.SetStateAction<{ message: string; type: 'success' | 'error' | '' }>>;
  handleSelectDir?: (target: 'user' | 'ai') => Promise<void>;
}
