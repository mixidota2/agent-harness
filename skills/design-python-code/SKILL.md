---
name: design-python-code
description: Pythonのコードを書く・変える前に、package・module・class・function・data modelの置き場所と責務、依存方向、公開API、外部依存境界を決める（設計・実装・レビュー）。新しいPythonアプリ・package・moduleを作るとき、「〜できるようにして」「〜して欲しい」等の機能追加・変更で、新しいclass・function・data model・状態を足す、既存moduleへロジックや判断を追加する、責務や状態の置き場所が変わるときは、依頼文に設計・配置・分割等の語がなくても、最初のコード編集の前に使う。package構成の決定・再編、巨大moduleの分割、SRP・凝集度・結合度・変更局所性の改善、Protocol・port/adapter等の抽象化要否の判断、Pythonの設計レビューにも使う。置き場所が変わらない数行の局所的なbug・構文修正、定数・設定値の変更だけ、typo、format/lint、依存libraryの導入や使い方、patternの概念説明だけ、設計済み依存ruleの機械的設定、複数system・teamの合意用Design Doc作成では使わない。
---

# Pythonコードを設計する

Pythonコードの境界を、見た目やpattern名ではなく、実際の責務・状態・依存・変更シナリオから決める。既存構造を調べ、必要な最小変更を候補として作り、責務・owner・依存と変更局所性を反証してから提案または実装する。

## 作業モードを決める

依頼を次のモードへ分類する。必要なら複数を組み合わせる。

- `architecture`: project内のpackage境界と依存方向を設計する。
- `module`: package内のfile、class、functionを分割・統合・移動する。
- `domain`: 状態、不変条件、業務操作、状態変更権限を設計する。
- `boundary`: 公開API、Protocol、外部system・frameworkとの境界を設計する。
- `implementation`: 合意済みまたは依頼された設計をコードへ反映する。
- `review`: 既存コードや差分の設計上の問題を証拠付きで指摘する。

設計依頼では提案までに留め、実装依頼がある場合だけ編集する。レビュー依頼ではread-onlyを保つ。

## 標準5層アーキテクチャと設計原則

新規アプリケーションや複数機能を持つパッケージを設計するときは、以下の**標準5層構造**と依存方向（上から下への単方向：`入口 → use_cases → 専門モジュール / infra → models`）を基準にする。

```text
src/<package_name>/
├── models/               # [1. 共有データモデル] 複数モジュールをまたぐ中核エンティティ・値オブジェクト（処理ロジックなし）
├── <domain_modules>/     # [2. 専門モジュール群] 予測・最適化・ルール検証・効果推定など（互いに import しない）
├── infra/                # [3. インフラ層] DB・ファイルI/O・外部API・LLM SDK のアダプタ（業務判断を持たない）
├── use_cases/            # [4. ユースケース層] 専門モジュールと infra を順番に呼んで業務操作を完結させる
└── api/ , cli.py         # [5. 入口] HTTP ルーター・CLI・AI ツール定義（use_cases を呼ぶだけ）
```

1. **データモデルの配置（共有モデルの集約＋モジュール固有型の内包）**：
   - 複数モジュール間で受け渡す中核のデータ構造は `models/` に名詞ごとのファイルで集約する。
   - 単一の専門モジュール内部でしか使わない設定・中間データ型、および API 境界専用の Request/Response スキーマは `models/` に混ぜず、各モジュール内に置く。
2. **専門モジュール同士の独立とトップレベル階層の粒度統一**：
   - 各専門モジュールは `models/` の型を入力・出力とし、自分の専門領域の計算・検証・変換だけを行う。**専門モジュール同士は互いに import しない**（あるドメインモジュールが別の計算モジュールを呼んで手続きを回さない）。
   - トップレベルには同じ粒度のパッケージだけを並べ、1か所からしか使われない下位部品はパッケージ内に収める。アプリ本体の責務ではない一時的な比較・検証スクリプトは `scripts/` に切り出す。
3. **手続き的オーケストレーションの `use_cases/` への分離**：
   - 複数の専門モジュールと `infra/` を順番に呼び出して1つの業務操作を完結させる手続きは、専門モジュールや `api/` に押し込めず `use_cases/` に置く。
   - **推奨：`infra/` は接続先ごとのモジュールにする**。`infra/` には接続先（BigQuery、データベース、オブジェクトストレージ、外部 API など）ごとのモジュールを置く。「業務データの書き出し」「予測結果の保存」のような業務の操作や対象ごとにファイルを分けず、業務上の確認や判断（当日分のデータが届いているかの判定など）も持たせない。それらは `use_cases/` が `infra/` のモジュールを呼んで行う。
   - **推奨：コマンドラインの入口は `cli.py` に統一する**。手動で実行するコマンドも、定期実行ジョブの起動コマンドも `cli.py` に置き、`jobs.py` のような別名の入口ファイルを作らない。
4. **細切れファイルの禁止と『リーダブルコード』の命名原則**：
   - `apply.py`・`recommend.py`・`operations.py` のように動詞1つ・1操作ごとにファイルを細切れにしない。
   - 多義語や標準的な技術用語と衝突する曖昧な名前（`model.py`、`table.py`、`data.py`、`utils.py`、`common.py`、`manager.py`、`processor.py` 等）を禁止し、名前だけで「データ定義か・計算/検証か・状態変更を伴うユースケースか」が判別できる具体的な名前を付ける。
5. **単一モジュール 1,000 行上限・ラチェット延命の禁止・既存ライブラリの優先活用**：
   - 単一ファイルが 1,000 行を超える場合は責務の混在（状態更新 Command と参照ビュー Query の同居など）または冗長な手書き記述を疑う。600〜800 行を超えた時点で分割・圧縮を検討し、行数上限を逃れるためだけの改行詰め・式圧縮や無関係な隣接ファイルへの関数押し出しを禁止する。
   - 表形式データの集計・結合・重複排除・欠損補完を `.to_dicts()` / `zip(to_list())` の Python ループへ降格させず、導入済みライブラリ（Polars 式・`dataclasses.replace`・Pydantic スキーマ・`itertools`・NumPy/SciPy/OR-Tools 等）で宣言的に記述する。
   - 複数操作を受け付ける入口や UseCase では、素の `str`＋`dict[str, Any]` の巨大 `if/elif` リレーやプレフィックス埋め込み文字列キーを避け、型付きコマンドとディスパッチ表、およびデータ境界での事前正規化（未解決コード・番兵文字列の隔離）を徹底する。

## 必須ワークフロー

1. 対象repositoryの`AGENTS.md`、tree、entrypoint、設定・依存注入、公開API、test配置を確認する。既存方式を推測で置き換えない。
2. actor、達成したいこと、成功条件、変更範囲、既知の制約を整理する。指定されたpattern名は目的ではなく候補手段として扱う。
3. 異なる軸から代表的な変更シナリオを2〜5個挙げる。各シナリオについて、変更すべき場所と変更が波及してはいけない場所を定める。技術分類を横断して同時変更されるfile群がある場合、その変更理由を一つのcapability・処理段階・variantへ閉じ込められないか検討する。
4. 業務上の意味、状態、不変条件、semantic owner、state authority、source of truth、外部依存を特定する。確認済み事実、仮定、未確認事項を分ける。
5. 現状維持を含む最小案を最初に評価する。directoryや抽象化は、実在する責務境界・variation・交換またはtest上の必要性がある場合だけ追加する。
6. 作業モードに対応するreferenceを読み、提案または実装へ反映する。
7. 設計結果には、提案tree、各package/moduleの責務と非責務、公開面、依存方向、主要なtrade-offを含める。複数のentrypoint・pipeline・実験経路がある場合は、共有するuse caseと各経路に残す責務も示す。既存構造が妥当なら、再編しない理由を示す。
8. 推奨案を確定する前に`references/design-validation.md`の独立したself-reviewを行う。候補→反証→修正→同じrubricで再評価し、新規境界ごとのMerge/Deleteとentrypointごとの推移的依存を記録する。根拠付きの`Pass / Revise / N/A`を示し、未解決の`Revise`や未確認の判断を合格として扱わない。
9. 実装した場合は`references/implementation-validation.md`で差分、test、lint/type check、必要なimport boundary checkを検証する。設計・reviewのみなら検証計画と未実行を区別し、編集しない。
10. 結論から報告し、変更内容、検証結果、残る仮定・risk・未完了事項を区別する。

## Referenceの選択

`references/core-principles.md`は常に読む。その上で、該当するものだけ読む。

- project・package境界、feature/capability分割、composition root: `references/architecture-and-packages.md`
- flat package、巨大module（1,000行上限・60〜80行関数・UseCase振り分け先・パッケージ内粒度）、file/class/functionの分割・統合: `references/module-decomposition.md`
- entity、value object、状態遷移、不変条件、writer、構造化キー、実行可能領域オーナー分離: `references/domain-modeling.md`
- 公開API、Protocol、port/adapter、外部例外、retry、入力境界での正規化・番兵文字列隔離: `references/interface-boundaries.md`
- Pythonでの具体的な表現方法（Polars・`match/case`・3段階ライブラリ確認ゲート含む）: `references/python-techniques.md`
- 候補設計・reviewでの反証と再評価: [design-validation.md](references/design-validation.md)
- 実装後のtest・品質check、またはその検証計画: [implementation-validation.md](references/implementation-validation.md)
- 既存リンクから検証先を選ぶ互換entrypoint: [validation.md](references/validation.md)
- 既存コードまたはdiffのreview: `references/implementation-review.md`

## 完了条件

- 提案が確認したコード・設定・用語に基づいている。
- 主要な責務、所有する状態、公開面、依存方向を追跡できる。
- 代表変更が無関係なmoduleへ不必要に波及せず、異なる軸の反証にも耐える。
- 新規境界のMerge/Delete、各entrypointの推移的依存、10観点の根拠付き判定を追跡できる。
- 推奨案には`Revise`が残っていない。証拠不足なら必要な確認と暫定案を示し、検証済みと称さない。
- 新しい抽象化ごとに、現在の必要性または実在するvariationを説明できる。
- 設計のみ、review、implementationの変更権限を守っている。
- 実装した場合は、関連testと品質checkの結果を報告している。

