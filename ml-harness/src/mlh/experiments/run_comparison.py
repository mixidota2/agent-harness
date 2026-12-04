"""検証済みRunの比較可否の判定と順位付け。"""

from collections.abc import Sequence

from mlh.models.errors import MlhError
from mlh.models.evaluation import MetricDirection, VerifiedResult
from mlh.models.experiment import Run, RunStatus


class IncomparableRunsError(MlhError):
    pass


def require_comparable(runs: Sequence[Run]) -> str:
    """全Runが検証済みで同じEvaluation Protocolを使うことを確かめ、そのProtocolのIDを返す。"""
    if not runs:
        raise IncomparableRunsError("比較するRunがありません")
    unverified = [f"{run.id}({run.status})" for run in runs if run.status != RunStatus.VERIFIED]
    if unverified:
        raise IncomparableRunsError(f"verifiedではないRunは比較できません: {', '.join(unverified)}")
    protocol_ids = sorted({run.spec.evaluation_protocol_id for run in runs})
    if len(protocol_ids) > 1:
        raise IncomparableRunsError(
            "異なるEvaluation Protocolで得たスコアは比較できません: "
            + ", ".join(protocol_ids)
            + "。必要なら既存のCandidateを新しいProtocolで再評価してください"
        )
    return protocol_ids[0]


def rank_by_metric(
    entries: Sequence[tuple[Run, VerifiedResult]], direction: MetricDirection
) -> list[tuple[Run, VerifiedResult]]:
    """指標のよい順に並べる。同値のRunは作成順を保つ。"""
    return sorted(
        entries,
        key=lambda entry: entry[1].value,
        reverse=direction == MetricDirection.MAXIMIZE,
    )

