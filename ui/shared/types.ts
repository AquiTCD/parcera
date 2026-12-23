/**
 * Parcera: Shared Type Definitions
 *
 * Single source of truth for types shared between Main and Renderer processes.
 * These types mirror the structure of configs/settings.default.yaml.
 * When modifying settings, update these types to match.
 */

// ─── Settings (mirrors configs/settings.default.yaml) ───

export interface ParceraSettings {
  verbose?: boolean;
  profile_mode?: boolean;
  log_retention_days?: number;
  simple_log?: boolean;                  // If true, only chat logs are shown in terminal
  log_level?: string;                    // "DEBUG" | "INFO" | "WARNING" | "ERROR"
  merge_request_threshold?: number;      // Seconds to merge consecutive requests
  response_sensitivity?: 'high' | 'medium' | 'low';
  force_keywords?: string[];
  llm?: LLMSettings;
  stt?: STTSettings;
  tts?: TTSSettingsConfig;
  vad?: VADSettings;
  app?: AppSettings;
  avatars?: AvatarSettings;
  ai_profile?: AIProfileSettings;
  user_profile?: UserProfileSettings;
  twitch?: TwitchSettings;
  knowledge?: string;
  knowledge_presets?: KnowledgePreset[];
  active_knowledge_preset_id?: string;
}

export interface KnowledgePreset {
  id: string;
  title: string;
  content: string;
}

export type TwitchTTSOutputMode = 'auto' | 'obs_only' | 'app_only';

export interface TwitchTTSSettings {
  enabled?: boolean;
  voice?: string;
  speed?: number | null;
  output_mode?: TwitchTTSOutputMode;
  read_user_name?: boolean;
  name_format?: string;
  max_chars?: number;
  truncation_suffix?: string;
  replace_urls?: boolean;
  url_replacement?: string;
  ignore_commands?: boolean;
  strip_emotes?: boolean;
  max_queue_size?: number;
}

export type TwitchOverlayEventKey =
  | 'follow' | 'subscribe' | 'resubscribe' | 'gift' | 'raid' | 'bits' | 'first_in_stream' | 'first_ever';

export interface TwitchOverlayEventSettings {
  enabled?: boolean;
  message?: string;
  image?: string;
  /** Preset name, "none", or a path to an mp3 / wav file. */
  sound?: string;
  transition?: 'fade' | 'pop' | 'slide_up' | 'slide_down';
}

export interface TwitchOverlaySettings {
  volume?: number;
  duration_seconds?: number;
  /** Message height in the source: 0 top, 100 bottom. */
  text_position?: number;
  text_color?: string;
  /** Share of the source's shorter side, in percent. */
  text_size?: number;
  events?: Partial<Record<TwitchOverlayEventKey, TwitchOverlayEventSettings>>;
}

export interface TwitchSettings {
  overlay?: TwitchOverlaySettings;
  react_to_bits?: boolean;
  enabled?: boolean;
  client_id?: string;
  client_secret?: string;
  redirect_uri?: string;
  wake_word?: string;
  ng_words?: string[];
  ignored_users?: string[];
  response_speed?: string;
  show_comments?: boolean;
  comment_background?: number;
  comment_font_size?: number;
  comment_start?: 'top' | 'bottom';
  react_to_raid?: boolean;
  react_to_follow?: boolean;
  react_to_subscribe?: boolean;
  global_cooldown?: number;
  user_cooldown?: number;
  max_queue_size?: number;
  queue_expiry_seconds?: number;
  tts?: TwitchTTSSettings;
}

export interface LLMFallbackSettings {
  provider?: string;
  cooldown_seconds?: number;
  providers?: {
    gemini?: LLMProviderConfig;
    openai?: LLMProviderConfig;
    local?: LLMProviderConfig;
    [key: string]: LLMProviderConfig | undefined;
  };
}

export interface LLMSettings {
  provider?: string;
  providers?: {
    gemini?: LLMProviderConfig;
    openai?: LLMProviderConfig;
    local?: LLMProviderConfig;
    [key: string]: LLMProviderConfig | undefined;
  };
  fallback?: LLMFallbackSettings;
}

export interface LLMProviderConfig {
  model?: string;
  temperature?: number;
  thinking_level?: 'low' | 'medium' | 'high' | '';
  persist_history?: boolean;
  option_split_threshold?: number;
  api_key?: string;
  max_tokens?: number;
  adapter_path?: string;
}

export interface STTFallbackSettings {
  provider?: string;
  cooldown_seconds?: number;
  providers?: {
    speech_cpp?: STTProviderConfig;
    google?: STTProviderConfig;
    azure?: STTProviderConfig;
    [key: string]: STTProviderConfig | undefined;
  };
}

export interface STTSettings {
  provider?: string;
  ignore_sentences?: string[];           // Phrases to ignore after STT
  dictionary?: STTDictionarySettings;    // New field for Whisper tuning
  providers?: {
    speech_cpp?: STTProviderConfig;
    google?: STTProviderConfig;
    azure?: STTProviderConfig;
    [key: string]: STTProviderConfig | undefined;
  };
  fallback?: STTFallbackSettings;
}

export interface STTProviderConfig {
  model?: string;
  model_spec?: string;
  api_url?: string;
  engine_path?: string;
  health_path?: string;
  model_dir?: string;
  transcript_mode?: 'verbatim' | 'intended';
  keywords?: string[];
  connect_timeout?: number;
  read_timeout?: number;
  args?: string[];
  device?: string;
  compute_type?: string;
  whisper_vad_filter?: boolean;
  api_key?: string;
  region?: string;
  language?: string;
}

export interface TTSSettingsConfig {
  provider?: string;
  settings?: TTSSettings;
  providers?: {
    aivisspeech?: TTSProviderConfig;
    voicevox?: TTSProviderConfig;
    speech_cpp?: TTSProviderConfig;
    google?: TTSProviderConfig;
    [key: string]: TTSProviderConfig | undefined;
  };
}

export interface TTSSettings {
  speedScale?: number;
  pitchScale?: number;
  intonationScale?: number;
  tempoDynamicsScale?: number;
  volumeScale?: number;
  prePhonemeLength?: number;
  postPhonemeLength?: number;
}

export interface TTSProviderConfig {
  api_url?: string;
  engine_path?: string;
  health_path?: string;
  model_dir?: string;
  args?: string[];
  model?: string;
  speaker_id?: number;
  style_id?: number;
  language?: string;
  voice?: string;
  voice_caption?: string;
  instructions?: string;
  codec_decoder?: string;
  response_format?: string;
  speed?: number;
  speaking_rate?: number;
  pitch?: number;
  volume_gain_db?: number;
  api_key?: string;
}

export interface VADSettings {
  volume_db_threshold?: number;
  silence_duration_threshold?: number;
  max_duration?: number;
  start_muted?: boolean;
  engine?: 'energy' | 'silero';
  shadow_silero?: boolean;
}

export interface AppSettings {
  port?: number;
  frontend_port?: number;
  ai_audio_sample_rate?: number;
  ai_playback_sample_rate?: number;
  mic_device_id?: string;            // Selected microphone device ID
  windows?: Record<string, WindowConfig>;
}

export interface WindowConfig {
  visible?: boolean; // Whether the Tauri window is shown
  width?: number;
  height?: number;
  x?: number;        // Saved X position
  y?: number;        // Saved Y position
  alwaysOnTop?: boolean;
  locked?: boolean;  // Window drag lock
  control_corner?: 'top-left' | 'top-right' | 'bottom-left' | 'bottom-right';
}

export interface AvatarSettings {
  show_debug?: boolean;
  user?: AvatarConfig;
  ai?: AvatarConfig;
  blink_interval_min?: number;
  blink_interval_max?: number;
  mouth_hold_time?: number;
  breathe_scale?: number;
  breathe_amplitude?: number;
  breathe_duration?: number;
  chroma_key_enabled?: boolean;
  chroma_key_color?: 'green' | 'blue';
  [key: string]: AvatarConfig | boolean | number | string | undefined;
}

export interface AvatarConfig {
  name?: string;
  assets_dir?: string;
  flip_horizontal?: boolean;
  chroma_key_enabled?: boolean;
  chroma_key_color?: 'green' | 'blue';
}

export interface AIProfileSettings {
  name?: string;
  species?: string;
  gender?: string;
  personality?: string;
  tone?: string;
  first_person?: string;
  hobbies?: string;
}

export interface UserProfileSettings {
  name?: string;
  calling?: string;
  gender?: string;
  mode?: 'soliloquy' | 'conversation';
}

export interface STTDictionarySettings {
  specific_keywords?: string[];
}

// ─── Application Types ───

export type AvatarType = 'user' | 'ai';

/** Messages sent from the Python AI server via WebSocket */
export type ServerMessage =
  | { type: 'start'; utterance_id?: string }
  | { type: 'thinking'; text: string; utterance_id?: string }
  | { type: 'chunk'; audio_data: string; utterance_id?: string }
  | { type: 'stop'; utterance_id?: string }
  | { type: 'final'; text?: string; utterance_id?: string }
  | { type: 'error'; metadata?: Record<string, unknown>; utterance_id?: string }
  | { type: 'twitch_tts_play'; utterance_id: string; audio_data: string; text?: string };

/** Log message from the Python sidecar process */
/** One line of the app log, as written by src-tauri/src/logging.rs. */
export interface LogRecord {
  ts: string;
  level: 'DEBUG' | 'INFO' | 'WARNING' | 'ERROR' | 'CRITICAL';
  cat: 'lifecycle' | 'conversation' | 'trace' | 'integration' | 'config' | 'external';
  src: string;
  uid?: string;
  msg: string;
  data?: Record<string, unknown>;
}

export interface LogFilter {
  preset: 'review' | 'investigate' | 'all';
  warnings_only: boolean;
  category: string | null;
}

export interface LogPage {
  records: LogRecord[];
  next_before: number | null;
}

export interface ModelDownloadProgress {
  status: 'downloading' | 'complete' | 'error';
  progress?: number;
  downloaded_mb?: number;
  total_mb?: number;
  file?: string;
  error?: string;
}

export interface TrainingPair {
  id: number;
  input: string;
  output: string;
  edited_output?: string;
  status: 'pending' | 'ok' | 'ng' | 'ignored' | 'correction';
  source?: string;
  created_at: string;
}

