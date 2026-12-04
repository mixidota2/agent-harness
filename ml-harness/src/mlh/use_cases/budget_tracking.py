"""使用量の集計と、上限を超える投入の拒否。"""

from datetime import UTC, datetime

from mlh.budget.usage_limits import (
    ACCELERATOR_KEY,
    describe,
    ensure_within,
    parse_limits,
    vertex_hours,
)
from mlh.models.budget import BudgetLimits, Usage
from mlh.models.job import JobBackend
from mlh.use_cases.project import Project


def load_limits(project: Project) -> BudgetLimits:
    return parse_limits(project.files.read_project_definition().get("budget"))


def current_usage(project: Project) -> Usage:
    """Registryの記録から、現在の使用量を求める。"""
    registry = project.registry
    cpu_hours, gpu_hours = vertex_hours(registry.list_all_attempts(), datetime.now(UTC))
    return Usage(
        runs=len(registry.list_runs()),
        bigquery_bytes_billed=sum(
            int(dataset.source.get("bytes_billed", 0)) for dataset in registry.list_datasets()
        ),
        vertex_cpu_hours=cpu_hours,
        vertex_gpu_hours=gpu_hours,
        alphaevolve_programs=registry.count_campaign_programs(),
    )


def ensure_budget(
    project: Project,
    *,
    runs: int = 0,
    bigquery_bytes: int = 0,
    alphaevolve_programs: int = 0,
    backend: JobBackend | None = None,
) -> None:
    """これから使う量が上限に収まらなければ、BudgetExceededErrorを出す。

    backendは、ジョブを新しく投入する場合に指定する。
    """
    limits = load_limits(project)
    if limits == BudgetLimits():
        return
    vertex_job = None
    if backend is not None and backend.name == "vertex":
        vertex_job = "gpu" if backend.describe_resources().get(ACCELERATOR_KEY) else "cpu"
    ensure_within(
        limits,
        current_usage(project),
        runs=runs,
        bigquery_bytes=bigquery_bytes,
        alphaevolve_programs=alphaevolve_programs,
        vertex_job=vertex_job,
    )


def describe_budget(project: Project) -> list[str]:
    return describe(load_limits(project), current_usage(project))

