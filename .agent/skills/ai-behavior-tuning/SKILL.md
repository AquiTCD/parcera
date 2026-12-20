---
name: ai-behavior-tuning
description: Real-time interaction and persona tuning guide for STT -> LLM -> TTS dialogue pipelines.
---

# Skill: Real-time Interaction & Persona Tuning

このスキルは、STT (聞き取り) → LLM (思考) → TTS (発話) というパイプラインを持つリアルタイム対話エージェントにおいて、キャラクターの「実在感」と「挙動の自然さ」を最適化するためのエンジニアリング手法を定義する。

## 🎯 Objective
特定のキャラクター性（執事、友人、師匠、etc.）に関わらず、AI特有の「不自然な反応（鸚鵡返し、過剰な丁寧さ、タイミングの悪さ）」を排除し、ユーザーがその存在に違和感を持たずに共存できる状態を作り出す。

## 🔍 Step 1: Pipeline Diagnosis (パイプライン診断)
ログ（`sample.log`等）を分析し、以下の3つの観点で「違和感」を特定する。

1. **認知的違和感 (Cognitive Friction)**
   - **Mirroring (鸚鵡返し)**: ユーザーの発言をなぞっていないか？（意味を理解せず言葉を返しているAI臭さ）
     - *Bad*: 「痛い！」「痛いね！」 / *Good*: 「痛い！」「今の削りはヤバいｗ」
     - **Anti-Plagiarism Principle**: ユーザーの名詞・形容詞を直後に使わない。
     - **Vocabulary Asymmetry (語彙の非対称性)**: 同じ興奮（Wow!）を共有する場合でも、ユーザーとは異なる語彙（That was close!）を意図的に選択し、AIが独自の意思を持つ「独立した相棒」であることを強調する。
   - **Generic Responses**: キャラクター設定（Profile）を無視して「すごいですね」「わかる」「うんうん」といった汎用的な「AIの相槌」に逃げていないか？
   - **Mechanical Over-inference (知ったかぶり)**: 画面情報から「カウンター」「確定反撃」などの具体的なゲーム用語を憶測で語り、ユーザーの認識と食い違っていないか？
     - **Principle: Result-Focus over Mechanics**: 理由や原因（Why/How）を特定せず、起きた結果（Result）や視覚的な衝撃（Effect）に反応すること。
2. **社会標識のズレ (Social Signaling Error)**
   - **Distance Control**: 設定上の関係性に対して、不自然な「敬称」や「名前呼び」が混入していないか？（接客AI化の兆候）
   - **Variable Collision Check**: 注入される複数のガイドライン（例：共通プロンプト vs Twitch用ガイドライン）の間で、呼称や振る舞いの指示が矛盾していないかを確認する。
   - **Tag Isolation (タグの漏洩)**: 入力ラベル（`[Twitch Viewer]`等）がAIの出力に混入していないか？
   - **Hallucinated Interaction (妄望ビューワー)**: チャットが届いていないのに「チャット欄」に言及したり、実在しない視聴者を召喚して会話を繋いでいないか？
3. **時間的違和感 (Temporal Friction)**
   - **Response Fatigue**: 独り言や短い囁きに対して、過剰に反応しすぎていないか？（頻度のミスマッチ）

## ⚙️ Step 2: Analytical Tuning (データに基づく解析と調整)
挙動の違和感を感覚だけで調整するのではなく、実際のログデータに基づいたシミュレーションを行い、最適なパラメータを導き出す。

### 1. ログ解析 (Log Analysis)
過去の対話ログ（`sample3.log` 等）を解析し、現状の「重み（文字数や漢字の密度）」に対する実際の反応率を可視化する。
- **Tool**: `scripts/research/analyze_interaction.py`
- **Metric**: `Actual response rate by weight range` を確認し、どの長さの発話が無視されているか、あるいは反応しすぎているかを特定する。

### 2. パラメータ・シミュレーション (Simulation)
新しい感度設定（midpoint, slope, max_prob）を適用した場合に、過去のログに対してどれくらいの反応率になるかを事前にシミュレートする。
- **Execution**: `python scripts/research/analyze_interaction.py sample.log --custom 16.0 0.15 0.45`
- **Goal**: 平均反応率（Total Expected）が想定範囲内（例: 40-50%）に収まり、かつ短文（Weight 10以下）への反応が適切に抑制されているかを確認する。

## 🛠 Step 3: Tuning Layers (修正レイヤーの適用)
シミュレーションで得られた最適な数値を適用し、さらに個別のキャラクター表現を磨き上げる。

### 1. 感度レイヤー (Sensitivity Settings)
発話の「重み」や「長さ」に対する反応確率を調整する。
- **Probability Filter**: `max_prob` を調整し、敢えて「黙って見守る」余白を作る。
- **Threshold Tuning**: 短い発話をノイズとして切り捨てるか、あえて拾うかの境界線を定める。

### 2. 制約レイヤー (Structural Constraints)
キャラクター性に依存しない、対話品質の「底上げ」を行う。
- **Anti-Mirroring Constraints**: 「言葉をなぞることは知性の欠如である」という強い制約をプロンプトに課す。ユーザーが主観（「痛い！」）で話すなら、AIは客観（「今の削りは痛そうｗ」）で反応するなど、視点をズラすよう指示する。
- **Recency Bias Optimization**: キャラクターの根幹に関わる「絶対に破ってはいけない制約（名前呼び禁止等）」は、プロンプトの最後に配置し、かつ強い否定形で締めくくる。
- **TTS Optimization**: 初速を上げるため、最初の1文を短く保つ、句読点を適切に使うなどの構造化を行う。

### 3. 表象レイヤー (Persona & Tone)
ユーザーが定義した `ai_profile` や `knowledge` を、どう「声」に変換するかを定義する。
- **TTS Constraints (TTSの制約考慮)**: **最重要ポイント。** 最終出力はテキストではなく「音声（TTS）」である。
  - 「……（絶句）」といった書き方は、音声では不自然な無音になるだけで感情が伝わらない。
  - 感情を乗せるには、句読点の多用や「あぁ！」「えっ！？」などの叫び系フィラーを短く使う方が効果的。
  -  phonetic clarity (ひらがな表記の推奨) を考慮し、読み間違えそうな漢字を避ける。
- **Role Alignment**: 設定された役割（執事、悪友、etc.）が、ユーザーの意図する距離感で出力されているか検証する。
- **Knowledge Injection**: 汎用的な会話ではなく、特定の状況（ゲームの状況、特定のトピック）に基づいた「生きた知識」を優先的に使うよう誘導する。

## ✅ Step 4: Iterative Refinement (反復改善)
- チューニングは一度で終わらせず、実プレイのログを元に「修正 → 比較 → 再修正」を繰り返す。
- キャラクターの根幹に関わる修正を行う際は、必ずユーザーの意図（どんな関係性でありたいか）を再確認する。
