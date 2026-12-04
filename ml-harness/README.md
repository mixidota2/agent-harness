# ML Research Harness (`mlh`)

**コーディングエージェントが複数の異なるアプローチを探索し、実装・実験・評価・改善を繰り返すための、autoresearch系のMLハーネスです。** 単一モデルのパラメータ調整に加え、異なるモデルや問題の解き方を試し、共通の評価条件で精度を比べながら有望な解法を育てます。

ML Research Skill がエージェントの研究手順を示し、`mlh` CLI が実験の実行・採点・比較と研究ブランチの管理を担います。探索ループを回す主体はコーディングエージェントです。CLIをインストールするだけで探索が常駐・自走するわけではありません。

## 研究ループ

1. **評価の基準を決める。** データ・評価指標・評価条件を固定し、比較の出発点となるベースラインを作る。
2. **異なるアプローチを試す。** モデルの種類や学習・推論の構成が異なる解法を、Approachごとの研究ブランチとworktreeで開発する。
3. **実験して精度を比較する。** 実装をCandidate、設定・seed・データを組み合わせた評価をRunとして実行し、検証済みスコアで比較する。
4. **結果から次の実験を決める。** 有望なApproachの特徴量・実装・設定を改善するか、別のApproachを試すかをエージェントが判断し、実験を繰り返す。一つのRunを採用しても、別のApproachの探索は続けられる。
5. **成果を取り込む。** 有望なRunを採用し、mainへ統合する際はコードを整理して再評価する。予算や依頼された終了条件に応じて探索を区切り、次に試す仮説を引き継ぐ。

このループを支えるため、コード・データ・評価結果を対応付けて保存し、評価条件の混在や同じ実験の重複起動を防ぎます。実行先はローカルDocker／Vertex AI。BigQueryからのデータ取得やAlphaEvolveによる探索も必要に応じて利用できます。

## 導入

macOS・Linux・WSL、Python 3.13以上、[uv](https://docs.astral.sh/uv/) が必要です。Unixのファイルロックを使うため、Windows単体には対応していません。この公開リポジトリのルートで実行します。

```sh
uv tool install ./ml-harness
# 利用するクラウド機能だけ追加する
uv tool install './ml-harness[bigquery,vertex,alphaevolve]'
mlh --help
```

ローカルコンテナ実行にはDocker、Google Cloud機能には各サービスの権限とADC認証が必要です。資格情報やプロジェクトIDは利用者の環境で設定してください。

`skills/ml-research/` にエージェント向けの手順があります。リポジトリルートのインストーラーで導入できます。

```sh
node scripts/install.mjs --home "$HOME" --ml-skill
# 表示したリンク先を確認してから適用
node scripts/install.mjs --home "$HOME" --ml-skill --apply
```

## 使い始める

モデルのコードを持つ別のプロジェクトで実行します。

```sh
cd /path/to/model-project
mlh init
mlh dataset --help
mlh protocol --help
mlh candidate --help
mlh run --help
```

ML Research Skillを導入したエージェントに、目的・評価指標・利用できるデータ・実験予算・終了条件を渡します。例えば、次のように依頼します。

> この予測モデルの精度を改善して。評価条件を固定してベースラインを作り、異なるアプローチを複数試して比較し、有望なものを改善する実験ループを回して。実験は最大10回で区切り、結果と次の仮説を報告して。

具体的な設定とコマンドはCLIの `--help` と [ML Research Skill](skills/ml-research/SKILL.md) を参照してください。探索方針や終了条件はエージェントへの指示として与えます。費用・データアクセスの上限は `mlh.yaml` でも設定します。

| コマンド | 用途 |
| --- | --- |
| `mlh dataset register / query / restore` | データの保存・取得・復元 |
| `mlh protocol register` | 評価条件の固定 |
| `mlh approach create --worktree` / `mlh branch create` | 異なる解法の探索・研究ブランチの分離 |
| `mlh candidate capture` | 実装と設定の固定 |
| `mlh run submit / status / sync / retry` | 実行と状態管理 |
| `mlh compare` / `mlh accept` | 比較と採用 |
| `mlh promote prepare / reevaluate / complete` | main統合の準備・再評価・記録 |
| `mlh report` / `mlh context` | レポートと引き継ぎ |
| `mlh budget` / `mlh cleanup` / `mlh stop` | 使用量・保存物・実行中ジョブの管理 |

各コマンドは `mlh --project <directory> --json <command>` に対応します。クラウド実行先や使用量の上限はモデルプロジェクトの `mlh.yaml` で設定します。初期状態でクラウドへの書き込みを自動設定しません。

## 制約

- RegistryはローカルSQLiteです。GCSへの複製はバックアップ・マシン間引き継ぎ用で、複数マシンからの同時書き込みには対応しません。
- コンテナへの正解ラベルの露出を制限しますが、ホスト上のエージェントがファイルを直接読むことを防ぐ仕組みではありません。
- 組み込み採点はWMAPE・MAE・RMSEです。ほかの指標は固定した採点スクリプトを使います。
- Vertex AIの結果は `mlh run sync` で取り込みます。`mlh stop` だけではVertex AIジョブは止まらず、停止には `--all` が必要です。
- 採点スクリプトのコンテナイメージは指定名のまま利用します。内容の固定が必要な運用ではダイジェスト指定を検討してください。

実験データ・実行ログ・Registryはモデルプロジェクトの `.mlh/` に置かれます。公開用のリポジトリにこれらを追加しないでください。この配布物には開発用のテスト・サンプル・過去の実験結果を含めていません。
