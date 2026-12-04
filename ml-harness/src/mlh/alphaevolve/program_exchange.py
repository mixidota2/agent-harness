"""AlphaEvolveのProgram・評価結果と、mlhのCandidate・スコアとの相互変換。"""

from collections.abc import Mapping, Sequence
from typing import Any

from mlh.models.errors import MlhError
from mlh.models.evaluation import MetricDefinition, MetricDirection
from mlh.models.search import AlphaEvolveConnection

EVOLVE_BLOCK_START = "# EVOLVE-BLOCK-START"
EVOLVE_BLOCK_END = "# EVOLVE-BLOCK-END"

# 評価できなかったProgramに付けるスコア。AlphaEvolveは大きいスコアをよいものとして扱う。
UNSCORED_PROGRAM_SCORE = -1e12

DEFAULT_SESSION_USER = "mlh"
DEFAULT_MODELS: tuple[Mapping[str, Any], ...] = ({"name": "gemini-3.5-flash", "weight": 1.0},)


class InvalidSeedProgramError(MlhError):
    pass


class InvalidAlphaEvolveSettingsError(MlhError):
    pass


def parse_connection(raw: Any) -> AlphaEvolveConnection:
    if not isinstance(raw, Mapping):
        raise InvalidAlphaEvolveSettingsError("alphaevolve はマッピングで記述してください")
    models = raw.get("models", list(DEFAULT_MODELS))
    if (
        not isinstance(models, list)
        or not models
        or not all(isinstance(model, Mapping) and "name" in model for model in models)
    ):
        raise InvalidAlphaEvolveSettingsError(
            "alphaevolve.models は name と weight を持つ項目のリストで指定してください"
        )
    return AlphaEvolveConnection(
        project_id=_required_str(raw, "project_id"),
        engine=_required_str(raw, "engine"),
        session_user=str(raw.get("session_user", DEFAULT_SESSION_USER)),
        location=str(raw.get("location", "global")),
        collection=str(raw.get("collection", "default_collection")),
        assistant=str(raw.get("assistant", "default_assistant")),
        models=tuple(dict(model) for model in models),
    )


def require_evolve_block(path: str, source: str) -> None:
    """AlphaEvolveが書き換えてよい範囲が、開始と終了の印で1か所だけ示されていることを確かめる。"""
    starts, ends = source.count(EVOLVE_BLOCK_START), source.count(EVOLVE_BLOCK_END)
    if starts != 1 or ends != 1:
        raise InvalidSeedProgramError(
            f"{path} には、書き換えてよい範囲を示す `{EVOLVE_BLOCK_START}` と "
            f"`{EVOLVE_BLOCK_END}` を1組だけ書いてください（開始 {starts} 個、終了 {ends} 個）"
        )
    if source.index(EVOLVE_BLOCK_START) > source.index(EVOLVE_BLOCK_END):
        raise InvalidSeedProgramError(f"{path} の書き換えてよい範囲の印が、終了・開始の順です")


def service_metric_name(metric: MetricDefinition) -> str:
    """AlphaEvolveへ渡す指標の名前。小さいほどよい指標は、符号を反転した値として渡す。"""
    return metric.name if metric.direction == MetricDirection.MAXIMIZE else f"neg_{metric.name}"


def service_score(metric: MetricDefinition, value: float) -> float:
    return value if metric.direction == MetricDirection.MAXIMIZE else -value


def evaluation_payload(
    metric: MetricDefinition, value: float | None, insights: Sequence[tuple[str, str]] = ()
) -> dict[str, Any]:
    """AlphaEvolveへ返す評価結果。valueがNoneのときは、評価できなかったProgramとして返す。"""
    score = UNSCORED_PROGRAM_SCORE if value is None else service_score(metric, value)
    payload: dict[str, Any] = {
        "scores": {"scores": [{"metric": service_metric_name(metric), "score": score}]}
    }
    if insights:
        payload["insights"] = {
            "insights": [{"label": label, "text": text} for label, text in insights]
        }
    return payload


def program_payload(path: str, source: str, evaluation: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "content": {"files": [{"path": path, "content": source}]},
        "evaluation": {"scores": evaluation["scores"]},
    }


def program_source(program: Mapping[str, Any], path: str) -> str:
    """AlphaEvolveが生成したProgramから、pathのファイルの内容を取り出す。"""
    files = program.get("content", {}).get("files") or []
    for file in files:
        if file.get("path") == path:
            return file["content"]
    if len(files) == 1 and "content" in files[0]:
        return files[0]["content"]
    raise MlhError(f"AlphaEvolveのProgram {program.get('name')} に {path} がありません")


def _required_str(raw: Mapping[str, Any], key: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value:
        raise InvalidAlphaEvolveSettingsError(f"alphaevolve.{key} を指定してください")
    return value

