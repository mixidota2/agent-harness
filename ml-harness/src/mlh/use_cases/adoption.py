"""検証済みRunの採用（Accept）と、採用したRunのmainへの統合（Promote）の記録。"""

from collections.abc import Sequence
from pathlib import Path

from mlh.experiments import adoption_rules
from mlh.infra import git_repository
from mlh.models.errors import ConflictError, MlhError
from mlh.models.experiment import Acceptance, Promotion
from mlh.use_cases.project import Project
from mlh.use_cases.research_branches import DEFAULT_BASE_BRANCH, add_worktree


def accept_run(project: Project, run_id: str, reason: str) -> Acceptance:
    """検証済みのRunを、理由を添えて採用する。"""
    if not reason.strip():
        raise MlhError("採用の理由を指定してください")
    run = project.registry.get_run(run_id)
    adoption_rules.ensure_acceptable(
        run, project.registry.get_protocol(run.spec.evaluation_protocol_id)
    )
    return project.registry.add_acceptance(run_id, reason.strip())


def prepare_promotion(
    project: Project,
    promotion_id: str,
    source_run_ids: Sequence[str],
    *,
    base: str = DEFAULT_BASE_BRANCH,
) -> tuple[Promotion, Path]:
    """採用したRunを採用元として、baseから統合用ブランチ `promote/<ID>` とworktreeを作る。

    Promotionと、worktree内のML Projectの場所を返す。
    """
    if project.registry.find_promotion(promotion_id) is not None:
        raise ConflictError(f"Promotion {promotion_id} は登録済みです")
    source_run_ids = list(dict.fromkeys(source_run_ids))
    runs = [project.registry.get_run(run_id) for run_id in source_run_ids]
    accepted = {acceptance.run_id for acceptance in project.registry.list_acceptances()}
    adoption_rules.ensure_promotable(runs, accepted)

    branch = f"promote/{promotion_id}"
    directory = add_worktree(project, branch, base)
    return project.registry.add_promotion(promotion_id, source_run_ids, base, branch), directory


def record_reevaluation(project: Project, promotion_id: str, run_id: str) -> Promotion:
    """統合用ブランチで整理したコードを評価したRunを、Promotionに関連付ける。"""
    promotion = project.registry.get_promotion(promotion_id)
    sources = [project.registry.get_run(source_id) for source_id in promotion.source_run_ids]
    adoption_rules.ensure_reevaluation(promotion, sources, project.registry.get_run(run_id))
    project.registry.record_reevaluation(promotion_id, run_id)
    return project.registry.get_promotion(promotion_id)


def complete_promotion(
    project: Project, promotion_id: str, merge_commit: str, pull_request: str | None = None
) -> Promotion:
    """統合先のbranchに含まれるcommitを確かめ、Promotionを統合済みにする。"""
    promotion = project.registry.get_promotion(promotion_id)
    adoption_rules.ensure_completable(promotion)
    repository = git_repository.require_repository_root(project.files.project_root)
    commit = git_repository.resolve_commit(repository, merge_commit)
    if not git_repository.is_merged(repository, commit, promotion.base_branch):
        raise MlhError(
            f"commit {commit[:12]} は {promotion.base_branch} に含まれていません。"
            f"{promotion.base_branch} へ統合してから記録してください"
        )
    project.registry.complete_promotion(promotion_id, commit, pull_request)
    return project.registry.get_promotion(promotion_id)

