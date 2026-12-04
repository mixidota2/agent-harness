"""Runの前提となるデータSnapshot・Evaluation Protocol・Approach・Candidateの登録。"""

import re
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from mlh import scoring_kit
from mlh.evaluation.protocol_definition import (
    build_protocol,
    label_dataset_id,
    scoring_script_path,
)
from mlh.infra import git_repository
from mlh.models.dataset import DatasetRole, DatasetSnapshot
from mlh.models.errors import ConflictError, MlhError
from mlh.models.evaluation import EvaluationProtocol
from mlh.models.experiment import Approach, Candidate
from mlh.use_cases.project import Project

# 採点スクリプトと一緒に固定する、入出力の型を定義した部品と、採点の関数のひな形。
SCORING_KIT_FILE = Path(scoring_kit.__file__).parent / "mlh_scoring.py"
_SCORE_TEMPLATE = Path(scoring_kit.__file__).parent / "score_template.py"

_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def register_dataset(
    project: Project,
    dataset_id: str,
    source_path: Path,
    role: DatasetRole,
    source: Mapping[str, Any] | None = None,
) -> DatasetSnapshot:
    """データを複製して保存し、出所の情報とともにDatasetSnapshotとして登録する。"""
    _require_identifier("DatasetSnapshot", dataset_id)
    if project.registry.has_dataset(dataset_id):
        raise ConflictError(
            f"DatasetSnapshot {dataset_id} は登録済みです。"
            "内容を変えるなら新しいIDで登録してください"
        )
    content_digest = project.files.store_dataset(dataset_id, source_path)
    return project.registry.add_dataset(dataset_id, role, content_digest, source or {})


def register_protocol(
    project: Project, definition: Mapping[str, Any], base_dir: Path | None = None
) -> EvaluationProtocol:
    """Evaluation Protocolを固定する。同じIDで比較条件が異なる登録は拒否する。

    採点スクリプトを使うProtocolでは、base_dirからの相対パスでスクリプトを探し、内容を固定する。
    """
    labels = project.registry.get_dataset(label_dataset_id(definition))
    if labels.role != DatasetRole.EVALUATION_LABELS:
        raise MlhError(
            f"DatasetSnapshot {labels.id} は {DatasetRole.EVALUATION_LABELS} として"
            "登録されていないため、正解ラベルに使えません"
        )
    project.files.verify_dataset(labels.id, labels.content_digest)
    scoring_code_digest = None
    script_path = scoring_script_path(definition)
    if script_path is not None:
        scoring_code_digest = project.files.store_scoring_script(
            (base_dir or project.files.project_root) / script_path, SCORING_KIT_FILE
        )
    protocol = build_protocol(definition, labels.content_digest, scoring_code_digest)
    _require_identifier("EvaluationProtocol", protocol.id)

    existing = project.registry.find_protocol(protocol.id)
    if existing is None:
        project.registry.add_protocol(protocol)
        return protocol
    if existing.digest != protocol.digest:
        raise ConflictError(
            f"EvaluationProtocol {protocol.id} は異なる評価条件で登録済みです。"
            "評価条件を変える場合は新しいIDで登録してください"
        )
    return existing


def start_scoring_script(directory: Path) -> list[Path]:
    """採点スクリプトを書き始めるためのファイルを、directoryに置く。

    採点の入出力の型を定義した部品と、採点の関数のひな形を置く。既にあるファイルは変更しない。
    置いたファイルを返す。
    """
    directory.mkdir(parents=True, exist_ok=True)
    created = []
    for source, name in ((SCORING_KIT_FILE, SCORING_KIT_FILE.name), (_SCORE_TEMPLATE, "score.py")):
        target = directory / name
        if not target.exists():
            shutil.copy2(source, target)
            created.append(target)
    return created


def create_approach(project: Project, approach_id: str, description: str) -> Approach:
    _require_identifier("Approach", approach_id)
    return project.registry.add_approach(approach_id, description)


def capture_candidate(
    project: Project,
    approach_id: str,
    source_dir: Path,
    *,
    candidate_id: str | None = None,
    defaults_file: str | None = None,
    description: str = "",
) -> tuple[Candidate, bool]:
    """実装のディレクトリを不変のCandidateとして保存する。

    同じApproachに同じコードのCandidateが既にあれば、それを返す。
    戻り値の2番目は、新しく登録したかどうかを表す。
    defaults_fileは、設定項目とデフォルト値を記述した実装内のファイルの相対パス。
    """
    project.registry.get_approach(approach_id)
    code_digest = project.files.store_code_bundle(source_dir)

    existing = project.registry.find_candidate_by_code(approach_id, code_digest)
    if existing is not None:
        if candidate_id not in (None, existing.id):
            raise ConflictError(f"同じコードが Candidate {existing.id} として登録済みです")
        return existing, False

    default_parameters: Any = {}
    if defaults_file is not None:
        default_parameters = project.files.read_bundle_document(code_digest, defaults_file)
        if not isinstance(default_parameters, Mapping):
            raise MlhError(f"{defaults_file} は設定項目のマッピングで記述してください")

    candidate_id = candidate_id or f"{approach_id}-{code_digest[:8]}"
    _require_identifier("Candidate", candidate_id)
    if project.registry.find_candidate(candidate_id) is not None:
        raise ConflictError(
            f"Candidate {candidate_id} は別のコードで登録済みです。"
            "コードを変更した実装は新しいIDで保存してください"
        )
    candidate = project.registry.add_candidate(
        candidate_id,
        approach_id,
        code_digest,
        dict(default_parameters),
        description,
        git_repository.describe_revision(source_dir),
    )
    return candidate, True


def export_candidate(project: Project, candidate_id: str, destination: Path) -> list[str]:
    """Candidateのコードをdestinationへ書き出し、書き出したファイルの相対パスを返す。

    AlphaEvolveが生成したCandidateなど、Gitにないコードを研究ブランチへ取り込むために使う。
    """
    candidate = project.registry.get_candidate(candidate_id)
    return project.files.export_code(candidate.code_digest, destination)


def _require_identifier(kind: str, value: str) -> None:
    if not _IDENTIFIER.fullmatch(value):
        raise MlhError(f"{kind} のIDには英数字と . _ - だけを使ってください: {value!r}")

