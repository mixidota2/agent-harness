# Approachと研究ブランチの使い分け

## 新しいApproachにする場合

次のいずれかが変わるときは、新しいApproachにする。

- 学習アルゴリズムの体系が変わる（例：LightGBMからTransformerへ）。
- 学習・推論の主要な段階が変わる（例：単一の予測モデルから二段階の予測へ）。
- 学習問題を構成する方式が本質的に変わる（例：売上の回帰とは別に、潜在需要を推定する段階を加える）。

次の場合は、同じApproachの中で進める。

- 新しい特徴量や新しいLossを実装する → 同じApproachの新しいCandidate。
- 設定の値や、探索する設定項目の数を変える → 同じCandidateの新しいRun。

## worktreeを作る

```sh
mlh approach create <Approach ID> --description <説明> --worktree
```

このコマンドは、mainから研究ブランチ `approach/<Approach ID>` を作り、worktreeの場所を表示する。そのworktreeの中でコードを書き、commitし、`mlh candidate capture` と `mlh run submit` を実行する。worktreeの中で実行した `mlh` は、同じML ProjectのRegistryを使う。

- mainの作業ツリーで実験のコードを書かない。mainには、採用して整理したコードだけを入れる。
- 既にあるApproachの研究を続けるときは、そのApproachのworktreeで作業する。場所は `git worktree list` で確かめる。
- 同じApproachの中で、互いに競合するコード変更を並行して進めたいときだけ、`mlh branch create <Approach ID> <名前>` で分岐を作る。設定を変えるだけの実験や、順に積み上げられる変更には、worktreeを増やさない。

## 複数のApproachを並行して進める

- あるApproachのRunを採用しても、他のApproachの研究を止める必要はない。
- 異なるApproachのRunも、同じEvaluation Protocolで評価していれば `mlh compare` で比較できる。
- 研究を終えたworktreeとbranchを削除しても、保存済みのCandidateと、Runの結果は残る。

