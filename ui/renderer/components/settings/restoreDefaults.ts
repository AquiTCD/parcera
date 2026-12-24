import type { ParceraSettings } from '../../../shared/types';
import type { PageId } from '../sections/types';

/**
 * What "reset this section" restores, per page: exactly the settings the page shows.
 *
 * A path names a value or a whole subtree. `llm.providers.@.x` means the field of
 * the LLM provider in use, and also of the default one on the page that switches
 * back to it. Credentials survive every reset, also inside subtrees.
 */
const PAGE_PATHS: Record<PageId, string[]> = {
  situation: ['knowledge', 'user_profile.mode', 'response_sensitivity'],
  character: [
    'ai_profile',
    'user_profile.name',
    'user_profile.calling',
    'user_profile.gender',
    'llm.providers.@.temperature',
    'llm.providers.@.thinking_level',
    'llm.providers.@.persist_history',
    'llm.providers.gemini.option_split_threshold',
    'tts.settings',
    'tts.providers.speech_cpp.voice',
    'tts.providers.speech_cpp.voice_caption',
    'tts.providers.google.voice',
    'tts.providers.google.speaking_rate',
    'tts.providers.google.pitch',
    'tts.providers.google.volume_gain_db',
    'tts.providers.voicevox.speaker_id',
    'tts.providers.voicevox.style_id',
    'tts.providers.aivisspeech.speaker_id',
    'tts.providers.aivisspeech.style_id',
  ],
  avatar: [
    'avatars.ai',
    'avatars.user',
    'avatars.breathe_scale',
    'avatars.breathe_amplitude',
    'avatars.breathe_duration',
  ],
  mic: [
    'app.mic_device_id',
    'vad.start_muted',
    'vad.engine',
    'vad.volume_db_threshold',
    'vad.silence_duration_threshold',
    'vad.max_duration',
    'merge_request_threshold',
    'stt.ignore_sentences',
    'stt.providers.speech_cpp.keywords',
    'stt.providers.speech_cpp.transcript_mode',
  ],
  stream: ['twitch'],
  setup: [
    'llm.provider',
    'llm.providers.@.model',
    'llm.providers.local.max_tokens',
    'llm.fallback',
    'stt.provider',
    'stt.fallback',
    'tts.provider',
    'tts.providers.voicevox.api_url',
    'tts.providers.voicevox.engine_path',
    'tts.providers.aivisspeech.api_url',
    'tts.providers.aivisspeech.engine_path',
    'app.port',
    'app.ai_audio_sample_rate',
  ],
  logs: ['profile_mode', 'log_retention_days', 'avatars.show_debug', 'vad.shadow_silero'],
};

const CREDENTIAL_KEYS = ['api_key', 'client_id', 'client_secret'];

type Tree = Record<string, unknown>;

const isTree = (value: unknown): value is Tree =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

const read = (tree: unknown, keys: string[]): unknown =>
  keys.reduce<unknown>((node, key) => (isTree(node) ? node[key] : undefined), tree);

/** `next`, with every credential found in `previous` put back. */
function keepCredentials(previous: unknown, next: unknown): unknown {
  if (!isTree(previous)) return next;
  const out: Tree = isTree(next) ? { ...next } : {};
  for (const [key, value] of Object.entries(previous)) {
    if (CREDENTIAL_KEYS.includes(key)) out[key] = value;
    else if (isTree(value)) {
      const kept = keepCredentials(value, out[key]);
      if (kept !== undefined) out[key] = kept;
    }
  }
  return Object.keys(out).length > 0 || isTree(next) ? out : undefined;
}

/** A copy of `tree` with `keys` set to `value`; `undefined` removes the key. */
function write(tree: Tree, [key, ...rest]: string[], value: unknown): Tree {
  const out = { ...tree };
  if (rest.length === 0) {
    if (value === undefined) delete out[key];
    else out[key] = value;
  } else if (isTree(out[key]) || value !== undefined) {
    out[key] = write(isTree(out[key]) ? (out[key] as Tree) : {}, rest, value);
  }
  return out;
}

/**
 * The settings after resetting one page, or null for a page it does not know.
 * A key the defaults do not have is removed, so the server's own default applies.
 */
export function getDefaultsForTab(
  page: string,
  defaults: ParceraSettings,
  current: ParceraSettings
): ParceraSettings | null {
  const paths = PAGE_PATHS[page as PageId];
  if (!paths) return null;

  const provider = current.llm?.provider || 'gemini';
  // A page that resets the provider shows the default one afterwards.
  const providers = new Set([provider]);
  if (paths.includes('llm.provider')) providers.add(defaults.llm?.provider || 'gemini');

  let next = current as unknown as Tree;
  for (const path of paths) {
    // A field of one named provider is on screen only while that provider is in use.
    const named = /^llm\.providers\.(gemini|local)\./.exec(path)?.[1];
    if (named && named !== provider) continue;
    for (const name of providers) {
      const keys = path.replace('@', name).split('.');
      const restored = keepCredentials(read(current, keys), structuredClone(read(defaults, keys)));
      next = write(next, keys, restored);
    }
  }

  // A thinking level and a trained adapter belong to the model they were set for.
  for (const name of providers) {
    const model = ['llm', 'providers', name, 'model'];
    if (read(next, model) === read(current, model)) continue;
    for (const key of ['thinking_level', 'adapter_path']) {
      const keys = ['llm', 'providers', name, key];
      if (read(next, keys)) next = write(next, keys, '');
    }
  }

  if (page === 'situation') next = write(next, ['active_knowledge_preset_id'], '');

  return next as unknown as ParceraSettings;
}
