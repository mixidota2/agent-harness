"""Evaluation Protocolの記述の検証と、比較条件を表すdigestの計算。"""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict
from typing import Any

from mlh.evaluation.tabular_scoring import EVALUATOR_VERSION, SUPPORTED_METRICS
from mlh.models.errors import MlhError
from mlh.models.evaluation import (
    EvaluationProtocol,
    LabelSource,
    MetricDefinition,
    MetricDirection,
    PredictionArtifact,
    ProtocolRole,
    ScoringScript,
)


class InvalidProtocolError(MlhError):
    pass


def label_dataset_id(definition: Mapping[str, Any]) -> str:
    return _required_str(_section(definition, "labels"), "labels.dataset_id", "dataset_id")


CUSTOM_EVALUATOR_VERSION = "scoring-script"
DEFAULT_SCORING_TIMEOUT_SECONDS = 600


def scoring_script_path(definition: Mapping[str, Any]) -> str | None:
    """採点スクリプトを使うProtocolなら、スクリプトの場所の記述を返す。"""
    if "scoring_script" not in definition:
        return None
    return _required_str(_section(definition, "scoring_script"), "scoring_script.path", "path")


def build_protocol(
    definition: Mapping[str, Any],
    label_snapshot_digest: str,
    scoring_code_digest: str | None = None,
) -> EvaluationProtocol:
    """記述と正解ラベルのSnapshotから、Protocolを作る。

    scoring_code_digestは、記述がscoring_scriptを持つ場合に、固定したスクリプトの内容を渡す。
    """
    labels = _section(definition, "labels")
    metric = _section(definition, "metric")
    metric_name = _required_str(metric, "metric.name", "name")
    try:
        direction = MetricDirection(metric.get("direction"))
    except ValueError as error:
        raise InvalidProtocolError(
            "metric.direction は minimize か maximize で指定してください"
        ) from error
    try:
        role = ProtocolRole(definition.get("role", ProtocolRole.VALIDATION.value))
    except ValueError as error:
        raise InvalidProtocolError("role は validation か holdout で指定してください") from error

    conditions: dict[str, Any] = {
        "population": _required_str(definition, "population"),
        "split": _required_str(definition, "split"),
        "feature_cutoff": _required_str(definition, "feature_cutoff"),
        "metric": MetricDefinition(name=metric_name, direction=direction),
        "label_snapshot_digest": label_snapshot_digest,
    }
    dataset_id = _required_str(labels, "labels.dataset_id", "dataset_id")
    if "scoring_script" in definition:
        if scoring_code_digest is None:
            raise InvalidProtocolError("採点スクリプトの内容が固定されていません")
        conditions |= _scoring_script_conditions(definition, dataset_id, scoring_code_digest)
    else:
        conditions |= _table_conditions(definition, labels, dataset_id, metric_name)

    # 用途を足す前に登録されたProtocolと同じdigestになるよう、最終確認用のときだけ条件に含める。
    digest_conditions = (
        {**conditions, "role": role.value} if role == ProtocolRole.HOLDOUT else conditions
    )
    return EvaluationProtocol(
        id=_required_str(definition, "id"),
        description=str(definition.get("description", "")),
        digest=_conditions_digest(digest_conditions),
        role=role,
        **conditions,
    )


def _table_conditions(
    definition: Mapping[str, Any], labels: Mapping[str, Any], dataset_id: str, metric_name: str
) -> dict[str, Any]:
    """予測の表を正解ラベルの表と突き合わせて採点するProtocolの条件。"""
    predictions = _section(definition, "predictions")
    key_columns = labels.get("key_columns")
    if (
        not isinstance(key_columns, list)
        or not key_columns
        or not all(isinstance(column, str) for column in key_columns)
    ):
        raise InvalidProtocolError("labels.key_columns は列名のリストで指定してください")
    fold_column = labels.get("fold_column")
    if fold_column is not None and not isinstance(fold_column, str):
        raise InvalidProtocolError("labels.fold_column は列名で指定してください")
    if metric_name not in SUPPORTED_METRICS:
        raise InvalidProtocolError(
            f"評価指標 {metric_name} は未対応です。対応: {', '.join(sorted(SUPPORTED_METRICS))}。"
            "それ以外の採点は、scoring_script で採点スクリプトを指定してください"
        )
    return {
        "labels": LabelSource(
            dataset_id=dataset_id,
            file=_required_str(labels, "labels.file", "file"),
            key_columns=tuple(key_columns),
            label_column=_required_str(labels, "labels.label_column", "label_column"),
            fold_column=fold_column,
        ),
        "predictions": PredictionArtifact(
            file=_required_str(predictions, "predictions.file", "file"),
            prediction_column=_required_str(
                predictions, "predictions.prediction_column", "prediction_column"
            ),
        ),
        "evaluator_version": EVALUATOR_VERSION,
    }


def _scoring_script_conditions(
    definition: Mapping[str, Any], dataset_id: str, code_digest: str
) -> dict[str, Any]:
    """採点スクリプトで採点するProtocolの条件。"""
    script = _section(definition, "scoring_script")
    command = script.get("command")
    if (
        not isinstance(command, list)
        or not command
        or not all(isinstance(part, str) for part in command)
    ):
        raise InvalidProtocolError("scoring_script.command は文字列のリストで指定してください")
    timeout = script.get("timeout_seconds", DEFAULT_SCORING_TIMEOUT_SECONDS)
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
        raise InvalidProtocolError("scoring_script.timeout_seconds は正の整数で指定してください")
    image = script.get("image")
    if image is not None and (not isinstance(image, str) or not image):
        raise InvalidProtocolError(
            "scoring_script.image はコンテナイメージの名前で指定してください"
        )
    artifacts = definition.get("required_artifacts")
    if (
        not isinstance(artifacts, list)
        or not artifacts
        or not all(isinstance(name, str) and name for name in artifacts)
    ):
        raise InvalidProtocolError(
            "required_artifacts に、採点に必要なRunの出力のファイル名を1つ以上指定してください"
        )
    return {
        "labels": LabelSource(
            dataset_id=dataset_id, file=None, key_columns=(), label_column=None, fold_column=None
        ),
        "predictions": None,
        "evaluator_version": CUSTOM_EVALUATOR_VERSION,
        "scoring_script": ScoringScript(
            code_digest=code_digest, command=tuple(command), image=image, timeout_seconds=timeout
        ),
        "required_artifacts": tuple(artifacts),
    }


def _conditions_digest(conditions: Mapping[str, Any]) -> str:
    plain = {
        key: asdict(value) if hasattr(value, "__dataclass_fields__") else value
        for key, value in conditions.items()
    }
    canonical = json.dumps(plain, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def _section(definition: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    section = definition.get(name)
    if not isinstance(section, Mapping):
        raise InvalidProtocolError(f"{name} を指定してください")
    return section


def _required_str(body: Mapping[str, Any], label: str, key: str | None = None) -> str:
    value = body.get(key or label)
    if not isinstance(value, str) or not value:
        raise InvalidProtocolError(f"{label} を指定してください")
    return value

