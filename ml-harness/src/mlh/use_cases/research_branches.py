"""Approachごとの研究ブランチと、そのworktreeの作成。"""

from pathlib import Path

from mlh.infra import git_repository
from mlh.models.errors import ConflictError, MlhError
from mlh.use_cases.project import Project

DEFAULT_BASE_BRANCH = "main"


def create_approach_worktree(
    project: Project, approach_id: str, *, base: str = DEFAULT_BASE_BRANCH
) -> Path:
    """Approachの研究ブランチ `approach/<ID>` をbaseから作る。

    worktree内のML Projectの場所を返す。
    """
    approach = project.registry.get_approach(approach_id)
    if approach.branch is not None:
        raise ConflictError(f"Approach {approach_id} には研究ブランチ {approach.branch} があります")
    branch = f"approach/{approach_id}"
    directory = add_worktree(project, branch, base)
    project.registry.set_approach_branch(approach_id, branch)
    return directory


def create_variant_worktree(project: Project, approach_id: str, name: str) -> tuple[str, Path]:
    """同じApproachの中で競合するコード変更を並行して進めるための、branchとworktreeを作る。

    作ったbranchの名前と、worktree内のML Projectの場所を返す。
    """
    approach = project.registry.get_approach(approach_id)
    if approach.branch is None:
        raise MlhError(
            f"Approach {approach_id} には研究ブランチがありません。"
            "先に `mlh approach worktree` で作ってください"
        )
    branch = f"variant/{approach_id}-{name}"
    return branch, add_worktree(project, branch, approach.branch)


def add_worktree(project: Project, branch: str, base: str) -> Path:
    """baseから新しいbranchを作ってworktreeを追加し、その中のML Projectの場所を返す。"""
    project_root = project.files.project_root
    repository = git_repository.require_repository_root(project_root)
    if not git_repository.branch_exists(repository, base):
        raise MlhError(f"分岐元のbranch {base} がありません")
    if git_repository.branch_exists(repository, branch):
        raise ConflictError(f"branch {branch} は既にあります")
    directory = project.files.worktree_dir(branch)
    if directory.exists():
        raise ConflictError(f"worktreeの場所 {directory} は既に使われています")
    directory.parent.mkdir(parents=True, exist_ok=True)
    git_repository.add_worktree(repository, branch, directory, base)
    return directory / project_root.relative_to(repository)

