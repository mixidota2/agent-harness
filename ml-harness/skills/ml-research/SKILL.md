---
name: ml-research
description: mlh（ML Research Harness）を使って機械学習モデルの研究開発を進める。`.mlh/` のあるML Projectで、データの調査、評価方法の設計、ベースラインの実装、改善実験、結果の比較、採用、mainへの統合、研究レポートの作成を行うときに使う。「このモデルを改善して」「ベースラインを作って実験して」「別の解法を試して」「実験結果をまとめて」「採用したモデルをmainに入れて」などの依頼で使う。mlh本体のコードの開発や、mlhを使わない単発の分析には使わない。
---

# mlhでML研究を進める

コーディングエージェントが研究上の判断とコードの変更を行い、`mlh` が実験の条件・評価結果・実行状態を記録する。この分担を守ると、どのコード・設定・データで得たスコアかを後から特定でき、同じ評価条件のスコアだけを比較できる。

`mlh` のコマンドは、ML Projectのディレクトリか、その中のworktreeで実行する。引数は `mlh <コマンド> --help` で確かめる。

## 守ること

次の5点は、作業の速さより優先する。破ると、スコアの比較と再現ができなくなる。

1. **評価条件を先に固定し、実験の途中で変えない。** 登録済みのEvaluation Protocol、評価用の正解ラベル、`mlh` のEvaluatorを書き換えない。評価の設計を変える必要が出たら、新しいIDでProtocolを登録し、ベースラインを新しいProtocolで評価し直す。新旧のProtocolのスコアを並べて優劣を述べない。
2. **評価用の正解ラベルを学習や特徴量作成に使わない。** `.mlh/datasets/` の `evaluation_labels` のデータと、その元になったファイルを、候補コードからも自分の調査からも開かない。
3. **判断には `mlh` の検証済みスコアを使う。** 候補コードが自分で計算して出力した指標は参考値であり、採用や比較の根拠にしない。`mlh compare` と `mlh run status` の値を使う。
4. **コードの変更と設定の変更を区別して記録する。** 既存の設定項目の値を変えるだけなら、同じCandidateの新しいRunにする。コードを変えたら、`mlh candidate capture` で新しいCandidateを保存してからRunを実行する。
5. **失敗と方針変更を消さない。** 失敗したRun、採点できなかったRun、効果のなかった実験を、Registryから消したり無かったことにしたりしない。方針を変えた理由は `tk` に記録する。

## 進め方

1. **状態を把握する。** 最初に `mlh context` を実行し、現在の評価条件、上位のRun、採用したRun、進行中の統合、直近の失敗、使用量と残りの予算、`tk` の記録を読む。`.mlh/` がなければ `mlh init` から始める。研究用の `tk` のタスクが関連付けられていなければ、タスクを作って `mlh tk link <タスクID>` で関連付ける。
2. **データを調査し、評価条件を固定する。** 学習データと正解ラベルを `mlh dataset register` で保存し、`mlh protocol register` で評価条件を登録する。手順と判断の基準は [research.md](references/research.md) を読む。予測の表の誤差では評価できない課題（順位、最適化など）では、採点スクリプトを書く。書き方は [scoring-script.md](references/scoring-script.md) を読む。評価条件が登録済みなら、この段階は飛ばす。
3. **ベースラインを作る。** 単純で確実に動く実装を最初のCandidateとして保存し、Runを1つ検証済みにする。以後の実験は、このRunとの比較で評価する。
4. **仮説を立てて実験する。** 1回の実験で確かめる仮説を1つに絞り、Runを実行して `mlh compare` で比較する。CandidateとRunの使い分け、失敗したRunの扱いは [experimentation.md](references/experimentation.md) を読む。
5. **解法を大きく変えるときは、研究ブランチを分ける。** 学習アルゴリズムの体系や、学習・推論の主要な段階を変えるときは、新しいApproachとworktreeを作る。mainの作業ツリーで実験のコードを書かない。判断の基準は [branching.md](references/branching.md) を読む。
6. **有望なRunを採用し、必要ならmainへ統合する。** `mlh accept` で理由を添えて採用する。mainへ入れるときは、実験ブランチをそのままmergeせず、統合用ブランチで整理して再評価する。手順は [promotion.md](references/promotion.md) を読む。
7. **記録して報告する。** 研究上の仮説・発見・判断を `tk` に記録し、`mlh report` で研究レポートを出力する。書き分けは [reporting.md](references/reporting.md) を読む。

## 持ち主に確認してから行うこと

次の操作は、費用・記録・本流のコードに影響するため、ML Projectの持ち主から指示を受けている場合にだけ行う。指示がなければ、必要な理由を添えて確認する。

- `mlh.yaml` の `budget`（使用量の上限）や `data_access`（データの取得範囲）を広げる。
- `mlh cleanup --apply` で、Runの出力やCandidateのコードを削除する。
- `mlh registry push --force` や `mlh registry pull --force` で、片方の記録を捨てる。
- mainへmergeする。Pull Requestを作る。
- `mlh alphaevolve start` で探索を始める。

`mlh` が上限を理由に投入を拒否した場合は、上限を書き換えず、`mlh budget` の出力と、残りで何を優先するかの案を持ち主に示す。

実行先（ローカルのコンテナ、Vertex AI）、AlphaEvolveの使いどころ、記録の複製の警告への対応は、[execution.md](references/execution.md) を読む。

## 記録先の使い分け

| 記録するもの | 記録先 |
| --- | --- |
| Runの条件、スコア、失敗の理由、採用、統合 | `mlh` のRegistry（コマンドの実行で記録される） |
| 研究上の仮説、発見、設計判断、方針を変えた理由、未解決の問い、次の実験 | `tk`（`tk log` と `tk record add`） |

Runを1つずつ `tk` のタスクにしない。`tk` には、次のセッションのエージェントが読み直す価値のある結論だけを残す。

## 完了の確認

報告の前に、次を確かめる。

- 報告に書くスコアが、`mlh compare` か `mlh run status` の出力と一致している。
- 比較しているRunが、同じEvaluation Protocolのものである。
- 採用したRunに理由が記録されている。
- 確かめた仮説と結果、効果のなかった実験、方針を変えた理由が `tk` に記録されている。
- 実行中または `unknown` のRunが残っていれば、`mlh run sync` で状態を取り込み、残った理由を報告に書いている。

