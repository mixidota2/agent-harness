# 実装とdiffのreview

reviewでは先にfindingを重要度順で示す。要約より、正しさ・変更容易性・不正状態・依存漏出に関する具体的な問題を優先する。

## 調査順

1. diffだけでなく、変更されたsymbolのcaller、test、設定、entrypointを読む。
2. 変更が実現しようとする利用者目的と代表変更シナリオを特定する。
3. 新旧の責務、状態owner、公開契約、依存方向を比較する。
4. findingごとに実際のfile・line・symbolを証拠として示す。
5. findingがなければ、その旨と残るtest gap・未確認事項を示す。

## 確認項目

- 業務ruleがhandler、ORM、serializer、CLIへ漏れていないか。
- 同じ状態を複数のwriterが独立に変更できないか。
- internal file pathがpublic consumerへ露出していないか。
- framework、SDK、DB固有型・例外がdomain/use caseへ漏れていないか。
- 新providerやvariant追加のたびにcallerへ条件分岐が増えないか。
- 一実装しかない抽象化が理解と変更を難しくしていないか。
- import cycleを遅延import等で隠していないか。
- testがimplementation detailではなく契約・不変条件・failureを検証しているか。
- userの対象外変更や不要なrename・formatが混ざっていないか。
- 単一ファイル（自動生成コードを除く）が 1,000 行を超えていないか（600〜800 行超で責務混在がないか）、または 1 関数が 60〜80 行超・ネスト 4 段超に肥大化していないか（平坦な `match/case` や宣言的スキーマ定義は行数のみで機械分割しない）。
- `use_cases/` に計算ロジック・構文パーサ・キャッシュ実装・生 SQL・単一入口固有の DTO 整形ループが漏れていないか。
- 6〜8 ファイル超の専門パッケージ内で「外部から呼ばれる上位入口」と「内部専用の下位部品」が同階層に混在して見通しが崩れていないか（小規模 flat パッケージでの `__init__.py` 公開限定＋`_` 内部モジュールは許容）。
- Polars `.to_dicts()` を集計・フィルタ・結合ループへ降格させていないか（集約済みの最終境界での 1 回変換は許容）、平坦な変換での冗長な `for`+`append`、同一対象に対する 4 分岐以上の巨大 `if/elif/else`、および既存・実績あるライブラリ（`dataclasses.replace` / Pydantic / `itertools` / NumPy / SciPy / OR-Tools / scikit-learn 等）で代替可能な 50 行超アルゴリズム手書きがないか。
- 制約・最適化・境界入力に対し、`0`・上下限一致（固定値）・下限競合・未解決コード（`UNKNOWN` / `NA` 等）混入のテストが抜けていないか。

## Findingの形式

```text
[severity] 問題の結論 — file:line
Evidence: 確認できるcode上の事実
Impact: 破られる不変条件または影響する変更シナリオ
Minimal fix: 最小の修正方針
Residual risk: 修正後も残るriskまたは未確認事項
```

設計の好みだけをbugとして報告しない。alternativeを提案する場合は、現行案が具体的にどのscenarioで失敗するかを示す。

