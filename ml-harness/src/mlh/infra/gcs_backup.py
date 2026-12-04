"""GCSのバケットへの、RegistryとコードBundleの複製の保存と読み出し。"""

from pathlib import Path
from typing import Any, Protocol

from mlh.models.errors import MlhError


class BackupError(MlhError):
    pass


class BackupConflictError(BackupError):
    """複製先が、手元の把握している版から別の書き込みによって進んでいる。"""


class BackupStore(Protocol):
    def upload_file(self, source: Path, name: str, *, expected_generation: int | None) -> int:
        """ファイルを上げ、新しい版の番号を返す。

        expected_generationが0のときは複製先にまだないこと、正の数のときは複製先がその版で
        あることを条件にする。Noneのときは条件を付けない。
        条件に合わなければBackupConflictErrorを出す。
        """
        ...

    def download_file(self, name: str, destination: Path) -> int | None:
        """ファイルを読み出し、その版の番号を返す。複製先になければNoneを返す。"""
        ...

    def list_directories(self, prefix: str) -> set[str]:
        """prefix直下にあるディレクトリの名前を返す。"""
        ...

    def upload_directory(self, source: Path, prefix: str) -> None: ...
    def download_directory(self, prefix: str, destination: Path) -> None: ...


class GcsBackupStore:
    """Google Cloudへの接続は、最初の操作のときに行う。"""

    def __init__(self, project_id: str, bucket: str) -> None:
        self._project_id = project_id
        self._bucket_name = bucket
        self._bucket: Any = None

    def _connected(self) -> Any:
        if self._bucket is None:
            try:
                from google.cloud import storage
            except ImportError as error:
                raise BackupError(
                    "GCSを使うためのライブラリがありません。"
                    "`mlh[vertex]` を追加でインストールしてください"
                ) from error
            try:
                self._bucket = storage.Client(project=self._project_id).bucket(self._bucket_name)
            except Exception as error:
                raise BackupError(f"Google Cloudへ接続できません: {error}") from error
        return self._bucket

    def upload_file(self, source: Path, name: str, *, expected_generation: int | None) -> int:
        from google.api_core.exceptions import PreconditionFailed

        blob = self._connected().blob(name)
        try:
            blob.upload_from_filename(str(source), if_generation_match=expected_generation)
        except PreconditionFailed as error:
            raise BackupConflictError(
                f"gs://{self._bucket_name}/{name} は、別の書き込みによって更新されています"
            ) from error
        except Exception as error:
            raise BackupError(
                f"gs://{self._bucket_name}/{name} へ書き込めません: {error}"
            ) from error
        return int(blob.generation)

    def download_file(self, name: str, destination: Path) -> int | None:
        try:
            blob = self._connected().get_blob(name)
            if blob is None:
                return None
            destination.parent.mkdir(parents=True, exist_ok=True)
            blob.download_to_filename(str(destination))
            return int(blob.generation)
        except BackupError:
            raise
        except Exception as error:
            raise BackupError(
                f"gs://{self._bucket_name}/{name} から読み出せません: {error}"
            ) from error

    def list_directories(self, prefix: str) -> set[str]:
        try:
            iterator = self._connected().list_blobs(prefix=f"{prefix}/", delimiter="/")
            list(iterator)
            return {item[len(prefix) + 1 :].rstrip("/") for item in iterator.prefixes}
        except BackupError:
            raise
        except Exception as error:
            raise BackupError(
                f"gs://{self._bucket_name}/{prefix} を一覧できません: {error}"
            ) from error

    def upload_directory(self, source: Path, prefix: str) -> None:
        try:
            bucket = self._connected()
            for path in sorted(item for item in source.rglob("*") if item.is_file()):
                name = f"{prefix}/{path.relative_to(source).as_posix()}"
                bucket.blob(name).upload_from_filename(str(path))
        except BackupError:
            raise
        except Exception as error:
            raise BackupError(
                f"gs://{self._bucket_name}/{prefix} へ書き込めません: {error}"
            ) from error

    def download_directory(self, prefix: str, destination: Path) -> None:
        try:
            for blob in self._connected().list_blobs(prefix=f"{prefix}/"):
                relative = blob.name[len(prefix) + 1 :]
                if not relative or relative.endswith("/"):
                    continue
                target = destination / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                blob.download_to_filename(str(target))
        except BackupError:
            raise
        except Exception as error:
            raise BackupError(
                f"gs://{self._bucket_name}/{prefix} から読み出せません: {error}"
            ) from error

