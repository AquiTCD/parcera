/** Every setting on the settings screen: its page, its control and the config path it writes. */

export type Op = 'text' | 'number' | 'toggle' | 'slide' | { pick: RegExp };

export interface Row {
  path: string;
  page: string;
  label: string;
  op: Op;
  nth?: number;
  scenario?: string;
  by?: 'label' | 'placeholder';
}

export const S = 'シチュエーション';
export const C = 'キャラクター';
export const V = 'アバター';
export const M = 'マイク';
export const T = '配信';
export const U = 'セットアップ';
export const L = 'ログ';

export const PAGE_IDS: Record<string, string> = {
  [S]: 'situation', [C]: 'character', [V]: 'avatar', [M]: 'mic', [T]: 'stream', [U]: 'setup', [L]: 'logs',
};

export const ROWS: Row[] = [
  // situation
  { path: 'knowledge', page: S, label: '例: 今日の配信テーマや、AIに覚えておいてほしいルール・攻略メモなど', by: 'placeholder', op: 'text' },
  { path: 'user_profile.mode', page: S, label: '対話モード', op: { pick: /会話（チャット/ } },
  { path: 'response_sensitivity', page: S, label: '反応頻度', op: { pick: /高（よく/ } },

  // character
  { path: 'ai_profile.name', page: C, label: '名前', op: 'text' },
  { path: 'ai_profile.species', page: C, label: '種族', op: 'text' },
  { path: 'ai_profile.gender', page: C, label: '性別', op: 'text' },
  { path: 'ai_profile.personality', page: C, label: '性格', op: 'text' },
  { path: 'ai_profile.tone', page: C, label: '口調', op: 'text' },
  { path: 'ai_profile.first_person', page: C, label: '一人称', op: 'text' },
  { path: 'ai_profile.hobbies', page: C, label: '趣味', op: 'text' },
  { path: 'user_profile.name', page: C, label: 'あなたの名前', op: 'text' },
  { path: 'user_profile.calling', page: C, label: 'AIからの呼び方', op: 'text' },
  { path: 'user_profile.gender', page: C, label: '性別', nth: 1, op: 'text' },
  { path: 'llm.providers.gemini.temperature', page: C, label: 'Temperature', op: 'slide' },
  { path: 'llm.providers.gemini.thinking_level', page: C, label: '思考レベル', op: { pick: /high（/ } },
  { path: 'llm.providers.gemini.persist_history', page: C, label: '会話履歴を保持', op: 'toggle' },
  { path: 'llm.providers.gemini.option_split_threshold', page: C, label: '文章の分割文字数', op: 'number' },

  // voice
  { path: 'tts.providers.speech_cpp.voice', page: C, label: '固定ボイス (.voice.gguf)', op: { pick: /v-one/ } },
  { path: 'tts.settings.speedScale', page: C, label: '話速', op: 'slide' },
  { path: 'tts.providers.google.voice', page: C, label: '音声モデル', scenario: 'gtts', op: { pick: /ja-JP-A/ } },
  { path: 'tts.providers.google.speaking_rate', page: C, label: '話速 (Speaking Rate)', scenario: 'gtts', op: 'slide' },
  { path: 'tts.providers.google.pitch', page: C, label: 'ピッチ (Pitch)', scenario: 'gtts', op: 'slide' },
  { path: 'tts.providers.google.volume_gain_db', page: C, label: '音量ゲイン (Volume Gain dB)', scenario: 'gtts', op: 'slide' },
  { path: 'tts.providers.voicevox.speaker_id', page: C, label: 'キャラクター（音声モデル）', scenario: 'cloud', op: { pick: /spk/ } },
  { path: 'tts.providers.aivisspeech.style_id', page: C, label: 'キャラクター（音声モデル）', scenario: 'local', op: { pick: /spk/ } },
  { path: 'tts.settings.speedScale', page: C, label: '話速', scenario: 'local', op: 'slide' },
  { path: 'tts.settings.intonationScale', page: C, label: '抑揚', scenario: 'local', op: 'slide' },
  { path: 'tts.settings.pitchScale', page: C, label: 'ピッチ', scenario: 'local', op: 'slide' },
  { path: 'tts.settings.volumeScale', page: C, label: '出力音量', scenario: 'local', op: 'slide' },
  { path: 'tts.settings.tempoDynamicsScale', page: C, label: '話速の緩急', scenario: 'local', op: 'slide' },

  // avatar
  { path: 'avatars.ai.assets_dir', page: V, label: 'AIアバター パス', op: 'text' },
  { path: 'avatars.user.assets_dir', page: V, label: 'あなたのアバター パス', op: 'text' },
  { path: 'avatars.ai.flip_horizontal', page: V, label: '左右反転する', op: 'toggle' },
  { path: 'avatars.user.flip_horizontal', page: V, label: '左右反転する', nth: 1, op: 'toggle' },
  { path: 'avatars.ai.chroma_key_enabled', page: V, label: '背景透過（クロマキー）', op: 'toggle' },
  { path: 'avatars.user.chroma_key_enabled', page: V, label: '背景透過（クロマキー）', nth: 1, op: 'toggle' },
  { path: 'avatars.ai.chroma_key_color', page: V, label: 'クロマキー色', op: { pick: /ブルーバック/ } },
  { path: 'avatars.user.chroma_key_color', page: V, label: 'クロマキー色', nth: 1, op: { pick: /ブルーバック/ } },
  { path: 'app.windows.ai.visible', page: V, label: 'アバターウィンドウを表示する', op: 'toggle' },
  { path: 'app.windows.user.visible', page: V, label: 'アバターウィンドウを表示する', nth: 1, op: 'toggle' },
  { path: 'app.windows.ai.alwaysOnTop', page: V, label: '常に最前面に表示する', op: 'toggle' },
  { path: 'app.windows.ai.locked', page: V, label: '起動時にウィンドウ位置をロックする', op: 'toggle' },
  { path: 'app.windows.ai.x', page: V, label: 'X座標', op: 'number' },
  { path: 'app.windows.ai.y', page: V, label: 'Y座標', op: 'number' },
  { path: 'app.windows.ai.width', page: V, label: '幅', op: 'number' },
  { path: 'app.windows.ai.height', page: V, label: '高さ', op: 'number' },
  { path: 'app.windows.ai.control_corner', page: V, label: '操作ボタンの表示位置', op: { pick: /左上/ } },
  { path: 'avatars.breathe_scale', page: V, label: '呼吸のスケーリング幅', op: 'number' },
  { path: 'avatars.breathe_amplitude', page: V, label: '呼吸の上下動幅 (px)', op: 'number' },
  { path: 'avatars.breathe_duration', page: V, label: '呼吸の周期基準 (ms)', op: 'number' },

  // microphone
  { path: 'app.mic_device_id', page: M, label: '使用するマイク', op: { pick: /USB Mic/ } },
  { path: 'vad.start_muted', page: M, label: '起動時ミュート', op: 'toggle' },
  { path: 'vad.engine', page: M, label: '発話の検出方法', op: { pick: /Silero VAD/ } },
  { path: 'vad.volume_db_threshold', page: M, label: '音量閾値 (dB)', op: 'slide' },
  { path: 'vad.silence_duration_threshold', page: M, label: '発話終了判定の無音時間 (秒)', op: 'number' },
  { path: 'vad.max_duration', page: M, label: '最大録音時間 (秒)', op: 'number' },
  { path: 'merge_request_threshold', page: M, label: '発話の結合待機時間 (秒)', op: 'number' },
  { path: 'stt.providers.speech_cpp.keywords', page: M, label: '認識させたい単語（カンマ区切り・最小限推奨）', op: 'text' },
  { path: 'stt.ignore_sentences', page: M, label: '無視するフレーズ', op: 'text' },
  { path: 'stt.providers.speech_cpp.transcript_mode', page: M, label: '文字起こしモード', op: { pick: /verbatim/ } },

  // Twitch
  { path: 'twitch.enabled', page: T, label: 'Twitch連携を有効にする', op: 'toggle' },
  { path: 'twitch.client_id', page: T, label: 'Client ID', op: 'text' },
  { path: 'twitch.client_secret', page: T, label: 'Client Secret', op: 'text' },
  { path: 'twitch.react_to_follow', page: T, label: 'フォローに反応する', op: 'toggle' },
  { path: 'twitch.react_to_subscribe', page: T, label: 'サブスクライブに反応する', op: 'toggle' },
  { path: 'twitch.react_to_raid', page: T, label: 'レイドに反応する', op: 'toggle' },
  { path: 'twitch.react_to_bits', page: T, label: 'ビッツに反応する', op: 'toggle' },
  { path: 'twitch.wake_word', page: T, label: 'Wake Word（正規表現）', op: 'text' },
  { path: 'twitch.ignored_users', page: T, label: '無視するユーザー', op: 'text' },
  { path: 'twitch.ng_words', page: T, label: 'NGワード（正規表現・カンマ区切り）', op: 'text' },
  { path: 'twitch.response_speed', page: T, label: '反応までの待ち時間', op: { pick: /長め/ } },
  { path: 'twitch.user_cooldown', page: T, label: '同一ユーザーのクールダウン（秒）', op: 'number' },
  { path: 'twitch.global_cooldown', page: T, label: '全体のクールダウン（秒）', op: 'number' },
  { path: 'twitch.max_queue_size', page: T, label: 'キューの最大数', op: 'number' },
  { path: 'twitch.queue_expiry_seconds', page: T, label: 'メッセージの有効期限（秒）', op: 'number' },
  // comments
  { path: 'twitch.show_comments', page: T, label: 'コメントを画面に表示', op: 'toggle' },
  { path: 'twitch.comment_start', page: T, label: 'コメントの並び', op: { pick: /下から/ } },
  { path: 'twitch.comment_background', page: T, label: '背景の濃さ', op: 'slide' },
  { path: 'twitch.comment_font_size', page: T, label: 'コメントの文字サイズ', op: 'slide' },
  { path: 'twitch.tts.enabled', page: T, label: 'コメント読み上げ', op: 'toggle' },
  { path: 'twitch.tts.voice', page: T, label: '読み上げボイス (.voice.gguf)', op: { pick: /v-one/ } },
  { path: 'twitch.tts.output_mode', page: T, label: '出力先モード', op: { pick: /本体のみ/ } },
  { path: 'twitch.tts.speed', page: T, label: '話速', op: 'slide' },
  { path: 'twitch.tts.read_user_name', page: T, label: 'ユーザー名を読む', op: 'toggle' },
  { path: 'twitch.tts.replace_urls', page: T, label: 'URL を省略置換', op: 'toggle' },
  { path: 'twitch.tts.ignore_commands', page: T, label: '! コマンドを除外', op: 'toggle' },
  { path: 'twitch.tts.strip_emotes', page: T, label: 'エモートを除去', op: 'toggle' },
  { path: 'twitch.tts.name_format', page: T, label: '名前フォーマット', op: 'text' },
  { path: 'twitch.tts.url_replacement', page: T, label: 'URL 置換テキスト', op: 'text' },
  { path: 'twitch.tts.max_chars', page: T, label: '最大文字数（0=無制限）', op: 'number' },
  { path: 'twitch.tts.truncation_suffix', page: T, label: '文字数超過サフィックス', op: 'text' },
  { path: 'twitch.tts.max_queue_size', page: T, label: '読み上げキュー上限（0=無制限）', op: 'number' },
  // event effects
  { path: 'twitch.overlay.volume', page: T, label: '効果音の音量', op: 'slide' },
  { path: 'twitch.overlay.duration_seconds', page: T, label: '表示時間（秒）', op: 'slide' },
  { path: 'twitch.overlay.text_position', page: T, label: '文字の高さ（0=上、100=下）', op: 'slide' },
  { path: 'twitch.overlay.text_size', page: T, label: '文字サイズ（ソースに対する割合）', op: 'slide' },
  { path: 'twitch.overlay.text_color', page: T, label: '文字の色', op: 'text' },
  { path: 'twitch.overlay.events.follow.enabled', page: T, label: '表示する', op: 'toggle' },
  { path: 'twitch.overlay.events.follow.message', page: T, label: 'メッセージ（{name} {viewers} {months} {count}）', op: 'text' },
  { path: 'twitch.overlay.events.follow.sound', page: T, label: '効果音', op: { pick: /キラキラ/ } },
  { path: 'twitch.overlay.events.follow.transition', page: T, label: 'トランジション', op: { pick: /下からスライド/ } },

  // setup: AI model
  { path: 'llm.provider', page: U, label: '使うAI', op: { pick: /OpenAI/ } },
  { path: 'llm.providers.gemini.api_key', page: U, label: 'APIキー', op: 'text' },
  { path: 'llm.providers.gemini.model', page: U, label: 'モデル', op: { pick: /m-two/ } },
  { path: 'llm.providers.local.model', page: U, label: 'モデル', scenario: 'local', op: { pick: /Qwen3.5 4B/ } },
  { path: 'llm.providers.local.max_tokens', page: U, label: '最大出力トークン数', scenario: 'local', op: 'number' },
  // setup: recognition and synthesis
  { path: 'stt.provider', page: U, label: '認識エンジン', op: { pick: /Azure/ } },
  { path: 'stt.providers.google.api_key', page: U, label: 'APIキー', nth: 1, scenario: 'cloud', op: 'text' },
  { path: 'tts.provider', page: U, label: '合成エンジン', op: { pick: /VOICEVOX/ } },
  { path: 'tts.providers.google.api_key', page: U, label: 'Google Cloud TTS APIキー', scenario: 'gtts', op: 'text' },
  // setup: app
  { path: 'app.port', page: U, label: 'WebSocketポート番号', op: 'number' },
  { path: 'app.ai_audio_sample_rate', page: U, label: '内部音声サンプリングレート (Hz)', op: { pick: /48,000/ } },
  // setup: details
  { path: 'tts.providers.voicevox.api_url', page: U, label: 'エンジンのAPI URL', scenario: 'cloud', op: 'text' },
  { path: 'tts.providers.voicevox.engine_path', page: U, label: 'エンジン起動パス', scenario: 'cloud', op: 'text' },
  { path: 'llm.fallback.provider', page: U, label: 'フォールバック先プロバイダー', op: { pick: /OpenAI/ } },
  { path: 'llm.fallback.cooldown_seconds', page: U, label: '復帰チェック間隔（時間）', scenario: 'cloud', op: 'number' },
  { path: 'llm.fallback.providers.gemini.api_key', page: U, label: 'APIキー', nth: 2, scenario: 'cloud', op: 'text' },
  { path: 'llm.fallback.providers.gemini.model', page: U, label: 'モデル', nth: 1, scenario: 'cloud', op: { pick: /m-two/ } },
  { path: 'llm.fallback.providers.gemini.thinking_level', page: U, label: '思考レベル', scenario: 'cloud', op: { pick: /high（/ } },
  { path: 'llm.fallback.providers.local.model', page: U, label: 'モデル', nth: 1, scenario: 'local', op: { pick: /Qwen3.5 4B/ } },
  { path: 'llm.fallback.providers.local.max_tokens', page: U, label: '最大出力トークン数', nth: 1, scenario: 'local', op: 'number' },
  { path: 'stt.fallback.provider', page: U, label: 'フォールバック先プロバイダー', nth: 1, op: { pick: /Google Cloud STT/ } },
  { path: 'stt.fallback.cooldown_seconds', page: U, label: '復帰チェック間隔（時間）', nth: 1, scenario: 'cloud', op: 'number' },
  { path: 'stt.fallback.providers.azure.api_key', page: U, label: 'APIキー', nth: 3, scenario: 'cloud', op: 'text' },

  // logs
  { path: 'log_retention_days', page: L, label: 'ログを残す期間', op: { pick: /90日/ } },
  { path: 'profile_mode', page: L, label: 'パフォーマンス計測ログを表示（[PERF]）', op: 'toggle' },
  { path: 'avatars.show_debug', page: L, label: 'デバッグ情報表示', op: 'toggle' },
  { path: 'vad.shadow_silero', page: L, label: 'Silero の判定も裏でログに記録する（比較用）', op: 'toggle' },
];
