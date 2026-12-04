# 実行先・費用・探索・記録の複製

## 実行先を選ぶ

Run Specの `execution.backend` で、ジョブの実行先を選ぶ。既にあるRun Specの実行先を、理由なく変えない。

| 実行先 | 使う場面 |
| --- | --- |
| `local` | このマシンのコンテナで足りる学習。まずこれで動作を確かめる |
| `vertex` | 時間のかかる学習、GPUを使う学習、マシンを止めている間に進めたい学習 |
| `local-process` | Dockerを使えない環境での動作確認だけ。正解ラベルを隔離しないため、採用の判断に使うRunには使わない |

- コマンドが使うライブラリは、`execution.image` のコンテナイメージに入れておく。`mlh` は、投入時にイメージの内容を特定して記録する。
- 候補コードの中で、BigQueryなど外部のデータを取得しない。学習データは、`mlh dataset query` か `mlh dataset register` でDatasetSnapshotにしてから、Run Specの `train_dataset_id` で渡す。
- Vertex AIでは、`mlh run submit <Run Spec> --no-wait` で投入し、あとで `mlh run sync` で結果を取り込める。複数のRunを続けて投入すると、並行して実行される。
- 作業を終える前に `mlh run sync` を実行し、実行中のRunが残っていれば、その旨と取り込み方を引き継ぎに書く。

## 作業を止めるとき

持ち主から作業を止めるよう言われたとき、または作業を切り上げるときは、`mlh stop` を実行する。

- `mlh stop` は、AlphaEvolveの探索と、このマシンで動いているジョブを止める。Vertex AIのジョブは動かしたままにする。
- Vertex AIのジョブも止めるよう言われた場合だけ、`mlh stop --all` を使う。
- 止めたあと、`mlh context` で残っている状態を確かめ、止めた探索（`mlh alphaevolve resume` で続けられる）、中止したRun（`mlh run retry` でやり直せる）、動かしたままのRun（`mlh run sync` で取り込める）を、引き継ぎに書く。
- プロセスを `kill` で止めない。記録が途中の状態で残る。

## 使用量の上限に当たったとき

`mlh` は、`mlh.yaml` の `budget` を超える投入を拒否する。`mlh budget` が、項目ごとの使用量と残りを表示する。

- 上限を書き換えない。残りで何を優先するかを決め、足りなければ持ち主に確認する。
- 残りが少ないときは、結果が見込めない設定の総当たりより、仮説に直結するRunを優先する。

## AlphaEvolveを使う場面

AlphaEvolveは、動作するプログラムと評価関数を前提に、コードの候補を進化的に探索する。次の条件がそろったときに、持ち主へ提案する。

- 検証済みのベースラインのRunがある。
- 改善したい処理が、1つのファイルの1つの範囲にまとまっている。
- 評価条件が固定されていて、1回の評価にかかる時間と費用が分かっている。

ベースラインがない段階の調査や実装、複数のファイルにまたがる設計の変更には使わない。

進め方は次のとおり。

1. 書き換えさせる範囲を `# EVOLVE-BLOCK-START` と `# EVOLVE-BLOCK-END` で1か所だけ囲み、新しいCandidateとして保存して、Runを検証済みにする。
2. 問題・目的・制約（関数の引数と戻り値、使ってよいライブラリ、してはいけないこと）を書いたファイルを用意する。正解ラベルの値や評価用データの内容は書かない。
3. 持ち主の指示を受けて、`mlh alphaevolve start` を実行する。評価するProgramの数は、少ない数から始める。
4. `mlh alphaevolve status` で結果を確かめる。有望なCandidateは、`mlh candidate export` で研究ブランチのworktreeへ書き出し、内容を読んで理解してからcommitし、通常のCandidateとして保存し直して再評価する。

探索の中のRunも、通常のRunと同じく `mlh compare` と `mlh accept` の対象になる。

## 記録の複製の警告が出たとき

`mlh.yaml` に `registry_backup` があると、`mlh` はRegistryをGCSへ複製する。コマンドの最後に「Registryを複製できませんでした」と出た場合は、別のマシンが先に記録を進めている。

- `--force` を付けた `mlh registry push` や `mlh registry pull` を、自分の判断で実行しない。どちらも、片方のマシンの記録を捨てる操作である。
- 警告の内容と、手元で進めたRunの一覧を持ち主に示し、どちらを残すかを確認する。

