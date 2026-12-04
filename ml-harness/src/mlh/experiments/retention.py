"""どのRunの出力とCandidateのコードを残すかの規則。"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from mlh.experiments.run_lifecycle import UNSETTLED
from mlh.models.evaluation import EvaluationProtocol, MetricDirection, VerifiedResult
from mlh.models.experiment import Candidate, Run


@dataclass(frozen=True)
class RemovableFiles:
    """削除してよい、Runの出力とCandidateのコード。"""

    run_ids: tuple[str, ...]
    candidate_ids: tuple[str, ...]


def select_removable(
    runs: Sequence[Run],
    candidates: Sequence[Candidate],
    results: Mapping[str, VerifiedResult],
    protocols: Sequence[EvaluationProtocol],
    referenced_run_ids: Collection[str],
    keep_top: int,
) -> RemovableFiles:
    """残す理由のないRunの出力と、Candidateのコードを選ぶ。

    次のRunは残す。referenced_run_ids（採用したRun、統合の採用元と再評価のRun、
    探索の出発点のRun）、Evaluation Protocolごとの上位keep_top件、終了していないRun。
    Candidateのコードは、残すRunが使っているものと、まだRunのないものを残す。
    """
    kept = set(referenced_run_ids) | {run.id for run in runs if run.status in UNSETTLED}
    for protocol in protocols:
        scored = [
            run
            for run in runs
            if run.spec.evaluation_protocol_id == protocol.id and run.id in results
        ]
        scored.sort(
            key=lambda run: results[run.id].value,
            reverse=protocol.metric.direction == MetricDirection.MAXIMIZE,
        )
        kept.update(run.id for run in scored[:keep_top])

    kept_candidates = {run.spec.candidate_id for run in runs if run.id in kept}
    used_candidates = {run.spec.candidate_id for run in runs}
    return RemovableFiles(
        run_ids=tuple(
            run.id for run in runs if run.id not in kept and run.artifacts_removed_at is None
        ),
        candidate_ids=tuple(
            candidate.id
            for candidate in candidates
            if candidate.id in used_candidates
            and candidate.id not in kept_candidates
            and candidate.code_removed_at is None
        ),
    )

