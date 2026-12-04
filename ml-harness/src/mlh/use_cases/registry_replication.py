"""Registryと コードBundleのGCSへの複製と、複製からの取り込み。

手元のRegistryを正とする。複製先が、手元の把握している版から別の書き込みで進んでいた場合は、
上書きせずに止める。
"""

import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path

from mlh.infra.file_store import ProjectFiles
from mlh.infra.gcs_backup import BackupStore
from mlh.models.dataset import DatasetSnapshot
from mlh.models.errors import MlhError
from mlh.use_cases.project import Project, backup_store_for

_GENERATION = "backup_generation"
_CHANGE_COUNTER = "backup_change_counter"


@dataclass(frozen=True)
class ReplicationStatus:
    configured: bool
    project_key: str
    has_unreplicated_changes: bool
    replicated_generation: int | None


def replicate_if_changed(project: Project, *, force: bool = False) -> bool:
    """Registryが前回の複製から変わっていれば、Registryと新しいコードBundleを複製する。

    複製した場合にTrueを返す。forceを指定すると、複製先の版を確かめずに上書きする。
    """
    store = backup_store_for(project.files)
    if store is None:
        return False
    return _replicate(project.files, store, force=force)


def describe_replication(project: Project) -> ReplicationStatus:
    files = project.files
    settings = files.read_settings()
    return ReplicationStatus(
        configured=backup_store_for(files) is not None,
        project_key=files.project_key(),
        has_unreplicated_changes=settings.get(_CHANGE_COUNTER) != files.registry_change_counter(),
        replicated_generation=settings.get(_GENERATION),
    )


def pull_registry(
    project_root: Path, *, project_key: str | None = None, force: bool = False
) -> ReplicationStatus:
    """複製先のRegistryとコードBundleを、手元へ取り込む。

    `.mlh/` のないディレクトリでは、project_keyで取り込むML Projectを指定する。
    手元に複製していない変更がある場合は、forceを指定しない限り取り込まない。
    """
    files = ProjectFiles(project_root)
    if not files.is_initialized():
        if project_key is None:
            raise MlhError(
                "このディレクトリには .mlh/ がありません。取り込むML Projectの鍵を "
                "--project-key で指定してください（元のPCの `mlh registry status` で確認できます）"
            )
        files.create_store()
        files.write_settings({**files.read_settings(), "project_key": project_key})
    elif project_key not in (None, files.project_key()):
        raise MlhError(
            f"このML Projectの鍵は {files.project_key()} で、指定された {project_key} と異なります"
        )
    store = backup_store_for(files)
    if store is None:
        raise MlhError(f"{files.project_definition_path} に registry_backup がありません")

    with files.backup_lock():
        settings = files.read_settings()
        if (
            files.is_initialized()
            and settings.get(_CHANGE_COUNTER) != files.registry_change_counter()
            and not force
        ):
            raise MlhError(
                "手元のRegistryに、複製していない変更があります。先に `mlh registry push` で"
                "複製するか、手元の変更を捨てる場合は --force を指定してください"
            )
        prefix = _prefix(files.project_key())
        with tempfile.TemporaryDirectory() as directory:
            downloaded = Path(directory) / "registry.sqlite"
            generation = store.download_file(f"{prefix}/registry.sqlite", downloaded)
            if generation is None:
                raise MlhError(f"複製先に、鍵 {files.project_key()} のRegistryがありません")
            files.replace_registry(downloaded)
        for digest in store.list_directories(f"{prefix}/candidates") - files.code_bundle_digests():
            store.download_directory(f"{prefix}/candidates/{digest}", files.bundle_dir(digest))
        files.write_settings(
            {
                **files.read_settings(),
                _GENERATION: generation,
                _CHANGE_COUNTER: files.registry_change_counter(),
            }
        )
    return ReplicationStatus(True, files.project_key(), False, generation)


def restore_dataset(project: Project, dataset_id: str, source: Path) -> DatasetSnapshot:
    """登録済みのDatasetSnapshotのファイルを、内容が登録時と同じであることを確かめて置き直す。

    Registryを別のPCへ取り込んだあと、複製の対象ではないデータを戻すために使う。
    """
    dataset = project.registry.get_dataset(dataset_id)
    project.files.restore_dataset(dataset_id, source, dataset.content_digest)
    return dataset


def _replicate(files: ProjectFiles, store: BackupStore, *, force: bool) -> bool:
    with files.backup_lock():
        settings = files.read_settings()
        counter = files.registry_change_counter()
        if settings.get(_CHANGE_COUNTER) == counter and not force:
            return False
        prefix = _prefix(files.project_key())
        # Registryが参照するコードBundleを、Registryより先に複製する。
        remote_bundles = store.list_directories(f"{prefix}/candidates")
        for digest in sorted(files.code_bundle_digests() - remote_bundles):
            store.upload_directory(files.bundle_dir(digest), f"{prefix}/candidates/{digest}")
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "registry.sqlite"
            _write_snapshot(files.registry_path, snapshot)
            generation = store.upload_file(
                snapshot,
                f"{prefix}/registry.sqlite",
                expected_generation=None if force else settings.get(_GENERATION, 0),
            )
        files.write_settings(
            {**files.read_settings(), _GENERATION: generation, _CHANGE_COUNTER: counter}
        )
    return True


def _write_snapshot(registry_path: Path, destination: Path) -> None:
    """書き込みの途中の状態を含まない、Registryの複製を作る。"""
    source = sqlite3.connect(registry_path, timeout=30)
    target = sqlite3.connect(destination)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()


def _prefix(project_key: str) -> str:
    return f"mlh/{project_key}/registry"

