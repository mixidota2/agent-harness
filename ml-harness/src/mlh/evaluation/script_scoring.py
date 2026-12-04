"""採点スクリプトが出力した結果の検証。"""

import math
from collections.abc import Mapping
from typing import Any

from mlh.evaluation.tabular_scoring import UnverifiableArtifactError
from mlh.models.evaluation import Score


def parse_score_document(document: Any) -> Score:
    """採点スクリプトの出力を、検証済みスコアとして読む。

    `{"valid": false, "reason": "..."}` は、Runの出力が評価の条件（制約など）を満たさない
    ことを表し、その理由を添えて採点できないものとして扱う。
    """
    if not isinstance(document, Mapping):
        raise UnverifiableArtifactError("採点スクリプトの出力がマッピングではありません")
    if document.get("valid") is False:
        reason = document.get("reason") or "理由は示されていません"
        raise UnverifiableArtifactError(
            f"採点スクリプトが、Runの出力を無効と判定しました: {reason}"
        )
    value = _number(document.get("value"), "value")
    fold_values = document.get("fold_values") or {}
    if not isinstance(fold_values, Mapping):
        raise UnverifiableArtifactError("採点スクリプトの fold_values がマッピングではありません")
    row_count = document.get("row_count", 0)
    if isinstance(row_count, bool) or not isinstance(row_count, int) or row_count < 0:
        raise UnverifiableArtifactError("採点スクリプトの row_count が0以上の整数ではありません")
    return Score(
        value=value,
        fold_values={
            str(fold): _number(item, f"fold_values.{fold}") for fold, item in fold_values.items()
        },
        row_count=row_count,
    )


def _number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise UnverifiableArtifactError(f"採点スクリプトの {name} が有限の数値ではありません")
    return float(value)

