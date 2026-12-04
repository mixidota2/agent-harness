"""採点スクリプトの入出力の型と、mlhとの受け渡し。

このファイルは、`mlh protocol register` が採点スクリプトと一緒に固定する。
標準ライブラリだけを使い、Python 3.13以降で動く。

採点スクリプトは、`ScoringInputs` を受け取って `Score` か `Invalid` を返す関数を書き、
`run` に渡す。

    from mlh_scoring import Invalid, Score, ScoringInputs, run

    def score(inputs: ScoringInputs) -> Score | Invalid:
        ...

    if __name__ == "__main__":
        run(score)
"""

import json
import math
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

__all__ = ["Invalid", "Score", "ScoringFunction", "ScoringInputs", "run"]

_ARTIFACTS_VARIABLE = "MLH_ARTIFACTS_DIR"
_LABELS_VARIABLE = "MLH_LABELS_DIR"
_SCORE_FILE_VARIABLE = "MLH_SCORE_FILE"


@dataclass(frozen=True)
class ScoringInputs:
    """採点の入力。

    artifacts_dirは、Runが出力したファイルのディレクトリ。
    labels_dirは、評価用の正解のDatasetSnapshotのディレクトリ。どちらも読み取りだけに使う。
    """

    artifacts_dir: Path
    labels_dir: Path


@dataclass(frozen=True)
class Score:
    """採点できたRunのスコア。

    valueは、Evaluation Protocolの指標の値。大きいほどよいか小さいほどよいかは、Protocolの
    `metric.direction` が決める。ここでは符号を反転しない。
    fold_valuesは、分割ごとの値。row_countは、評価した件数。
    """

    value: float
    fold_values: Mapping[str, float] = field(default_factory=dict)
    row_count: int = 0


@dataclass(frozen=True)
class Invalid:
    """Runの出力が評価の条件を満たさず、採点できないことを表す。

    reasonは、どの条件に反したかの説明。コーディングエージェントや探索サービスが読むため、
    正解の内容がわかる文を書かない。
    """

    reason: str


class ScoringFunction(Protocol):
    """採点の関数の形。同じ入力には、同じ結果を返す。"""

    def __call__(self, inputs: ScoringInputs) -> Score | Invalid: ...


def run(score: ScoringFunction) -> None:
    """mlhが渡した入力で採点の関数を呼び、結果をmlhへ返す。

    関数が `Score` と `Invalid` 以外を返した場合と、値が有限の数値でない場合は、
    何が違うかを示して終了コード1で終わる。
    """
    missing = [
        name
        for name in (_ARTIFACTS_VARIABLE, _LABELS_VARIABLE, _SCORE_FILE_VARIABLE)
        if name not in os.environ
    ]
    if missing:
        sys.exit(
            f"環境変数 {', '.join(missing)} がありません。run() は、mlhが採点スクリプトを"
            "実行するときに使います。手元で試すときは、採点の関数に ScoringInputs を渡して"
            "直接呼んでください"
        )
    inputs = ScoringInputs(
        artifacts_dir=Path(os.environ[_ARTIFACTS_VARIABLE]),
        labels_dir=Path(os.environ[_LABELS_VARIABLE]),
    )
    document = _to_document(score(inputs))
    Path(os.environ[_SCORE_FILE_VARIABLE]).write_text(json.dumps(document, ensure_ascii=False))


def _to_document(result: object) -> dict:
    if isinstance(result, Invalid):
        if not isinstance(result.reason, str) or not result.reason:
            sys.exit("Invalid の reason に、採点できない理由を文字列で指定してください")
        return {"valid": False, "reason": result.reason}
    if not isinstance(result, Score):
        sys.exit(
            f"採点の関数は Score か Invalid を返してください（返された型: {type(result).__name__}）"
        )
    fold_values = {str(fold): value for fold, value in result.fold_values.items()}
    for name, value in [("value", result.value), *fold_values.items()]:
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            sys.exit(f"Score の {name} が有限の数値ではありません: {value!r}")
    if (
        isinstance(result.row_count, bool)
        or not isinstance(result.row_count, int)
        or result.row_count < 0
    ):
        sys.exit(f"Score の row_count が0以上の整数ではありません: {result.row_count!r}")
    return {
        "value": float(result.value),
        "fold_values": {fold: float(value) for fold, value in fold_values.items()},
        "row_count": result.row_count,
    }

