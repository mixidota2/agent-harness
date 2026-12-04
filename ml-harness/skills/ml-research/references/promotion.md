# 採用とmainへの統合

## 採用する

検証済みのRunのうち、有望なものを理由付きで採用する。

```sh
mlh accept <Run ID> --reason <理由>
```

- 理由には、何と比べて、どの指標がどれだけよかったかを書く（例：「ベースライン run-0001 よりWMAPEが0.02小さく、seedを変えた3回でも順位が変わらない」）。
- 採用の対象はRunである。Candidateだけでなく、設定と学習データも特定するためである。
- 複数のApproachのRunを、同時に採用してよい。
- 採用できるのは `verified` のRunだけである。

## mainへ統合する

実験ブランチには、試行のための分岐や使わなくなった処理が残る。実験ブランチをそのままmainへmergeせず、次の順に進める。

1. **統合用ブランチを作る。**

   ```sh
   mlh promote prepare <Promotion ID> --run <採用したRunのID>
   ```

   このコマンドは、mainから `promote/<Promotion ID>` を作り、worktreeの場所を表示する。

2. **必要な実装だけを持ち込み、整理する。** 採用したRunのCandidateのコードから、そのRunの設定で使う処理だけを統合用のworktreeへ移す。使わない分岐、暫定の処理、試行用の設定項目を除く。コードの構成は、ML Projectの決まりに従う。

3. **整理したコードを再評価する。** 統合用のworktreeでcommitし、新しいCandidateとして保存して、採用元と同じ設定・学習データ・Evaluation ProtocolでRunを実行する。

   ```sh
   mlh candidate capture <実装のディレクトリ> --approach <Approach ID> --defaults-file <設定項目のファイル>
   mlh run submit <Run Spec>
   mlh promote reevaluate <Promotion ID> --run <再評価したRunのID>
   ```

   再評価したRunのスコアを、採用元のRunと比べる。スコアが悪くなっていたら、整理の過程で動作が変わっている。原因を直してから先へ進む。

4. **mainへ統合し、commitを記録する。** 統合は、ML Projectの決まり（Pull Requestとレビューなど）に従って行う。`mlh` はmergeもPull Requestの作成も行わない。mainへ入ったあとで、次を実行する。

   ```sh
   mlh promote complete <Promotion ID> --merge-commit <commit> --pull-request <URL>
   ```

mainへの統合は、ML Projectの持ち主が関わる変更である。持ち主から統合の指示を受けていない場合は、再評価までを済ませ、統合してよいかを確認する。

