"""予測キーと予測値の表を、正解ラベルの表と突き合わせて採点するEvaluator。"""

import math
from collections.abc import Callable, Iterable, Mapping, Sequence

from mlh.models.errors import MlhError
from mlh.models.evaluation import EvaluationProtocol, Score

# 採点の計算結果が変わる変更を加えたら更新する。登録済みProtocolは旧バージョンに固定される。
EVALUATOR_VERSION = "tabular-1"

_Pairs = Sequence[tuple[float, float]]


class UnverifiableArtifactError(MlhError):
    """予測Artifactの内容が評価条件を満たさず、検証済みスコアを計算できない。"""


def _wmape(pairs: _Pairs) -> float:
    denominator = sum(abs(actual) for actual, _ in pairs)
    if denominator == 0:
        raise UnverifiableArtifactError("正解ラベルの絶対値の合計が0で、WMAPEを計算できません")
    return sum(abs(actual - predicted) for actual, predicted in pairs) / denominator


def _mae(pairs: _Pairs) -> float:
    return sum(abs(actual - predicted) for actual, predicted in pairs) / len(pairs)


def _rmse(pairs: _Pairs) -> float:
    return math.sqrt(sum((actual - predicted) ** 2 for actual, predicted in pairs) / len(pairs))


SUPPORTED_METRICS: Mapping[str, Callable[[_Pairs], float]] = {
    "wmape": _wmape,
    "mae": _mae,
    "rmse": _rmse,
}


def score_predictions(
    protocol: EvaluationProtocol,
    label_rows: Iterable[Mapping[str, str]],
    prediction_rows: Iterable[Mapping[str, str]],
) -> Score:
    """予測キーの集合が正解ラベルと完全に一致する場合だけ、指標値を返す。"""
    labels = protocol.labels
    if protocol.predictions is None or labels.label_column is None:
        raise UnverifiableArtifactError(
            f"EvaluationProtocol {protocol.id} は、予測の表で採点するProtocolではありません"
        )
    prediction_column, label_column = protocol.predictions.prediction_column, labels.label_column
    actuals: dict[tuple[str, ...], tuple[float, str | None]] = {}
    for row in label_rows:
        key = _key(row, labels.key_columns, "正解ラベル")
        if key in actuals:
            raise UnverifiableArtifactError(f"正解ラベルのキーが重複しています: {key}")
        fold = _cell(row, labels.fold_column, "正解ラベル") if labels.fold_column else None
        actuals[key] = (_number(_cell(row, label_column, "正解ラベル"), "正解ラベル"), fold)
    if not actuals:
        raise UnverifiableArtifactError("正解ラベルが0行です")

    predictions: dict[tuple[str, ...], float] = {}
    for row in prediction_rows:
        key = _key(row, labels.key_columns, "予測")
        if key in predictions:
            raise UnverifiableArtifactError(f"予測のキーが重複しています: {key}")
        predictions[key] = _number(_cell(row, prediction_column, "予測"), "予測")

    missing = actuals.keys() - predictions.keys()
    extra = predictions.keys() - actuals.keys()
    if missing or extra:
        raise UnverifiableArtifactError(
            f"予測キーが評価対象と一致しません（不足 {len(missing)} 件、余分 {len(extra)} 件）"
        )

    metric = SUPPORTED_METRICS[protocol.metric.name]
    pairs = [(actual, predictions[key]) for key, (actual, _) in actuals.items()]
    by_fold: dict[str, list[tuple[float, float]]] = {}
    for key, (actual, fold) in actuals.items():
        if fold is not None:
            by_fold.setdefault(fold, []).append((actual, predictions[key]))
    return Score(
        value=metric(pairs),
        fold_values={fold: metric(by_fold[fold]) for fold in sorted(by_fold)},
        row_count=len(pairs),
    )


def _key(row: Mapping[str, str], columns: Sequence[str], table: str) -> tuple[str, ...]:
    return tuple(_cell(row, column, table) for column in columns)


def _cell(row: Mapping[str, str], column: str, table: str) -> str:
    value = row.get(column)
    if value is None:
        raise UnverifiableArtifactError(f"{table}の表に列 {column} がありません")
    return value


def _number(text: str, table: str) -> float:
    try:
        value = float(text)
    except ValueError as error:
        raise UnverifiableArtifactError(f"{table}の値を数値として読めません: {text!r}") from error
    if not math.isfinite(value):
        raise UnverifiableArtifactError(f"{table}の値が有限の数値ではありません: {text!r}")
    return value

