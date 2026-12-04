"""Runの採用（Accept）と、mainへの統合（Promote）の規則。"""

from collections.abc import Collection, Sequence

from mlh.models.errors import ConflictError, MlhError
from mlh.models.evaluation import EvaluationProtocol, ProtocolRole
from mlh.models.experiment import Promotion, PromotionStatus, Run, RunSpec, RunStatus


class AdoptionError(MlhError):
    pass


def ensure_acceptable(run: Run, protocol: EvaluationProtocol) -> None:
    if run.status != RunStatus.VERIFIED:
        raise AdoptionError(
            f"Run {run.id} は {run.status} です。採用できるのは verified のRunだけです"
        )
    if protocol.role == ProtocolRole.HOLDOUT:
        raise AdoptionError(
            f"Run {run.id} は最終確認用のEvaluation Protocol {protocol.id} で評価したRunです。"
            "採用の判断には、モデル選択用のProtocolのRunを使ってください"
        )


def ensure_final_confirmation(spec: RunSpec, accepted_runs: Sequence[Run]) -> None:
    """最終確認用のProtocolで実行しようとしている条件が、採用済みのRunと同じかを確かめる。

    最終確認用のスコアを見てモデルや設定を選び直すことを防ぐため、Candidate・設定・seed・
    学習データが採用済みのRunと一致する場合にだけ実行を認める。
    """
    for accepted in accepted_runs:
        other = accepted.spec
        if (
            other.candidate_id == spec.candidate_id
            and dict(other.parameters) == dict(spec.parameters)
            and other.seed == spec.seed
            and other.train_dataset_id == spec.train_dataset_id
        ):
            return
    raise AdoptionError(
        f"Evaluation Protocol {spec.evaluation_protocol_id} は最終確認用です。"
        "採用済みのRunと同じCandidate・設定・seed・学習データでだけ実行できます。"
        "先にモデル選択用のProtocolで評価し、`mlh accept` で採用してください"
    )


def ensure_promotable(runs: Sequence[Run], accepted_run_ids: Collection[str]) -> None:
    """統合の採用元にするRunが、すべて採用済みで同じEvaluation Protocolのものかを確かめる。"""
    if not runs:
        raise AdoptionError("統合の採用元にするRunを指定してください")
    not_accepted = [run.id for run in runs if run.id not in accepted_run_ids]
    if not_accepted:
        raise AdoptionError(
            f"採用していないRunは統合の採用元にできません: {', '.join(not_accepted)}"
        )
    protocol_ids = sorted({run.spec.evaluation_protocol_id for run in runs})
    if len(protocol_ids) > 1:
        raise AdoptionError(
            "採用元のRunのEvaluation Protocolが揃っていません: " + ", ".join(protocol_ids)
        )


def ensure_reevaluation(promotion: Promotion, sources: Sequence[Run], run: Run) -> None:
    """統合後のコードを評価したRunとして、採用元と比較できるRunかを確かめる。"""
    if promotion.status == PromotionStatus.PROMOTED:
        raise ConflictError(f"Promotion {promotion.id} は統合済みで、変更できません")
    if run.id in promotion.source_run_ids:
        raise AdoptionError(
            f"Run {run.id} は採用元のRunです。統合用ブランチのコードを評価したRunを指定してください"
        )
    if run.status != RunStatus.VERIFIED:
        raise AdoptionError(f"Run {run.id} は {run.status} です。verified のRunを指定してください")
    source_protocol = sources[0].spec.evaluation_protocol_id
    if run.spec.evaluation_protocol_id != source_protocol:
        raise AdoptionError(
            f"Run {run.id} のEvaluation Protocolが採用元（{source_protocol}）と異なり、"
            "統合の前後を比較できません"
        )


def ensure_completable(promotion: Promotion) -> None:
    if promotion.status == PromotionStatus.PROMOTED:
        raise ConflictError(f"Promotion {promotion.id} は統合済みです")
    if promotion.status != PromotionStatus.REEVALUATED:
        raise AdoptionError(
            f"Promotion {promotion.id} は統合後のコードを再評価していません。"
            "先に `mlh promote reevaluate` で再評価したRunを記録してください"
        )

