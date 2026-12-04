"""Evaluation Protocolと評価結果のデータ構造。"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class ProtocolRole(StrEnum):
    """VALIDATIONはモデルや設定を選ぶための評価、HOLDOUTは選び終えたものを確かめる評価。"""

    VALIDATION = "validation"
    HOLDOUT = "holdout"


class MetricDirection(StrEnum):
    MINIMIZE = "minimize"
    MAXIMIZE = "maximize"


@dataclass(frozen=True)
class LabelSource:
    """正解ラベルの所在。dataset_idはEVALUATION_LABELSのDatasetSnapshotを指す。

    file・key_columns・label_columnは、予測の表を突き合わせて採点する場合に使う。
    採点スクリプトで採点する場合は、スクリプトがDatasetSnapshotのファイルを直接読む。
    """

    dataset_id: str
    file: str | None
    key_columns: tuple[str, ...]
    label_column: str | None
    fold_column: str | None


@dataclass(frozen=True)
class ScoringScript:
    """ML Projectの持ち主が用意した採点スクリプト。

    code_digestは、Protocolの登録時に固定したスクリプトの内容。
    imageを指定すると、ネットワークへ接続できないコンテナの中で実行する。
    """

    code_digest: str
    command: tuple[str, ...]
    image: str | None
    timeout_seconds: int


@dataclass(frozen=True)
class PredictionArtifact:
    """ML Projectが出力先へ生成する、評価に必要なArtifact。"""

    file: str
    prediction_column: str


@dataclass(frozen=True)
class MetricDefinition:
    name: str
    direction: MetricDirection


@dataclass(frozen=True)
class EvaluationProtocol:
    """モデル同士を比較する際の共通条件。

    digestは比較条件（id・description以外の全項目）から計算する。
    digestが異なるProtocolで得たスコアは比較できない。

    scoring_scriptがNoneのときは、predictionsの表を正解ラベルの表と突き合わせて採点する。
    scoring_scriptがあるときは、required_artifactsがそろったRunの出力をスクリプトで採点する。
    """

    id: str
    description: str
    population: str
    split: str
    feature_cutoff: str
    labels: LabelSource
    predictions: PredictionArtifact | None
    metric: MetricDefinition
    label_snapshot_digest: str
    evaluator_version: str
    digest: str
    role: ProtocolRole = ProtocolRole.VALIDATION
    scoring_script: ScoringScript | None = None
    required_artifacts: tuple[str, ...] = ()


@dataclass(frozen=True)
class Score:
    """Evaluatorが予測と正解から計算した指標値。"""

    value: float
    fold_values: Mapping[str, float]
    row_count: int


@dataclass(frozen=True)
class VerifiedResult:
    """Runの検証済みスコア。reported_metricsは候補コードが出力した参考値である。"""

    run_id: str
    attempt_id: str
    evaluation_protocol_id: str
    metric_name: str
    value: float
    fold_values: Mapping[str, float]
    row_count: int
    evaluator_version: str
    reported_metrics: Mapping[str, Any]
    evaluated_at: str

