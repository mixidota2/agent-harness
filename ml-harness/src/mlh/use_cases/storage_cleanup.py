"""残す理由のなくなったRunの出力とCandidateのコードの削除。Registryの記録は消さない。"""

from dataclasses import dataclass

from mlh.experiments.retention import select_removable
from mlh.use_cases.project import Project

DEFAULT_KEEP_TOP = 5


@dataclass(frozen=True)
class CleanupPlan:
    run_ids: tuple[str, ...]
    candidate_ids: tuple[str, ...]
    bytes: int
    applied: bool


def clean_up(
    project: Project, *, keep_top: int = DEFAULT_KEEP_TOP, apply: bool = False
) -> CleanupPlan:
    """削除の対象を求める。applyを指定した場合だけ、実際に削除して記録する。

    対象は、採用・統合・探索の出発点のいずれにも使われておらず、Evaluation Protocolごとの
    上位keep_top件にも入らない、終了済みのRunの出力と、それらだけが使うCandidateのコード。
    Runの条件とスコアはRegistryに残る。コードを削除したCandidateでは、新しいRunを実行できない。
    """
    registry = project.registry
    runs = registry.list_runs()
    referenced = {acceptance.run_id for acceptance in registry.list_acceptances()}
    for promotion in registry.list_promotions():
        referenced.update(promotion.source_run_ids)
        if promotion.reevaluated_run_id:
            referenced.add(promotion.reevaluated_run_id)
    referenced.update(campaign.seed_run_id for campaign in registry.list_campaigns())
    results = {run.id: registry.find_verified_result(run.id) for run in runs}

    candidates = registry.list_candidates()
    removable = select_removable(
        runs,
        candidates,
        {run_id: result for run_id, result in results.items() if result is not None},
        registry.list_protocols(),
        referenced,
        keep_top,
    )
    digests = {candidate.id: candidate.code_digest for candidate in candidates}
    # 同じコードを別のApproachのCandidateが使っていれば、そのコードは残す。
    kept_digests = {
        candidate.code_digest
        for candidate in candidates
        if candidate.id not in removable.candidate_ids and candidate.code_removed_at is None
    }
    size = sum(project.files.run_output_size(run_id) for run_id in removable.run_ids) + sum(
        project.files.code_bundle_size(digest)
        for digest in {digests[candidate_id] for candidate_id in removable.candidate_ids}
        if digest not in kept_digests
    )
    if apply:
        for run_id in removable.run_ids:
            project.files.remove_run_outputs(run_id)
            registry.mark_run_artifacts_removed(run_id)
        for candidate_id in removable.candidate_ids:
            if digests[candidate_id] not in kept_digests:
                project.files.remove_code_bundle(digests[candidate_id])
            registry.mark_candidate_code_removed(candidate_id)
    return CleanupPlan(removable.run_ids, removable.candidate_ids, size, apply)

