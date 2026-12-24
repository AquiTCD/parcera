export const LOCAL_MODEL_PRESETS = [
  { label: 'Gemma 4 4B (MLX)', value: 'mlx-community/gemma-4-e4b-it-4bit' },
  { label: 'Gemma 2 9B (MLX)', value: 'mlx-community/gemma-2-9b-it-4bit' },
  { label: 'Qwen3.5 9B (MLX)', value: 'mlx-community/Qwen3.5-9B-MLX-4bit' },
  { label: 'Qwen3.5 4B (MLX) - 軽量', value: 'mlx-community/Qwen3.5-4B-MLX-4bit' },
] as const;

/** Radix selects cannot hold an empty value; this stands for "not set". */
export const UNSET = '__default__';

export const THINKING_LEVELS = [
  { value: UNSET, label: 'デフォルト（モデル標準）' },
  { value: 'low', label: 'low（速度優先・日常会話向け）' },
  { value: 'medium', label: 'medium（バランス）' },
  { value: 'high', label: 'high（精度・推論重視／応答は遅め）' },
] as const;

export const LLM_PROVIDERS = [
  { value: 'gemini', label: 'Google Gemini（推奨）' },
  { value: 'openai', label: 'OpenAI（GPT-4o等）' },
  { value: 'local', label: 'Local Brain（Gemma / Qwen / MLX）' },
] as const;

export const LLM_PROVIDER_NAMES: Record<string, string> = {
  gemini: 'Gemini',
  openai: 'OpenAI',
  local: 'ローカル LLM',
};

export const DEFAULT_SPEECH_CPP_ARGS = [
  'serve',
  'irodori-tts-v5-pdd4',
  '--host',
  '127.0.0.1',
  '--port',
  '18080',
  '--codec-decoder',
  'w768-48k',
];
