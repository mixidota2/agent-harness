"""使用量の上限の検証、Vertex AIの使用時間の集計、上限を超える投入の判定。"""

from collections.abc import Mapping, Sequence
from dataclasses import fields
from datetime import datetime
from typing import Any

from mlh.models.budget import BudgetLimits, Usage
from mlh.models.errors import MlhError
from mlh.models.experiment import Attempt

VERTEX_BACKEND = "vertex"
ACCELERATOR_KEY = "accelerator"

_LABELS = {
    "max_runs": ("Runの数", "runs", "件"),
    "max_bigquery_bytes_billed": ("BigQueryの課金バイト", "bigquery_bytes_billed", "バイト"),
    "max_vertex_cpu_hours": ("Vertex AIの使用時間（GPUなし）", "vertex_cpu_hours", "時間"),
    "max_vertex_gpu_hours": ("Vertex AIの使用時間（GPUあり）", "vertex_gpu_hours", "時間"),
    "max_alphaevolve_programs": ("AlphaEvolveのProgramの数", "alphaevolve_programs", "件"),
}


class InvalidBudgetError(MlhError):
    pass


class BudgetExceededError(MlhError):
    pass


def parse_limits(raw: Any) -> BudgetLimits:
    if raw is None:
        return BudgetLimits()
    if not isinstance(raw, Mapping):
        raise InvalidBudgetError("budget はマッピングで記述してください")
    known = {field.name for field in fields(BudgetLimits)}
    unknown = sorted(set(raw) - known)
    if unknown:
        raise InvalidBudgetError(
            f"budget に未対応の項目があります: {', '.join(unknown)}。"
            f"対応: {', '.join(sorted(known))}"
        )
    for key, value in raw.items():
        if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
            raise InvalidBudgetError(f"budget.{key} は0以上の数値で指定してください")
    return BudgetLimits(**raw)


def vertex_hours(attempts: Sequence[Attempt], now: datetime) -> tuple[float, float]:
    """Vertex AIのAttemptの使用時間を、GPUなし・GPUありに分けて合計する。

    終了していないAttemptは、現在までの時間を数える。
    """
    cpu_seconds = gpu_seconds = 0.0
    for attempt in attempts:
        if attempt.job_backend != VERTEX_BACKEND:
            continue
        started = datetime.fromisoformat(attempt.started_at or attempt.created_at)
        ended = datetime.fromisoformat(attempt.ended_at) if attempt.ended_at else now
        seconds = max(0.0, (ended - started).total_seconds())
        if attempt.environment.get(ACCELERATOR_KEY):
            gpu_seconds += seconds
        else:
            cpu_seconds += seconds
    return cpu_seconds / 3600, gpu_seconds / 3600


def ensure_within(
    limits: BudgetLimits,
    usage: Usage,
    *,
    runs: int = 0,
    bigquery_bytes: int = 0,
    alphaevolve_programs: int = 0,
    vertex_job: str | None = None,
) -> None:
    """これから使う量を足しても上限に収まることを確かめる。

    vertex_jobは、Vertex AIのジョブを新しく投入する場合に `cpu` か `gpu` を指定する。
    使用時間は投入の前には分からないため、既に上限へ達している場合に拒否する。
    """
    requested = {
        "max_runs": runs,
        "max_bigquery_bytes_billed": bigquery_bytes,
        "max_alphaevolve_programs": alphaevolve_programs,
    }
    for key, amount in requested.items():
        limit = getattr(limits, key)
        label, usage_field, unit = _LABELS[key]
        used = getattr(usage, usage_field)
        if limit is not None and amount > 0 and used + amount > limit:
            raise BudgetExceededError(
                f"{label}が上限を超えます（使用済み {used:,}{unit}、今回 {amount:,}{unit}、"
                f"上限 {limit:,}{unit}）。mlh.yaml の budget.{key} を確認してください"
            )
    if vertex_job is not None:
        key = f"max_vertex_{vertex_job}_hours"
        limit = getattr(limits, key)
        label, usage_field, unit = _LABELS[key]
        used = getattr(usage, usage_field)
        if limit is not None and used >= limit:
            raise BudgetExceededError(
                f"{label}が上限に達しています（使用済み {used:.2f}{unit}、上限 {limit:g}{unit}）。"
                f"mlh.yaml の budget.{key} を確認してください"
            )


def describe(limits: BudgetLimits, usage: Usage) -> list[str]:
    """項目ごとに、使用量・上限・残りを1行ずつ返す。"""
    lines = []
    for key, (label, usage_field, unit) in _LABELS.items():
        used, limit = getattr(usage, usage_field), getattr(limits, key)
        shown = f"{used:.2f}" if isinstance(used, float) else f"{used:,}"
        if limit is None:
            lines.append(f"{label}：使用済み {shown}{unit}（上限なし）")
        else:
            remaining = max(0, limit - used)
            left = f"{remaining:.2f}" if isinstance(used, float) else f"{remaining:,}"
            lines.append(
                f"{label}：使用済み {shown}{unit} / 上限 {limit:,}{unit}（残り {left}{unit}）"
            )
    return lines

