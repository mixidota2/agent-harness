# 実験の進め方

## CandidateとRunを使い分ける

| 変えるもの | 記録のしかた |
| --- | --- |
| 既存の設定項目の値（学習率、木の深さ、Lossの選択、特徴量の有効・無効など）、seed | 同じCandidateの新しいRun。`mlh run submit <Run Spec> --set KEY=VALUE` |
| 学習データ | 新しいDatasetSnapshotを登録し、`train_dataset_id` を変えた新しいRun |
| コード（新しい特徴量の処理、新しいLossの実装、設定項目の追加など） | `mlh candidate capture` で新しいCandidateを保存し、そのCandidateでRunを実行する |

- 設定項目とデフォルト値は、実装の中のファイルに書き、`mlh candidate capture --defaults-file` で指定する。`mlh` は、Candidateが宣言していない設定項目を持つRunを拒否する。新しい設定項目が必要なら、コードを変えて新しいCandidateにする。
- 設定を試すためにコードの中の値を書き換えない。書き換えると、設定だけの違いが別のCandidateとして記録され、比較が難しくなる。
- `mlh candidate capture` は、保存時のbranchとcommitを記録する。コードを変えたら、commitしてから保存する。

## 1回の実験で確かめる仮説を1つにする

実験の前に、「何を変えると、なぜ、スコアがどちらへ動くと考えるか」を1文で書く。新しいApproachを丸ごと比較する実験もよいが、複数の変更を含む場合は個々の変更の効果まで分かったと主張しない。効果を切り分ける実験は、比較結果を見てから計画する。

実験の後に、検証済みスコアをベースラインと比べ、仮説が支持されたかを判断する。

```sh
mlh compare --protocol <Protocol ID>
mlh run status <Run ID>
```

- スコアの差が小さいときは、seedを変えたRunか、`mlh run submit --replicate` による再評価で、ばらつきを確かめる。1回の差だけで結論を出さない。
- 候補コードが `metrics.json` に出力した値は参考値である。`mlh` の検証済みスコアと食い違うときは、検証済みスコアを使い、食い違いの原因を調べる。

## 検証済みにならなかったRunを扱う

`mlh run submit` は、Runが `verified` にならなかった場合に終了コード3を返す。`mlh run status <Run ID>` で理由とログの場所を確かめる。

| 状態 | 意味 | 対応 |
| --- | --- | --- |
| `failed` | ジョブが失敗、タイムアウト、または中止された | 一時的な障害なら `mlh run retry <Run ID>`。コードの誤りなら、直して新しいCandidateを保存し、新しいRunを実行する |
| `invalid` | ジョブは成功したが、予測の欠落やキーの不一致で採点できなかった | 再試行できない。コードを直して新しいCandidateで実行する |
| `unknown` | 実行先の状態を確認できない | `mlh run sync <Run ID>` で照合する。ジョブが動いていないことを確かめた場合だけ、`mlh run retry <Run ID> --declare-lost` で打ち切って再試行する |

失敗したRunは、Registryに残したままにする。採点できるようにするためにEvaluation Protocolや正解ラベルを変えない。

## 実験の結果を残す

- Runごとの数値と失敗の理由は、Registryに記録済みである。`tk` へ書き写さない。
- 仮説と、それが支持されたか否定されたか、根拠にしたRunのIDを、`tk` に記録する。効果がなかった実験も、同じ試行を繰り返さないために記録する。
- 記録したら [exploration.md](exploration.md) の振り返り地点かを確認し、探索候補と次の実験を更新する。1件の結果を書いただけで、依頼された改善ループを終了しない。

