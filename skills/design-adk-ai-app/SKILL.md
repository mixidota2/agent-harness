---
name: design-adk-ai-app
description: Google ADK（Agent Development Kit）やLLMを組み込んだWebアプリケーション（FastAPI + Next.js App Router等）のモジュール構造・層境界・安全設計・状態同期・CIガードレールを設計・実装・レビューするときに使う。チャットUIとダッシュボードや複数工程ワークスペースの画面状態が連動するアプリ（Shared-State Copilot / Agentic UI）、URLディープリンク共有と常駐AIチャットを両立するNext.jsフロントエンド、破壊的AI編集の承認プレビューや同時編集制御が必要なアプリ、チャットと裏側の非同期ワークフローが共存するアプリのコード設計で使う。Pythonの汎用5層設計原則は design-python-code、ADKの個別SDK API構文は利用環境の対応スキルまたは公式ドキュメントで確認し、単なるプロンプト文面の調整やADKのCLIスキャフォールド操作だけには使わない。
---

# ADK・AI組み込みWebアプリケーションを設計する

Google ADK（またはLLMエージェント）を組み込んだWebアプリケーションを、「非決定的なAIの推論・対話状態」と「決定論的な業務ロジック・DB・画面描画データ」が混ざらないように設計する。個別案件に閉じない汎用的な設計原則・安全境界・CIガードレールを定める。

## 既存スキルとの役割分担（重複させない境界）

- **Pythonの汎用5層設計・命名・変更局所性**: `design-python-code` に従う。本スキルはその5層の上に、ADKランタイム・安全境界・AI特有の同期設計をどう載せるかを定める。
- **ADK SDKの具体的なクラス・メソッド構文**: 導入済みなら `google-agents-cli-adk-code` を参照し、なければ利用中のバージョンに対応する公式ドキュメントと実装を確認する。
- **本スキルの担当領域**:
  1. バックエンド5層に対する ADK（`Agent`, `Workflow`, `Runner`, `ToolContext`）の配置、依存隔離、プロトコル外出し
  2. ADKランタイムの安全・耐障害設計（最小権限の画面別Runner、自動再開＋べき等性、破壊的編集のステージング承認＆Undo、担当スコープ3層防御）
  3. 画面とチャットの双方向状態同期（AG-UI / JSON Patch、スレッド別セッション分離、同時編集制御の使い分け）
  4. Next.js App Router フロントエンドの合成スコープ5層構成（`app / workspace / steps / widgets / shared`）と URL共有・常駐チャット連携
  5. チャット対話と裏側非同期ワークフローの分離
  6. バックエンド AST 境界テスト＋フロントエンド依存・構造テストを束ねた統合 CI ガードレール

---

## 1. バックエンド標準5層アーキテクチャへの ADK マッピング

`agent.py` と `tools.py` だけのフラット構成をWebアプリに持ち込むと、ツール内にSQLや外部API呼び出し・業務ルールが混入してテスト不能になる。`design-python-code` の5層へ以下の通り配置する。

```text
backend/src/<package_name>/
├── models/                  # 1. 共有データモデル（Pydantic等。ADKに依存しない）
│   ├── domain.py            # 業務エンティティ・予測/集計結果モデル
│   └── ui_state.py          # 画面とエージェントが共有する軽量UI状態
│
├── <domain_modules>/        # 2. 専門モジュール群（純粋な計算・予測・最適化。ADKもDBも知らない）
│   ├── forecasting/         # Protocol + レジストリでモデルを差し替え可能にする
│   └── optimization/
│
├── infra/                   # 3. インフラ層（DB・外部ML API・ADK Session/Memory/Artifact設定）
│   ├── db/
│   ├── ml_clients/
│   └── adk_services/
│
├── use_cases/               # 4. ユースケース層（専門モジュールとinfraを束ねる業務手順）
│   └── ...                  # REST API・ADKツール・非同期Workerのすべてから共通で呼ぶ
│
├── agents/                  # 5a. AIオーケストレーション入口（ADK依存はここに閉じ込める）
│   ├── runtime.py           # App, Runner, SessionService, MemoryServiceの組み立て
│   ├── tools/               # ToolContextから状態を読み、use_casesを呼ぶ薄いアダプタ
│   ├── copilot_agent/       # 対話用（LlmAgent中心）
│   └── background_workflows/# 裏側の非同期・定期処理用（Workflow / SequentialAgent等）
│
└── api/                     # 5b. HTTP / ストリーミング入口（FastAPI等）
    ├── main.py              # lifespanでのRunner初期化と終了時 runner.close()
    ├── stream_adapter.py    # ADK Eventをフロント向けSSE / AG-UIイベントへ変換
    └── routers/             # チャットSSE・高速REST API・非同期ジョブ入口
```

### 守るべき設計原則
- **ADK依存の隔離と業務DB正本**: `models/`, `<domain_modules>/`, `infra/`（ADKサービス設定除く）, `use_cases/` から `google.adk` を一切 import しない。業務データの正本（Source of Truth）はアプリケーションDBに置き、ADKの `session.state` をデータベース代わりに使わない。
- **Web実行経路とオフライン事前計算・学習依存の分離**: バッチ抽出・ML学習専用のライブラリは `pyproject.toml` の optional dependencies（例：`precompute`）へ分離し、`api.main` の import グラフから事前計算モジュールへ到達しないようにする。
- **公開ファサードを維持したサブパッケージ分割**: 永続化ストアや多形式出力（HTML / PPTX等）のように責務が増えるモジュールは、肥大化する前に責務ごとのファイルへサブパッケージ分割し、`__init__.py` の `__all__` で公開クラスを再エクスポートして呼び出し側の import パスを不変に保つ。
- **ドメイン分析手順・評価軸のプロトコル外出し**: 業務の観点定義・意思決定目的・定型パネル構成をコードへ直書きせず、`config/protocols/<id>/protocol.yaml`（画面とスライド生成で共用）と `SKILL.md`（エージェント用手順書）に分離し、起動時に画面と動的プロンプト双方へ注入する。

---

## 2. ADK ツール・ランタイムの安全設計と耐障害性

AIエージェントが業務データの参照だけでなく編集・最適化まで担うWebアプリでは、プロンプトの工夫だけに頼らず**ランタイムとユースケース層で決定論的な安全装置を組む**。

### 2.1 ツール設計と DI（スキーマ汚染の防止）
- **ツールは `use_cases/` を呼ぶだけの薄いアダプタ**にし、SQLや外部API呼び出し・業務ルールを直書きしない。これにより画面ボタン（REST API）とチャットツールで同一の業務ロジックを共有できる。
- DBセッションや `UseCase` インスタンスはツール引数に並べず（LLM用JSONスキーマが壊れるため）、**クロージャ（ファクトリ関数）で注入**する。リクエスト文脈（担当者ID・現在の画面状態）は ADK が自動注入する `tool_context: ToolContext` から取得する。

### 2.2 画面別マルチ `Runner`（最小権限）と `lifespan` 管理
- `Runner` と `SessionService` はリクエストごとに生成せず、FastAPI の `lifespan` でシングルトンとして初期化し、終了時に `await runner.close()` を必ず呼ぶ。
- 業務フェーズ間で必要なツールや変更リスクが大きく異なる場合（例：試算画面・破壊的レイアウト編集画面・振り返り画面）は、単一エージェントに全ツールを渡さず、**画面種別ごとに `App` / `Runner` を分けて不要なツールをLLMから隠す**。
- 複数スレッドをまたいで過去の検討経緯を横断参照したい場合のみ、`infra/` に `MemoryService` を閉じ込めて長期記憶ツールを組み込む（不要なら入れない）。

### 2.3 自動再開・べき等性・重い処理の暴走防止
- 一時的なAPIエラーやストリーム中断から安全に復旧できるよう、`App(..., resumability_config=ResumabilityConfig(is_resumable=True))` を使い、例外時は直前イベントの `invocation_id` から回数上限付きバックオフで再開する。
- 再開やLLMの重複呼び出しで業務データが二重更新されないよう、`ToolContext` から一意な実行キー（`invocation_id`, `function_call_id` 等）をユースケースへ渡し、変更履歴と照合して**べき等に無害化**する。最適化など高コストなツールは1依頼あたりの実行回数上限をユースケース層で強制する。

### 2.4 破壊的 AI 編集の「dry-run ステージング → 差分プレビュー承認 → 統一 Undo」
- 配置変更や計画値の書き換えなど影響が大きいAIツールは、即座に正本を上書きしない。
- UseCase の `dry_run` モードで変更結果を計算し、正本とは別の**提案ステージング領域（`PendingProposal`）へ保存**する。同一ターン内で複数の変更ツールが連続実行された場合は、既存のステージング案の上に累積して1つの差分として見せる。
- 担当者が画面上で変更前後の差分プレビューを確認して「承認」したときだけ正本へ反映し、**手動編集と共通のサーバー永続化 Undo スタック**へ積む（破棄すれば正本は無傷のまま残る）。

### 2.5 担当スコープ・権限境界の3層防御
画面上で担当事業部やカテゴリなどの編集スコープを絞っている場合、プロンプトに書くだけではLLMが範囲外の引数を直接指定する事故を防げない。以下の3層をセットで組む。
1. **動的プロンプト明記**: `LlmAgent(instruction=callable)` で現在のスコープ条件を毎ターン伝える。
2. **ツール層での自動注入**: `ToolContext` のスコープ条件を検索・編集リクエストへ自動付与する。
3. **UseCase 層での決定論的検証**: 全編集操作の入口でスコープ外への変更を検査し、違反時は確実に拒否する（REST API 経由の手動操作も同時に守られる）。

---

## 3. チャットと画面の状態同期・同時編集制御（Shared-State Architecture）

### 原則1: 制御用の軽量ステート（SSE）と描画用の大容量データ（REST）を分ける
- `session.state` と SSE には「表示中の工程・フィルタ・選択ID・結論テキスト等の軽量な制御状態」だけを入れ、何千行もの集計表や時系列配列は入れない。
- ツールは重い結果を DB や Artifact に保存して参照IDと数行の要約だけを返し、画面コンポーネントは参照IDの更新を検知して高速な REST API から描画データを取得する。

### 原則2: AG-UI 準拠の差分配信（`STATE_SNAPSHOT` + JSON Patch `STATE_DELTA`）
- チャット SSE ストリーム開始直後に `STATE_SNAPSHOT` で最新の共有状態全体を送り、ツール実行ごとに DB 正本から再構築した最新状態との差分を **RFC 6902 JSON Patch（`add` / `replace` / `remove`）の `STATE_DELTA`** として送出する。
- SSE レスポンスにはプロキシのバッファリングを防ぐヘッダー（`Cache-Control: no-cache`, `X-Accel-Buffering: no`）を付与し、内部例外の生文字列はサニタイズしてフロントへ返す。

### 原則3: 画面の手動変更をチャット送信時に同期し、動的 `instruction` に反映する
- 業務担当者が画面上で手動変更したフィルタや表示工程は、チャット送信ペイロード（クライアント文脈）で渡して `runner.run_async()` 前に DB と `session.state` を同期する。
- `LlmAgent` の `instruction` には `ReadonlyContext` を受け取る関数を渡し、現在開いている画面・フィルタ・進捗を毎ターン動的に注入する。

### 原則4: 企画単位の共有状態とスレッド別 ADK セッションの分離
- 1つの業務企画（`project_id`）内で複数の相談スレッドを切り替えるワークスペースでは、**画面の共有状態は `project_id` 単位で DB に一元保持**し、**ADK の会話履歴セッションIDは `{project_id}__{thread_id}` でスレッド別に分離**する。
- 認証前のプロトタイプで複数人の履歴や編集状態を分ける場合は、本人識別ID（`localStorage`）とタブ単位ID（`sessionStorage`）を分離し、サーバー側でアクセス可能なセッションかを検証する。

### 原則5: 同時編集制御の使い分け（楽観ロック vs リース型排他ロック）
画面の編集粒度に応じて2つの方式を使い分ける。
- **テキスト・カード単位の編集（結論メモ・まとめ等）→ 楽観ロック**: 各項目に単調増加の `revision` を持たせ、手動保存 REST API で `expected_revision` 不一致時に HTTP 409 を返して AI 更新との上書き事故を防ぐ。
- **図面・計画全体など影響範囲が広い編集 → リース型排他ロック＋AI実行中ロック**: DB の原子的トランザクションで期限付きロック（TTL＋定期ハートビート＋画面離脱時の `sendBeacon`/`keepalive` 解放＋競合時 HTTP 423 Locked＋強制引き継ぎUI）を設け、AI ツール実行中は対象計画に実行中フラグを立てて手動編集を一時ブロックする。

---

## 4. Next.js App Router フロントエンド構成（合成スコープ5層分離）

複数工程を進めながら常駐AIチャットと双方向連携する Next.js（App Router）フロントエンドでは、「画面単位の変更局所性」「工程挿入・名称変更への耐性」「URLディープリンク共有」「工程遷移時のチャット状態維持」を同時に満たす**合成スコープ基準の5層構成**（FSD 軽量版 × App Router）を採用する。

### 4.1 5層ディレクトリ構成（`app -> workspace -> steps | widgets -> shared`）

```text
frontend/src/
├── app/                         # 1. ルーティング入口（薄いルート定義と layout.tsx による常駐枠）
│   ├── globals.css              #    デザイントークン（CSS変数）と shared/ui の最小基盤のみ
│   └── projects/[projectId]/
│       ├── layout.tsx           #    WorkspaceProvider + WorkspaceShell をマウント（遷移時も維持）
│       └── [stepId]/page.tsx    #    URLスラッグから対応する steps/* を切り替える薄いページ
│
├── workspace/                   # 2. ワークスペース統合層（App Shell・Context・工程レジストリ）
│   ├── index.ts
│   ├── workflowSteps.ts         #    全工程のID・URLスラッグ・表示名・画面種別の単一定義（SSoT）
│   ├── WorkspaceContext.tsx     #    プロジェクト状態・URL同期・askAi・AG-UI反映を仲介する Context
│   ├── WorkspaceShell.tsx       #    左列（Header + <main>）と右列（フルハイト CopilotDrawer）
│   ├── WorkspaceHeader.tsx
│   └── WorkspaceShell.module.css
│
├── steps/                       # 3. 個別工程画面スライス（UI + 固有ロジック + API呼び出し込み）
│   ├── topic-selection/         #    ※ディレクトリ名に step1 等の番号を含めない
│   │   ├── index.ts             #    公開エントリポイント（外部は index.ts のみ import 可）
│   │   ├── TopicSelectionScreen.tsx
│   │   └── TopicSelectionScreen.module.css
│   └── ...
│
├── widgets/                     # 4. 全画面横断の常駐ブロックスライス
│   └── copilot/                 #    index.ts, CopilotDrawer.tsx, *.module.css, agUiPatch.ts
│
└── shared/                      # 5. 業務工程に依存しない共通基盤
    ├── api/                     #    RESTクライアント・SSE接続・共有通信型
    ├── ui/                      #    2スライス以上で共有する汎用UI部品（図表・表・Markdown等）
    └── lib/                     #    純粋関数ユーティリティ（フォーマット・エクスポート等）
```

### 4.2 URL 共有と常駐 AI チャット双方向連携の両立
1. **動的ルートと工程レジストリ（URL＝表示の正、DB＝しおり）**:
   - 全工程の順序・名称・スラッグは `workspace/workflowSteps.ts` の1か所で管理し、表示番号は配列順から自動付与する。工程の追加やリネームがあっても `steps/` のディレクトリ名や import パスは変わらない。
   - **現在どの工程・サブステップ・観点アンカーを表示するかの正本は URL**（`/projects/[projectId]/[stepId]?substep=...#anchor`）とし、DB の `active_step` は次回起動時に前回の続きへ戻す「しおり」として非同期同期する。
2. **`layout.tsx` 内の `WorkspaceProvider` による常駐維持と疎結合連携（無限レンダー防止）**:
   - `layout.tsx`（Server Component で `params` を受け取る）に `WorkspaceProvider` と `WorkspaceShell` を置き、配下の `[stepId]/page.tsx` だけを切り替えることで、工程遷移時も `CopilotDrawer` がアンマウントされず会話が途切れない。
   - **Context の更新頻度分離**：案件・マスタ・ナビゲーション等の低頻度状態と、行選択や履歴更新のたびに書き換わる画面別チャット連携バインディング（例：`CopilotBinding`）は別 Context に分離し、子画面のバインディング登録がページツリー全体の再レンダーを誘発しないようにする。
   - **バインディング登録フックの参照安定化**：各工程画面から親へ画面別チャット連携バインディングを登録する `useEffect` では、再読込や選択コールバック（例：`onReload` 等）の関数参照を依存配列に直接入れず `useRef`（または `useEffectEvent`）で保持し、毎レンダー新規生成されるインライン関数による無限再レンダーループ（React Concurrent Transition による `router.push` 停止の原因）を防ぐ。
   - **画面 → チャット**: 各工程画面は `CopilotDrawer` を直接 import せず、`useWorkspace().askAi(prompt)` を呼ぶ。
   - **チャット → 画面**: AG-UI の `STATE_SNAPSHOT` / `STATE_DELTA` を受けたら `syncWorkspaceState()` で状態を更新し、AI が工程・サブステップを変えた場合は `router.push()` で URL も追従させる。
3. **フルハイト常駐ドロワーと開閉操作の一元化**:
   - `WorkspaceShell` は画面全体を左右2列の Flexbox（`height: 100vh`）とし、右側の `CopilotDrawer` はヘッダー領域も含めたフルハイトで開閉する。開閉トリガーはドロワー側（および閉じた状態の右端タブ）に集約し、ヘッダーに重複ボタンを置かない。

---

## 5. チャット対話と裏側非同期ワークフローの使い分け

チャット対話と裏側の非同期処理（定期バッチ・Webhook・ワンショットAI処理）が共存する場合は、入口のエージェント種別を分けて下層の `use_cases/` と `tools/` を共有する。

| 処理の性質 | 使うべき ADK プリミティブ | 制御の設計 |
| :--- | :--- | :--- |
| **チャット対話**（曖昧な指示の解釈・対話的な深掘り） | `LlmAgent`（必要に応じ `sub_agents` 委譲） | 自由テキスト＋画面コンテキスト。ツール実行と `state_delta` で画面連動しつつ応答する。 |
| **裏側の非同期 AI 処理**（手順が決まったパイプライン・自動生成） | ADK `Workflow` / `SequentialAgent` / `ParallelAgent` / `LoopAgent` | **進行管理を LLM に任せない**。フローを決定論的に固定し、推論が必要なノードだけに構造化出力付き `LlmAgent` を置く。 |
| **AI 判断が不要な定型処理**（集計・定型推論） | **ADK を通さない** | FastAPI の REST ルーターやワーカーから直接 `use_cases/` を呼ぶ。 |

---

## 6. テスト・評価とバックエンド・フロントエンド統合 CI ガードレール

品質と層境界をドキュメント上の約束に留めず、**バックエンド・フロントエンド双方の自動検査をローカル1コマンド（`scripts/ci.sh`）と `.github/workflows/ci.yml` 並列ジョブに組み込む**。

### 6.1 単体テストとエージェント評価（Eval）の分離
- **`tests/unit/`（決定論的・LLM呼び出しゼロ）**: 専門モジュール・`use_cases/`・モック `ToolContext` を渡したツール・`stream_adapter` を高速に検証する。LLM 応答文面のキーワード一致を単体テストに書かない。
- **`tests/eval/`（確率的振る舞い検証）**: ツール選択・引数精度（Trajectory）や回答品質は 導入済みの `google-agents-cli-eval`、または利用中のSDKの公式評価手順に従い専用 Eval で測る。

### 6.2 バックエンド AST 自動境界テスト（`tests/unit/test_import_boundaries.py`）
Python 標準 `ast`（相対 import・`from pkg import sub` 解決を含む）で以下を `pytest` で強制する。
1. **ADK 依存の隔離**: `models/`, `<domain_modules>/`, `infra/`（ADK設定除く）, `use_cases/` が `google.adk` を import しないこと。
2. **5層単方向依存と横参照禁止**: 層逆流の禁止に加え、専門モジュール同士・異なる機能スライス（`use_cases/<feature_a>` ↔ `<feature_b>`）間の直接横参照・`api/routers/` 同士の横参照、および `api/routers/` から `infra/` への直接参照を禁止する。
3. **Web 入口からの事前計算到達遮断**: `api.main` からの到達可能モジュールにバッチ抽出・ML学習・CLI モジュールが含まれないこと。
4. **単一ファイル行数上限（例：1,000行以下）**: モノリス化を検出し、公開ファサード付きサブパッケージ分割を促す。

### 6.3 フロントエンド CSS Modules 隔離・依存境界・構造テスト
1. **CSS Modules 隔離**: 各 `steps/*`・`widgets/*`・`workspace/` のスタイルを `*.module.css` へ閉じ、`app/globals.css` はデザイントークンと `shared/ui` の最小スタイルのみ（例：450行以下）に保つ。
2. **`dependency-cruiser`（`.dependency-cruiser.cjs`）**:
   - `steps/*` 同士・`widgets/*` 同士の横参照禁止、`steps/*` ↔ `widgets/*` の直接結合禁止
   - `steps/*`・`widgets/*` 外部からの内部ファイル直接 import（Deep Import）禁止（`index.ts` のみ許可）
   - 下位層→上位層の逆流禁止、循環依存禁止、孤立ファイル（デッドコード）禁止
3. **`vitest` 構造テスト（`src/architecture.test.ts`）＋画面振る舞いテスト**:
   - 全 `steps/*`・`widgets/*` に `index.ts` と `*.module.css` が存在すること
   - `steps/` 配下に `step1` 等の番号付きディレクトリ名がないこと
   - `*.module.css` のハイフン付きクラス名が同ディレクトリの `.tsx` で `styles["..."]` を通さず素の文字列参照されていないこと
   - `shared/ui/` 直下の部品が2スライス以上から共有されていること、および `utils` / `common` / `helper` / `apply` / `model` 等の曖昧なファイル名がないこと
   - 単一 TS/TSX ファイルの行数上限（例：750行以下）。なお上限回避のためだけに無関係な責務のフックや遷移関数を別ファイル（例：排他ロック用フックファイル）へ押し出す「名義貸し配置」を禁止する。
   - 構造テストに加え、チャット同期・スコープ制限・承認プレビュー・ロック表示・**親 Context 側のバインディング state 更新を実際に動かす stateful ハーネスを繋いだ状態での無限再レンダー非発生**など主要操作の振る舞いテスト（Testing Library 等）を整備する。

### 6.4 統合 CI の標準構成
- **ローカル・pre-push・GitHub Actions の完全一致**: `.githooks/pre-push`・`scripts/ci.sh`・`.github/workflows/ci.yml` で、Backend（`ruff check` / `ruff format --check` / 型チェック［`ty` または `pyright`］ / `pytest`＋AST境界テスト）と Frontend（`biome check` / `tsc --noEmit` / `depcruise` / `vitest run`＋構造テスト / `next build`）を漏れなく統一実行する。

---

## 7. インタラクティブ UI（キャンバス・複数ペイン）の不変条件

図面キャンバスや複数ペインの業務画面と AI チャットを組み合わせる場合は、操作体験の破綻を防ぐため以下の不変条件を守る。

1. **視点（ズーム・パン）の不変維持**: 要素の追加・移動・削除や API 再取得の前後で表示倍率とスクロール位置をリセットしない。拡大縮小はカーソル位置中心で計算する。
2. **ポインタ操作の非競合と一貫した Undo**: 画面パンと範囲選択を競合させず、単体クリックは1要素のみを選択、`Esc` や余白クリックで全解除する。手動編集と AI 承認反映を共通の多段階 Undo（`Cmd/Ctrl+Z`＋ボタン）で戻せるようにする。
3. **派生表示の即時再計算**: 手動または AI 承認で正本データが変わったら、合計値・差分・一覧などの派生表示を同一正本から即時再計算し、一部ペインだけ古い値が残る不整合を起こさない。
4. **自己完結した画面文言とドメイン表記統一**: 指標やラベルには「何の・いつの・何との比較か」を省略せずに添え、対象組織の正式用語と具体的な担当役割名を使う（「ユーザー」「使う人」や冗長なメタ見出しを避ける）。
5. **主作業領域のファーストビュー確保（Progressive Disclosure）**: 一覧表や図面キャンバスの上部に一括設定・詳細フィルタ等の補助パネルを置く場合、初期表示は現在値の1行サマリ＋開閉トグル（`aria-expanded="false"`）に折り畳み、入力フォームと実行ボタンは展開時のみ表示する。操作結果・エラーバナーは補助パネルより上（ツールバー直下）へ配置し、視界外へ押し出されないようにする。

---

## 設計・レビュー時のチェックリスト

- [ ] **ADK 依存隔離と Web/バッチ分離**: `models/`, 専門モジュール, `infra/`（ADK設定除く）, `use_cases/` が `google.adk` を import せず、`api.main` から事前計算・学習モジュールへ到達しないか？
- [ ] **ツールの薄さと DI**: `agents/tools/` は `use_cases/` への薄い委譲のみか？インフラ依存はファクトリ注入、文脈は `ToolContext` 経由になっているか？
- [ ] **安全・耐障害設計**: 画面別に最小権限の `Runner` を分け、`lifespan` で `runner.close()` を呼んでいるか？`ResumabilityConfig` 自動再開＋実行キーによるべき等性＋重い処理の回数制限があるか？
- [ ] **破壊的編集の承認とスコープ3層防御**: 影響が大きい AI 編集は dry-run ステージング→差分プレビュー承認→手動編集と共通の Undo スタックになっているか？担当スコープはプロンプト＋ツール注入＋UseCase 決定論的検証の3層で守られているか？
- [ ] **共有状態同期と同時編集制御**: 軽量状態は AG-UI（`STATE_SNAPSHOT` + JSON Patch `STATE_DELTA`）、大容量データは REST に分離しているか？スレッド別 ADK セッション分離と、編集粒度に応じた楽観ロック（409）またはリース型排他ロック（423＋AI実行中ロック）を備えているか？
- [ ] **Frontend 5層構成と URL/常駐チャット両立**: `app -> workspace -> (steps | widgets) -> shared` に分離し、`steps/` に番号を含めず、`workflowSteps.ts` と動的ルートで URL＝正本・DB＝しおりとしているか？`layout.tsx` の `WorkspaceProvider` でフルハイト常駐チャットと双方向連携し、低頻度状態とチャット連携バインディングの Context 分離・`useRef` 安定化で無限再レンダーを防いでいるか？補助設定パネルは初期折り畳みになっているか？
- [ ] **Backend + Frontend 統合 CI**: Backend AST 境界テスト（ADK隔離・機能スライス間横参照禁止・事前計算遮断・行数上限とラチェット卒業）と Frontend ガードレール（CSS Modules・`dependency-cruiser`・`vitest` 構造テスト・名義貸し配置禁止・Biome・`tsc`・`next build`）が `.githooks/pre-push`・`scripts/ci.sh`・`.github/workflows/ci.yml` で統一実行されるか？

