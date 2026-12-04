# ML Research Harness (`mlh`)

コーディングエージェントと進める機械学習研究で、**どのコード・データ・評価条件から得たスコアなのか**を記録するCLIです。エージェントが仮説と実装を担当し、`mlh` が条件の保存・実行・採点・比較を担当します。

## できること

- データと実装を固定し、内容のダイジェストとともに保存する。
- 評価条件を固定し、同じ条件で検証した結果だけを比較する。
- ローカルDocker／Vertex AIで実行し、失敗・再試行を記録する。
- 研究ブランチ、採用した結果、統合後の再評価を関連付ける。
- 研究レポートと次セッション向けの引き継ぎ情報を出力する。
- 必要に応じてBigQuery、GCSバックアップ、AlphaEvolveを利用する。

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

1. 学習データと評価用の正解をそれぞれDatasetSnapshotとして登録する。
2. 対象・分割・正解・評価指標をEvaluation Protocolとして登録する。
3. 実装をCandidateとして保存し、設定・seed・データ・Protocolを指定したRunを投入する。
4. 検証できたRunを比較し、有望な結果を採用する。mainへの統合時は整理後のコードを再評価する。

具体的な設定とコマンドはCLIの `--help` と [ML Research Skill](skills/ml-research/SKILL.md) を参照してください。エージェントには「このプロジェクトで評価条件を固定してベースラインを作って」と依頼できます。

| コマンド | 用途 |
| --- | --- |
| `mlh dataset register / query / restore` | データの保存・取得・復元 |
| `mlh protocol register` | 評価条件の固定 |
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
