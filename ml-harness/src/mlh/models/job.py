"""ジョブの投入・照会・結果回収で受け渡すデータ構造と、Job Backendの契約。"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol


class JobState(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class JobSpec:
    """job_idはAttemptのIDで、同じjob_idの再投入はジョブを二重に起動しない。

    コード・設定・学習データ・出力先をコマンドへ見せる場所は、Job Backendが決める。
    environmentには、場所に依らない値だけを入れる。
    """

    job_id: str
    command: tuple[str, ...]
    image: str | None
    code_dir: Path
    params_file: Path
    train_dataset_dir: Path | None
    train_dataset_digest: str | None
    output_dir: Path
    network: bool
    environment: Mapping[str, str]
    timeout_seconds: int
    job_dir: Path
    log_path: Path


@dataclass(frozen=True)
class JobHandle:
    backend: str
    external_id: str


@dataclass(frozen=True)
class JobStatus:
    """UNKNOWNは、実行先の状態を確認できず成功・失敗を決められないことを表す。"""

    state: JobState
    exit_code: int | None = None
    started_at: str | None = None
    ended_at: str | None = None
    detail: str | None = None


@dataclass(frozen=True)
class ArtifactFile:
    path: str
    sha256: str
    size: int


@dataclass(frozen=True)
class ArtifactManifest:
    """rootはArtifactを回収したローカルのディレクトリ。"""

    root: Path
    files: tuple[ArtifactFile, ...]

    def has(self, path: str) -> bool:
        return any(file.path == path for file in self.files)


@dataclass(frozen=True)
class VertexSettings:
    """Vertex AI Custom Jobsでジョブを実行するための、ML Projectごとの設定。

    staging_bucketは、コード・設定・学習データ・出力を置くGCSのバケット。
    """

    project_id: str
    location: str
    staging_bucket: str
    machine_type: str
    accelerator_type: str | None
    accelerator_count: int
    service_account: str | None


class JobBackend(Protocol):
    """poll_secondsは、ジョブの終了を待つときに状態を照会する間隔。"""

    name: str
    poll_seconds: float

    def submit(self, spec: JobSpec) -> JobHandle:
        """ジョブを投入する。同じjob_idのジョブが既にあれば、起動せずにそのジョブを返す。"""
        ...

    def describe_resources(self) -> Mapping[str, str]:
        """ジョブを動かすマシンの種類など、使用量の集計に使う実行資源の記録を返す。"""
        ...

    def pin_image(self, image: str) -> str:
        """イメージの名前が今指している内容を特定し、その内容を指す参照を返す。"""
        ...

    def locate(self, job_id: str, job_dir: Path) -> JobHandle | None:
        """投入の記録が手元に残っていないジョブを、job_idから探す。"""
        ...

    def status(self, handle: JobHandle) -> JobStatus: ...
    def cancel(self, handle: JobHandle) -> None: ...

    def collect(self, handle: JobHandle, output_dir: Path) -> ArtifactManifest:
        """ジョブが出力したArtifactを、output_dirに揃えて一覧を返す。"""
        ...

    def save_log(self, handle: JobHandle, log_path: Path) -> None:
        """終了したジョブのログを、log_pathに揃える。"""
        ...

    def discard_staging(self, job_id: str) -> None:
        """終了したジョブのために実行先へ置いた、作り直せるファイルを削除する。"""
        ...

