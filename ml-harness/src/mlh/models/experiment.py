"""Approach・Candidate・Run・Attemptのデータ構造。"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class RunStatus(StrEnum):
    CREATED = "created"
    RUNNING = "running"
    VERIFYING = "verifying"
    VERIFIED = "verified"
    INVALID = "invalid"
    FAILED = "failed"
    UNKNOWN = "unknown"


class AttemptStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    UNKNOWN = "unknown"


class PromotionStatus(StrEnum):
    PREPARED = "prepared"
    REEVALUATED = "reevaluated"
    PROMOTED = "promoted"


@dataclass(frozen=True)
class Approach:
    """独立して改善する解法の系列。branchは、この系列を育てるGitの研究ブランチ。"""

    id: str
    description: str
    branch: str | None
    created_at: str


@dataclass(frozen=True)
class CodeRevision:
    """Candidateを保存した時点の、実装のGit上の位置。

    dirtyは、コミットしていない変更を含む実装を保存したことを表す。
    """

    branch: str | None
    commit: str
    dirty: bool


@dataclass(frozen=True)
class Candidate:
    """コードと設定項目が固定された実装。コードはContent Digest付きのBundleで参照する。"""

    id: str
    approach_id: str
    code_digest: str
    default_parameters: Mapping[str, Any]
    description: str
    revision: CodeRevision | None
    created_at: str
    code_removed_at: str | None = None


@dataclass(frozen=True)
class ExecutionSpec:
    """imageは、コマンドを実行するコンテナイメージ。

    networkがFalseのとき、コマンドをネットワークへ接続できない状態で実行する。
    """

    backend: str
    image: str | None
    command: tuple[str, ...]
    timeout_seconds: int
    network: bool = True


@dataclass(frozen=True)
class RunSpec:
    """実行前に確定するRunの条件。parametersはデフォルト値を含む全設定を持つ。"""

    candidate_id: str
    train_dataset_id: str | None
    evaluation_protocol_id: str
    seed: int
    parameters: Mapping[str, Any]
    execution: ExecutionSpec


@dataclass(frozen=True)
class Run:
    """Candidateと具体的な設定・データ・評価条件を組み合わせた一つの評価。

    同じspec_digestを持つRunは、replicate_indexで区別する独立の再現実験である。
    """

    id: str
    spec: RunSpec
    spec_digest: str
    replicate_index: int
    status: RunStatus
    status_reason: str | None
    created_at: str
    artifacts_removed_at: str | None = None


@dataclass(frozen=True)
class Attempt:
    """Runを実際に起動した1回分の処理。"""

    id: str
    run_id: str
    number: int
    status: AttemptStatus
    job_backend: str
    external_job_id: str | None
    environment: Mapping[str, str]
    exit_code: int | None
    started_at: str | None
    ended_at: str | None
    failure_reason: str | None
    created_at: str


@dataclass(frozen=True)
class Acceptance:
    """検証済みのRunを、有望なものとして研究系列で採用した記録。"""

    run_id: str
    reason: str
    accepted_at: str


@dataclass(frozen=True)
class Promotion:
    """採用したRunの内容を整理し、再評価してmainへ統合する作業の記録。

    reevaluated_run_idは、統合用ブランチで整理したコードを評価したRun。
    """

    id: str
    source_run_ids: tuple[str, ...]
    base_branch: str
    branch: str
    status: PromotionStatus
    reevaluated_run_id: str | None
    merge_commit: str | None
    pull_request: str | None
    created_at: str

