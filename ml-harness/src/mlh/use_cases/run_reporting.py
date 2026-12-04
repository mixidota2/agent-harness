"""Runの詳細の取得と、比較可能なRunの評価結果の集計。"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from mlh.experiments.run_comparison import rank_by_metric, require_comparable
from mlh.models.errors import MlhError
from mlh.models.evaluation import EvaluationProtocol, VerifiedResult
from mlh.models.experiment import Attempt, Run, RunStatus
from mlh.use_cases.project import Project


@dataclass(frozen=True)
class RunDetail:
    run: Run
    attempts: tuple[Attempt, ...]
    attempt_logs: dict[str, Path]
    result: VerifiedResult | None


@dataclass(frozen=True)
class RankedRun:
    rank: int
    run: Run
    result: VerifiedResult


@dataclass(frozen=True)
class Comparison:
    protocol: EvaluationProtocol
    ranking: tuple[RankedRun, ...]


def describe_run(project: Project, run_id: str) -> RunDetail:
    run = project.registry.get_run(run_id)
    attempts = tuple(project.registry.list_attempts(run_id))
    return RunDetail(
        run=run,
        attempts=attempts,
        attempt_logs={
            attempt.id: project.files.job_log_path(run_id, attempt.number) for attempt in attempts
        },
        result=project.registry.find_verified_result(run_id),
    )


def list_runs(project: Project) -> list[Run]:
    return project.registry.list_runs()


def compare_runs(
    project: Project,
    *,
    evaluation_protocol_id: str | None = None,
    run_ids: Sequence[str] = (),
) -> Comparison:
    """同じEvaluation Protocolで検証済みのRunを、指標のよい順に並べる。

    run_idsを指定した場合は、そのRunだけを比較する。verifiedでないRunや、
    異なるProtocolのRunが含まれていれば拒否する。
    """
    if run_ids:
        runs = [project.registry.get_run(run_id) for run_id in run_ids]
    elif evaluation_protocol_id is not None:
        project.registry.get_protocol(evaluation_protocol_id)
        runs = project.registry.list_runs(
            evaluation_protocol_id=evaluation_protocol_id, statuses={RunStatus.VERIFIED}
        )
    else:
        raise MlhError("比較するEvaluation ProtocolかRunを指定してください")

    protocol_id = require_comparable(runs)
    if evaluation_protocol_id not in (None, protocol_id):
        raise MlhError(
            f"指定されたRunは EvaluationProtocol {evaluation_protocol_id} のものではありません"
        )
    protocol = project.registry.get_protocol(protocol_id)

    entries = []
    for run in runs:
        result = project.registry.find_verified_result(run.id)
        if result is None:
            raise MlhError(f"Run {run.id} の検証済みスコアがRegistryにありません")
        entries.append((run, result))
    ranked = rank_by_metric(entries, protocol.metric.direction)
    return Comparison(
        protocol=protocol,
        ranking=tuple(
            RankedRun(rank, run, result) for rank, (run, result) in enumerate(ranked, start=1)
        ),
    )

