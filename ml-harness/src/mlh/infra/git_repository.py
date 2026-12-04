"""gitコマンドによる、branch・worktreeの操作と実装の位置の取得。"""

import subprocess
from pathlib import Path

from mlh.models.errors import MlhError
from mlh.models.experiment import CodeRevision


class GitError(MlhError):
    pass


def _git(directory: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    try:
        completed = subprocess.run(
            ["git", "-C", str(directory), *args], capture_output=True, text=True, check=False
        )
    except OSError as error:
        raise GitError(f"gitを実行できません: {error}") from error
    if check and completed.returncode != 0:
        raise GitError(f"git {' '.join(args)} が失敗しました: {completed.stderr.strip()}")
    return completed


def find_repository_root(directory: Path) -> Path | None:
    """directoryを含むworktreeのルートを返す。Gitの管理下になければNoneを返す。"""
    completed = _git(directory, "rev-parse", "--show-toplevel", check=False)
    return Path(completed.stdout.strip()) if completed.returncode == 0 else None


def require_repository_root(directory: Path) -> Path:
    root = find_repository_root(directory)
    if root is None:
        raise GitError(f"{directory} はGitの管理下にありません")
    return root


def describe_revision(directory: Path) -> CodeRevision | None:
    """directoryの実装が、どのbranchのどのcommitにあるかを返す。"""
    if find_repository_root(directory) is None:
        return None
    commit = _git(directory, "rev-parse", "--verify", "HEAD", check=False)
    if commit.returncode != 0:
        return None
    branch = _git(directory, "symbolic-ref", "--short", "--quiet", "HEAD", check=False)
    changes = _git(directory, "status", "--porcelain", "--", ".")
    return CodeRevision(
        branch=branch.stdout.strip() or None,
        commit=commit.stdout.strip(),
        dirty=bool(changes.stdout.strip()),
    )


def branch_exists(repository: Path, branch: str) -> bool:
    ref = f"refs/heads/{branch}"
    return _git(repository, "rev-parse", "--verify", "--quiet", ref, check=False).returncode == 0


def add_worktree(repository: Path, branch: str, directory: Path, base: str) -> None:
    """baseから新しいbranchを作り、directoryをそのbranchのworktreeにする。"""
    _git(repository, "worktree", "add", "-b", branch, str(directory), base)


def resolve_commit(repository: Path, revision: str) -> str:
    completed = _git(repository, "rev-parse", "--verify", f"{revision}^{{commit}}", check=False)
    if completed.returncode != 0:
        raise GitError(f"commit {revision} が見つかりません")
    return completed.stdout.strip()


def is_merged(repository: Path, commit: str, branch: str) -> bool:
    """commitがbranchの履歴に含まれるかを返す。"""
    completed = _git(repository, "merge-base", "--is-ancestor", commit, branch, check=False)
    return completed.returncode == 0

