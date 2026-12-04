"""ML Project直下の `.mlh/` へのファイル保存と読み出し。"""

import csv
import fcntl
import fnmatch
import hashlib
import json
import os
import secrets
import shutil
import tempfile
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import yaml

from mlh.models.errors import ConflictError, MlhError, NotFoundError
from mlh.models.job import ArtifactFile, ArtifactManifest

STORE_DIR_NAME = ".mlh"
PROJECT_DEFINITION_FILE = "mlh.yaml"

# コードBundleに含めない、実行のたびに変わるファイルと保存先自身。
CODE_EXCLUDES = (
    ".git",
    STORE_DIR_NAME,
    ".venv",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    "*.pyc",
)


# 採点スクリプトの固定に含めないファイル。テストを直しても、評価条件が変わった扱いにしない。
SCORING_EXCLUDES = (*CODE_EXCLUDES, "test_*.py", "*_test.py", "tests", "conftest.py")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def digest_tree(root: Path, excludes: Sequence[str] = ()) -> str:
    """ディレクトリ配下の相対パスと内容から、Content Digestを計算する。"""
    digest = hashlib.sha256()
    for path in sorted(_iter_files(root, excludes)):
        digest.update(f"{path.relative_to(root).as_posix()}\0{sha256_file(path)}\n".encode())
    return digest.hexdigest()


def _iter_files(root: Path, excludes: Sequence[str]) -> Iterator[Path]:
    def excluded(name: str) -> bool:
        return any(fnmatch.fnmatch(name, pattern) for pattern in excludes)

    for directory, subdirectories, files in os.walk(root):
        subdirectories[:] = [name for name in subdirectories if not excluded(name)]
        for name in files:
            if not excluded(name):
                yield Path(directory) / name


class ProjectFiles:
    """データSnapshot・コードBundle・Attemptごとの作業ディレクトリを保存する。"""

    def __init__(self, project_root: Path) -> None:
        self.project_root = project_root.resolve()
        self._store = self.project_root / STORE_DIR_NAME

    @property
    def registry_path(self) -> Path:
        return self._store / "registry.sqlite"

    def is_initialized(self) -> bool:
        return self.registry_path.exists()

    def create_store(self) -> None:
        self._store.mkdir(parents=True, exist_ok=True)
        # Registryと保存物はローカルの実験記録であり、ML ProjectのGit管理に含めない。
        (self._store / ".gitignore").write_text("*\n")

    # --- データSnapshot ---

    def dataset_dir(self, dataset_id: str) -> Path:
        return self._store / "datasets" / dataset_id

    def store_dataset(self, dataset_id: str, source: Path) -> str:
        """ファイルまたはディレクトリを複製して保存し、Content Digestを返す。"""
        if not source.exists():
            raise NotFoundError(f"データが見つかりません: {source}")
        destination = self.dataset_dir(dataset_id)
        if destination.exists():
            raise ConflictError(f"DatasetSnapshot {dataset_id} の保存先が既に存在します")
        if source.is_dir():
            shutil.copytree(source, destination)
        else:
            destination.mkdir(parents=True)
            shutil.copy2(source, destination / source.name)
        return digest_tree(destination)

    def verify_dataset(self, dataset_id: str, expected_digest: str) -> Path:
        """保存したデータが登録時から変わっていないことを確かめ、その場所を返す。"""
        directory = self.dataset_dir(dataset_id)
        if not directory.is_dir():
            raise MlhError(f"DatasetSnapshot {dataset_id} の保存データが失われています")
        if digest_tree(directory) != expected_digest:
            raise MlhError(f"DatasetSnapshot {dataset_id} の保存データが登録時から変わっています")
        return directory

    # --- コードBundle ---

    def _bundle_dir(self, code_digest: str) -> Path:
        return self._store / "candidates" / code_digest

    def store_code_bundle(self, source: Path) -> str:
        """実装のディレクトリを不変のコードBundleとして保存し、Content Digestを返す。"""
        if not source.is_dir():
            raise NotFoundError(f"実装のディレクトリが見つかりません: {source}")
        code_digest = digest_tree(source, CODE_EXCLUDES)
        destination = self._bundle_dir(code_digest)
        if not destination.exists():
            shutil.copytree(source, destination, ignore=shutil.ignore_patterns(*CODE_EXCLUDES))
        return code_digest

    def checkout_code(self, code_digest: str, destination: Path) -> None:
        """保存時と同じ内容であることを確かめてから、コードBundleを作業先へ複製する。"""
        bundle = self._bundle_dir(code_digest)
        if not bundle.is_dir() or digest_tree(bundle) != code_digest:
            raise MlhError(
                f"コードBundle {code_digest[:12]} が失われたか、保存時から変わっています"
            )
        shutil.copytree(bundle, destination)

    def read_bundle_document(self, code_digest: str, relative_path: str) -> Any:
        return read_document(self._bundle_file(code_digest, relative_path))

    def read_bundle_text(self, code_digest: str, relative_path: str) -> str:
        return self._bundle_file(code_digest, relative_path).read_text()

    def _bundle_file(self, code_digest: str, relative_path: str) -> Path:
        bundle = self._bundle_dir(code_digest).resolve()
        path = (bundle / relative_path).resolve()
        if not path.is_relative_to(bundle) or not path.is_file():
            raise NotFoundError(f"コードBundleに {relative_path} がありません")
        return path

    def store_code_bundle_with(self, code_digest: str, replacements: Mapping[str, str]) -> str:
        """既存のコードBundleの一部のファイルを差し替えた、新しいコードBundleを保存する。"""
        for relative_path in replacements:
            self._bundle_file(code_digest, relative_path)
        with tempfile.TemporaryDirectory() as directory:
            variant = Path(directory) / "code"
            self.checkout_code(code_digest, variant)
            for relative_path, content in replacements.items():
                (variant / relative_path).write_text(content)
            return self.store_code_bundle(variant)

    def export_code(self, code_digest: str, destination: Path) -> list[str]:
        """コードBundleのファイルをdestinationへ書き出し、書き出したファイルの相対パスを返す。

        destinationにある同じ名前のファイルは上書きし、それ以外のファイルは変更しない。
        """
        bundle = self._bundle_dir(code_digest)
        if not bundle.is_dir() or digest_tree(bundle) != code_digest:
            raise MlhError(
                f"コードBundle {code_digest[:12]} が失われたか、保存時から変わっています"
            )
        shutil.copytree(bundle, destination, dirs_exist_ok=True)
        return sorted(
            path.relative_to(bundle).as_posix() for path in bundle.rglob("*") if path.is_file()
        )

    # --- 採点スクリプト ---

    def scoring_script_dir(self, code_digest: str) -> Path:
        return self._store / "scoring_scripts" / code_digest

    def store_scoring_script(self, source: Path, kit_file: Path) -> str:
        """採点スクリプトのファイルまたはディレクトリを複製して固定し、Content Digestを返す。

        kit_fileは、採点の入出力の型を定義した部品。スクリプトが同じ名前のファイルを
        持っていなければ、一緒に固定する。
        """
        if not source.exists():
            raise NotFoundError(f"採点スクリプトが見つかりません: {source}")
        with tempfile.TemporaryDirectory(dir=self._store) as directory:
            staged = Path(directory) / "script"
            if source.is_dir():
                shutil.copytree(source, staged, ignore=shutil.ignore_patterns(*SCORING_EXCLUDES))
            else:
                staged.mkdir()
                shutil.copy2(source, staged / source.name)
            if not (staged / kit_file.name).exists():
                shutil.copy2(kit_file, staged / kit_file.name)
            code_digest = digest_tree(staged, SCORING_EXCLUDES)
            destination = self.scoring_script_dir(code_digest)
            if not destination.exists():
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(staged), destination)
        return code_digest

    def verify_scoring_script(self, code_digest: str) -> Path:
        """採点スクリプトが登録時から変わっていないことを確かめ、その場所を返す。"""
        directory = self.scoring_script_dir(code_digest)
        # 実行時にできるキャッシュは、スクリプトの内容に含めない。
        if not directory.is_dir() or digest_tree(directory, SCORING_EXCLUDES) != code_digest:
            raise MlhError(
                f"採点スクリプト {code_digest[:12]} が失われたか、登録時から変わっています"
            )
        return directory

    # --- worktree ---

    def worktree_dir(self, branch: str) -> Path:
        """branchのworktreeを置く場所。`.mlh/` の中にあるため、ML ProjectのGit管理に含まれない。"""
        return self._store / "worktrees" / branch.replace("/", "-")

    # --- ML Projectの定義 ---

    @property
    def project_definition_path(self) -> Path:
        """データの取得範囲など、Gitで管理するML Projectの定義。"""
        return self.project_root / PROJECT_DEFINITION_FILE

    def read_project_definition(self) -> dict[str, Any]:
        path = self.project_definition_path
        if not path.exists():
            return {}
        definition = read_document(path)
        if not isinstance(definition, dict):
            raise MlhError(f"{path} はマッピングで記述してください")
        return definition

    # --- ML Projectごとの設定 ---

    def project_key(self) -> str:
        """このML Projectを、同じクラウドのプロジェクトを使う他のML Projectと区別する鍵。

        最初に必要になったときに作り、以後は同じ値を返す。
        """
        settings = self.read_settings()
        if "project_key" not in settings:
            settings["project_key"] = secrets.token_hex(4)
            self.write_settings(settings)
        return settings["project_key"]

    def read_settings(self) -> dict[str, Any]:
        path = self._store / "settings.json"
        return json.loads(path.read_text()) if path.exists() else {}

    def write_settings(self, settings: Mapping[str, Any]) -> None:
        write_json(self._store / "settings.json", dict(settings))

    # --- 複製 ---

    @contextmanager
    def backup_lock(self) -> Iterator[None]:
        """Registryの複製と取り込みを、このマシンの中で1つずつ行うためのロック。"""
        self._store.mkdir(parents=True, exist_ok=True)
        with (self._store / "backup.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def registry_change_counter(self) -> int | None:
        """Registryのファイルが持つ、書き込みのたびに増える番号を返す。"""
        try:
            with self.registry_path.open("rb") as file:
                file.seek(24)
                return int.from_bytes(file.read(4), "big")
        except FileNotFoundError:
            return None

    def replace_registry(self, source: Path) -> None:
        shutil.copy2(source, self.registry_path.with_suffix(".incoming"))
        os.replace(self.registry_path.with_suffix(".incoming"), self.registry_path)

    def code_bundle_digests(self) -> set[str]:
        directory = self._store / "candidates"
        return (
            {path.name for path in directory.iterdir() if path.is_dir()}
            if directory.is_dir()
            else set()
        )

    def bundle_dir(self, code_digest: str) -> Path:
        return self._bundle_dir(code_digest)

    def restore_dataset(self, dataset_id: str, source: Path, expected_digest: str) -> None:
        """sourceの内容がexpected_digestと一致する場合だけ、DatasetSnapshotの保存先へ置く。"""
        destination = self.dataset_dir(dataset_id)
        if destination.is_dir() and digest_tree(destination) == expected_digest:
            return
        if not source.exists():
            raise NotFoundError(f"データが見つかりません: {source}")
        with tempfile.TemporaryDirectory(dir=self._store) as directory:
            staged = Path(directory) / dataset_id
            if source.is_dir():
                shutil.copytree(source, staged)
            else:
                staged.mkdir()
                shutil.copy2(source, staged / source.name)
            if digest_tree(staged) != expected_digest:
                raise MlhError(
                    f"{source} の内容が、登録済みのDatasetSnapshot {dataset_id} と一致しません"
                )
            shutil.rmtree(destination, ignore_errors=True)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(staged), destination)

    # --- 削除 ---

    def code_bundle_size(self, code_digest: str) -> int:
        return _tree_size(self._bundle_dir(code_digest))

    def remove_code_bundle(self, code_digest: str) -> None:
        shutil.rmtree(self._bundle_dir(code_digest), ignore_errors=True)

    def run_output_size(self, run_id: str) -> int:
        return sum(_tree_size(directory) for directory in self._run_output_dirs(run_id))

    def remove_run_outputs(self, run_id: str) -> None:
        """Runの全Attemptの出力を削除する。ログは残す。"""
        for directory in self._run_output_dirs(run_id):
            shutil.rmtree(directory, ignore_errors=True)

    def _run_output_dirs(self, run_id: str) -> list[Path]:
        return sorted((self._store / "runs" / run_id).glob("attempt-*/output"))

    # --- 停止の要求 ---

    def request_stop(self) -> None:
        """実行中のmlhのコマンドへ、停止を要求する。要求した時刻を残す。"""
        (self._store / "stop_requested").write_text(repr(time.time()))

    def stop_requested_after(self, moment: float) -> bool:
        """momentより後に、停止が要求されたかを返す。"""
        try:
            return float((self._store / "stop_requested").read_text()) > moment
        except (FileNotFoundError, ValueError):
            return False

    # --- 投入中の印 ---

    @contextmanager
    def launch_lock(self, key: str) -> Iterator[None]:
        """keyのRunを登録してジョブを投入し終えるまで保持するロック。

        プロセスが途中で止まると、OSがロックを外す。
        """
        directory = self._store / "launching"
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / f"{key}.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def launch_in_progress(self, key: str) -> bool:
        """keyのRunを、いずれかのプロセスが投入している最中かを返す。"""
        try:
            lock = (self._store / "launching" / f"{key}.lock").open("r")
        except FileNotFoundError:
            return False
        with lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            return False

    # --- Attemptの作業ディレクトリ ---

    def attempt_dir(self, run_id: str, attempt_number: int) -> Path:
        return self._store / "runs" / run_id / f"attempt-{attempt_number}"

    def job_log_path(self, run_id: str, attempt_number: int) -> Path:
        return self.attempt_dir(run_id, attempt_number) / "job" / "log.txt"


def _tree_size(root: Path) -> int:
    return sum(path.stat().st_size for path in root.rglob("*") if path.is_file())


def build_manifest(root: Path) -> ArtifactManifest:
    """root配下のファイルの一覧と、それぞれの内容のdigestを返す。"""
    files = sorted(path for path in root.rglob("*") if path.is_file()) if root.is_dir() else []
    return ArtifactManifest(
        root=root,
        files=tuple(
            ArtifactFile(
                path=path.relative_to(root).as_posix(),
                sha256=sha256_file(path),
                size=path.stat().st_size,
            )
            for path in files
        ),
    )


def read_document(path: Path) -> Any:
    """YAMLまたはJSONのファイルを読む。"""
    try:
        return yaml.safe_load(path.read_text())
    except FileNotFoundError as error:
        raise NotFoundError(f"ファイルが見つかりません: {path}") from error
    except yaml.YAMLError as error:
        raise MlhError(f"{path} をYAML/JSONとして読めません: {error}") from error


def read_table(path: Path) -> list[dict[str, str]]:
    with path.open(newline="") as file:
        return list(csv.DictReader(file))


def write_json(path: Path, content: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content, ensure_ascii=False, indent=2, sort_keys=True))

