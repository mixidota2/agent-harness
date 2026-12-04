# 採点スクリプトを書く

採点スクリプトは、Runの出力と評価用の正解から、スコアを1つ計算するプログラムである。ML Projectの持ち主か、持ち主の依頼を受けたコーディングエージェントが書く。評価条件の一部なので、実験を始める前に用意して固定する。

## 採点スクリプトが要る場合

`mlh` の組み込みの採点は、予測キーと予測値の表（CSV）を正解ラベルの表と突き合わせ、WMAPE・MAE・RMSEを計算する。それで足りる課題では、採点スクリプトを書かない。

次のような課題では、採点スクリプトを書く。

- 順位を評価する（推薦、検索）。例：Recall@k、NDCG@k。
- 制約を満たすかを確かめたうえで、目的値を評価する（最適化、割り当て）。
- 予測の表の誤差以外の指標を使う。例：分位点の損失、業務上の費用。
- 表ではない出力（JSON、複数のファイル）を評価する。

## 入出力の型

採点スクリプトは、入出力の型を使って、関数を1つ書く。型は `mlh_scoring.py` が定義している。

| 型 | 内容 |
| --- | --- |
| `ScoringInputs` | 採点の入力。`artifacts_dir`（Runの出力のディレクトリ）と `labels_dir`（評価用の正解のDatasetSnapshotのディレクトリ）。どちらも読み取りだけに使う |
| `Score` | 採点できたRunのスコア。`value`（指標の値、必須）、`fold_values`（分割ごとの値）、`row_count`（評価した件数） |
| `Invalid` | Runの出力が評価の条件を満たさず、採点できないこと。`reason` に、どの条件に反したかを書く |

採点の関数は、`ScoringInputs` を受け取り、`Score` か `Invalid` を返す。`mlh` との受け渡し（入力の受け取り、結果の書き出し、戻り値の検査）は、`run` が行う。

## 書き始める

```sh
mlh scoring init scoring
```

このコマンドは、`scoring/` に `mlh_scoring.py`（型の定義）と `score.py`（関数のひな形）を置く。`score.py` の `score` 関数の中身を書く。`mlh_scoring.py` は書き換えない。

次は、最適化の課題（棚ごとの本数を割り当て、合計の上限の中で粗利の合計を大きくする）の例である。

```python
"""棚ごとの本数の割り当てを採点する。合計が上限を超える割り当ては無効とする。"""

import csv
import json

from mlh_scoring import Invalid, Score, ScoringInputs, run

MAX_TOTAL_UNITS = 10


def score(inputs: ScoringInputs) -> Score | Invalid:
    with (inputs.labels_dir / "profit.csv").open(newline="") as file:
        profit = {row["shelf"]: float(row["profit_per_unit"]) for row in csv.DictReader(file)}

    # Runの出力は信用せず、形と範囲を確かめる。
    try:
        solution = json.loads((inputs.artifacts_dir / "solution.json").read_text())
    except json.JSONDecodeError:
        return Invalid(reason="solution.json をJSONとして読めません")
    if not isinstance(solution, dict):
        return Invalid(reason="solution.json が、棚から本数への対応になっていません")
    unknown = sorted(set(solution) - set(profit))
    if unknown:
        return Invalid(reason=f"対象にない棚があります: {', '.join(unknown)}")
    if any(not isinstance(units, int) or units < 0 for units in solution.values()):
        return Invalid(reason="本数が0以上の整数ではありません")
    total = sum(solution.values())
    if total > MAX_TOTAL_UNITS:
        return Invalid(reason=f"合計 {total} 本が上限の {MAX_TOTAL_UNITS} 本を超えています")

    return Score(
        value=sum(profit[shelf] * units for shelf, units in solution.items()),
        row_count=len(solution),
    )


if __name__ == "__main__":
    run(score)
```

書くときに守ること。

- **同じ入力には同じ結果を返す。** 乱数、現在の時刻、ネットワークを使わない。
- **Runの出力を信用しない。** ファイルの欠落、型、範囲、キーの重複と不足を確かめる。評価対象の一部だけを出力したRunが、高いスコアにならないようにする。
- **条件に反する出力は、例外ではなく `Invalid` で返す。** 例外で落ちたRunは `invalid` になるが、理由が「終了コード1」としか残らない。
- **`reason` と標準出力に、正解の値を書かない。** これらは、コーディングエージェントが読み、AlphaEvolveの探索では次の候補の生成にも使われる。「棚 b の粗利は300」のような、正解の内容がわかる文を書かない。件数、上限、どの条件に反したかだけを書く。
- **指標は1つにする。** 複数の観点を見たいときは、合成の方法を決めて1つの `value` にし、内訳は `fold_values` に入れる。
- **小さいほどよいか、大きいほどよいかは、Protocolの `metric.direction` で示す。** 関数の中で符号を反転しない。
- **標準ライブラリ以外を使う場合は、それを入れたコンテナイメージを用意する。** 部品とスクリプトは、Python 3.13以降で動く。

## 正解を見ずに書いて、試す

評価用の正解のファイルは、採点スクリプトを書くときにも開かない。

- 正解のファイルの列名と意味は、持ち主の説明か、データの出所の記録（`--source-file` の内容、テーブルの定義）から得る。わからなければ、持ち主に確認する。
- 動作の確認には、同じ列を持つ小さなデータを自分で作って使う。

採点の関数は、`mlh` を通さずに呼べる。登録の前に、小さな例を入れたディレクトリを渡して、次の3つを確かめる。

```python
from pathlib import Path

from mlh_scoring import Invalid, Score, ScoringInputs
from score import score

result = score(ScoringInputs(artifacts_dir=Path("試験用の出力"), labels_dir=Path("試験用の正解")))
assert result == Score(value=2700.0, row_count=3)
```

1. 手で計算できる小さな例で、`Score` の `value` が期待どおりになる。
2. 条件に反する出力（制約違反、キーの不足、型の誤り）が、`Invalid` と理由になる。
3. よい出力のほうが、`metric.direction` の向きでよいスコアになる。

確認は、テストのファイル（`test_score.py` など、`test_` で始まる名前）として、採点スクリプトと同じディレクトリに残してcommitする。`mlh` は、テストのファイルを採点スクリプトの固定に含めないので、テストを足したり直したりしても、評価条件は変わらない。

`__pycache__/` はcommitしない。リポジトリの `.gitignore` に入っていなければ、加える。

## Protocolへ登録する

採点スクリプトは、ML Projectのリポジトリに置いてcommitする。Evaluation Protocolの定義に、次のように書く。

```yaml
id: allocation-01
population: 棚ごとの本数の割り当て
split: なし
feature_cutoff: 棚ごとの粗利は候補コードへ渡さない
labels:
  dataset_id: profit-01              # 評価用の正解のDatasetSnapshot
scoring_script:
  path: scoring                      # スクリプトのディレクトリ（この定義ファイルからの相対パス）
  command: ["python", "score.py"]
  image: python:3.14-slim            # 省略すると、このマシンのプロセスとして実行する
required_artifacts: [solution.json]  # 採点に必要な、Runの出力のファイル
metric:
  name: total_profit
  direction: maximize
```

- `image` を指定すると、スクリプトはネットワークへ接続できないコンテナの中で動く。
- `mlh protocol register <定義ファイル>` は、スクリプトと `mlh_scoring.py` の内容を複製して固定する。登録後にスクリプトを書き換えても、登録済みのProtocolの採点は変わらない。
- 登録したら、ベースラインのRunを1つ実行し、検証済みになることと、スコアが妥当な範囲にあることを確かめる。`invalid` になった場合は、`mlh run status <Run ID>` の理由と、Attemptの `scoring/log.txt` を読む。

採点スクリプトを直したいときは、評価条件を変えることになる。新しいIDのProtocolとして登録し、ベースラインを新しいProtocolで評価し直す。古いProtocolのスコアと並べて優劣を述べない。

## Python以外で書く場合

`mlh_scoring.py` を使わずに、次の取り決めに従う。`mlh` は、Runの出力の場所を `MLH_ARTIFACTS_DIR`、正解の場所を `MLH_LABELS_DIR`、結果を書くファイルを `MLH_SCORE_FILE` という環境変数で渡す。スクリプトは、結果のファイルに `{"value": 2700.0}`（`fold_values` と `row_count` を加えられる）か `{"valid": false, "reason": "..."}` をJSONで書き、終了コード0で終わる。

