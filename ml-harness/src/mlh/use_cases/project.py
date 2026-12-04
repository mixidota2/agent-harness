"""ML Projectごとの保存先・Registry・Job Backendの組み立て。"""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from mlh.infra.alphaevolve_service import AlphaEvolveService
from mlh.infra.bigquery import BigQueryWarehouse
from mlh.infra.file_store import STORE_DIR_NAME, ProjectFiles
from mlh.infra.gcs_backup import BackupStore, GcsBackupStore
from mlh.infra.local_job import LocalContainerJobBackend, LocalProcessJobBackend
from mlh.infra.sqlite_registry import SqliteRegistry
from mlh.infra.vertex_job import VertexJobBackend
from mlh.models.data_access import DataWarehouse
from mlh.models.errors import MlhError
from mlh.models.job import JobBackend


@dataclass(frozen=True)
class Project:
    files: ProjectFiles
    registry: SqliteRegistry
    job_backends: Mapping[str, JobBackend]
    data_warehouse: DataWarehouse
    alphaevolve: AlphaEvolveService

    def with_own_registry(self) -> "Project":
        """Registryへの接続だけを新しくした複製を返す。別のスレッドで使うためのもの。"""
        return replace(self, registry=SqliteRegistry(self.files.registry_path))

    def job_backend(self, name: str) -> JobBackend:
        if name not in self.job_backends:
            raise MlhError(
                f"Job Backend {name} は利用できません。利用可能: {', '.join(self.job_backends)}"
            )
        return self.job_backends[name]


def init_project(root: Path) -> Project:
    """ML Projectに `.mlh/` を作る。既に存在する場合は内容を変更しない。"""
    files = ProjectFiles(root)
    if not files.is_initialized():
        files.create_store()
    return _assemble(files)


def open_project(start: Path) -> Project:
    """startから親ディレクトリへ向かって `.mlh/` を探し、最初に見つけたML Projectを開く。"""
    start = start.resolve()
    for directory in (start, *start.parents):
        files = ProjectFiles(directory)
        if files.is_initialized():
            return _assemble(files)
    raise MlhError(
        f"{start} とその親に {STORE_DIR_NAME}/ がありません。先に `mlh init` を実行してください"
    )


def backup_store_for(files: ProjectFiles) -> BackupStore | None:
    """mlh.yamlのregistry_backupが指す複製先を返す。記述がなければNoneを返す。"""
    raw = files.read_project_definition().get("registry_backup")
    if raw is None:
        return None
    if (
        not isinstance(raw, dict)
        or not isinstance(raw.get("project_id"), str)
        or not isinstance(raw.get("bucket"), str)
    ):
        raise MlhError("registry_backup には project_id と bucket を指定してください")
    return GcsBackupStore(raw["project_id"], raw["bucket"].removeprefix("gs://").rstrip("/"))


def _assemble(files: ProjectFiles) -> Project:
    backends: tuple[JobBackend, ...] = (
        LocalContainerJobBackend(),
        LocalProcessJobBackend(),
        VertexJobBackend(
            read_settings=lambda: files.read_project_definition().get("vertex"),
            read_project_key=files.project_key,
        ),
    )
    return Project(
        files=files,
        registry=SqliteRegistry(files.registry_path),
        job_backends={backend.name: backend for backend in backends},
        data_warehouse=BigQueryWarehouse(),
        alphaevolve=AlphaEvolveService(),
    )

