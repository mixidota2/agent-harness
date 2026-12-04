"""Vertex AI Custom Jobsでジョブを実行するJob Backend。

コード・設定・学習データをGCSのバケットへ置いてからジョブを作り、
ジョブが出力したArtifactをバケットから手元へ回収する。
ジョブには印（ラベル）を付け、手元に投入の記録が残らなかった場合も印から探せるようにする。
"""

import base64
import hashlib
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Protocol

from mlh.execution.vertex_job_definition import (
    JOB_LABEL,
    custom_job_body,
    dataset_prefix,
    job_label,
    job_status,
    parse_vertex_settings,
    staging_prefix,
)
from mlh.infra.container_registry import resolve_image_digest
from mlh.infra.file_store import build_manifest
from mlh.models.errors import MlhError
from mlh.models.job import (
    ArtifactManifest,
    JobHandle,
    JobSpec,
    JobState,
    JobStatus,
    VertexSettings,
)

_LOG_LINES = 500
_LOG_PAGES = 5


class VertexError(MlhError):
    pass


class VertexApi(Protocol):
    """Vertex AIとCloud Loggingの操作。失敗はVertexErrorで知らせる。"""

    def create_job(self, body: Mapping[str, Any]) -> Mapping[str, Any]: ...
    def find_jobs(self, label: str) -> list[Mapping[str, Any]]: ...
    def get_job(self, name: str) -> Mapping[str, Any] | None: ...
    def cancel_job(self, name: str) -> None: ...
    def read_log(self, name: str) -> list[str]: ...


class StagingBucket(Protocol):
    def upload(self, source: Path, prefix: str) -> None: ...
    def download(self, prefix: str, destination: Path) -> None: ...

    def checksums(self, prefix: str) -> dict[str, str]:
        """prefix配下のファイルの相対パスと、内容のMD5（base64）を返す。"""
        ...

    def delete(self, prefix: str) -> None: ...


class VertexJobBackend:
    """設定の読み込みと、Google Cloudへの接続は、最初にジョブを扱うときに行う。"""

    name = "vertex"
    poll_seconds = 15.0

    def __init__(
        self,
        read_settings: Callable[[], Any],
        read_project_key: Callable[[], str],
        connect: Callable[[VertexSettings], tuple[VertexApi, StagingBucket]] | None = None,
        resolve_image: Callable[[str], str] = resolve_image_digest,
    ) -> None:
        self._resolve_image = resolve_image
        self._read_settings = read_settings
        self._read_project_key = read_project_key
        self._connect = connect or _connect_google_cloud
        self._connection: tuple[VertexSettings, VertexApi, StagingBucket] | None = None

    def _connected(self) -> tuple[VertexSettings, VertexApi, StagingBucket]:
        if self._connection is None:
            raw = self._read_settings()
            if raw is None:
                raise VertexError(
                    "mlh.yaml に vertex がありません。プロジェクト・ロケーション・"
                    "ステージング用バケットを記述してください"
                )
            settings = parse_vertex_settings(raw)
            self._connection = (settings, *self._connect(settings))
        return self._connection

    def describe_resources(self) -> dict[str, str]:
        settings, _, _ = self._connected()
        resources = {"machine_type": settings.machine_type}
        if settings.accelerator_type is not None:
            resources["accelerator"] = f"{settings.accelerator_type} x{settings.accelerator_count}"
        if settings.service_account:
            resources["service_account"] = settings.service_account
        return resources

    def pin_image(self, image: str) -> str:
        return self._resolve_image(image)

    def submit(self, spec: JobSpec) -> JobHandle:
        settings, api, bucket = self._connected()
        if not spec.network:
            raise VertexError(
                "Vertex AIのジョブは、ネットワークへの接続を止めて実行できません。"
                "execution.network: false は backend: local で使ってください"
            )
        project_key = self._read_project_key()
        label = job_label(project_key, spec.job_id)
        existing = api.find_jobs(label)
        if existing:
            return JobHandle(self.name, existing[0]["name"])

        prefix = staging_prefix(project_key, spec.job_id)
        bucket.upload(spec.code_dir, f"{prefix}/code")
        bucket.upload(spec.params_file, f"{prefix}/params.json")
        train_prefix = None
        if spec.train_dataset_dir is not None and spec.train_dataset_digest is not None:
            train_prefix = dataset_prefix(project_key, spec.train_dataset_digest)
            _stage_shared_dataset(bucket, spec.train_dataset_dir, train_prefix)
        job = api.create_job(custom_job_body(settings, spec, label, prefix, train_prefix))
        return JobHandle(self.name, job["name"])

    def discard_staging(self, job_id: str) -> None:
        """ジョブごとに置いたコード・設定・出力を削除する。共有する学習データは残す。"""
        _, _, bucket = self._connected()
        bucket.delete(staging_prefix(self._read_project_key(), job_id))

    def locate(self, job_id: str, job_dir: Path) -> JobHandle | None:
        _, api, _ = self._connected()
        jobs = api.find_jobs(job_label(self._read_project_key(), job_id))
        return JobHandle(self.name, jobs[0]["name"]) if jobs else None

    def status(self, handle: JobHandle) -> JobStatus:
        """照会に失敗した場合は、成功・失敗を決めずにUNKNOWNを返す。"""
        try:
            _, api, _ = self._connected()
            job = api.get_job(handle.external_id)
        except MlhError as error:
            return JobStatus(JobState.UNKNOWN, detail=f"Vertex AIへ照会できません: {error}")
        if job is None:
            return JobStatus(
                JobState.UNKNOWN, detail=f"Vertex AIにジョブ {handle.external_id} がありません"
            )
        return job_status(job)

    def cancel(self, handle: JobHandle) -> None:
        _, api, _ = self._connected()
        api.cancel_job(handle.external_id)

    def collect(self, handle: JobHandle, output_dir: Path) -> ArtifactManifest:
        _, api, bucket = self._connected()
        job = api.get_job(handle.external_id)
        if job is None:
            raise VertexError(f"Vertex AIにジョブ {handle.external_id} がありません")
        bucket.download(f"{_staging_prefix_of(job)}/output", output_dir)
        return build_manifest(output_dir)

    def save_log(self, handle: JobHandle, log_path: Path) -> None:
        """ログを取得できない場合は、その理由をログの代わりに書く。"""
        log_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            _, api, _ = self._connected()
            lines = api.read_log(handle.external_id)
        except MlhError as error:
            lines = [f"ログを取得できませんでした: {error}"]
        log_path.write_text("\n".join([f"Vertex AI job: {handle.external_id}", *lines]) + "\n")


def _stage_shared_dataset(bucket: StagingBucket, source: Path, prefix: str) -> None:
    """学習データを、バケットに同じ内容がなければ置く。

    バケットの内容が手元と違う場合（置いている途中で止まった、ジョブが書き換えた）は、置き直す。
    """
    expected = {
        path.relative_to(source).as_posix(): _md5_base64(path)
        for path in sorted(item for item in source.rglob("*") if item.is_file())
    }
    if bucket.checksums(prefix) == expected:
        return
    bucket.delete(prefix)
    bucket.upload(source, prefix)


def _md5_base64(path: Path) -> str:
    digest = hashlib.md5(usedforsecurity=False)
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1 << 20), b""):
            digest.update(chunk)
    return base64.b64encode(digest.digest()).decode()


def _staging_prefix_of(job: Mapping[str, Any]) -> str:
    """ジョブに付けた印から、バケットの中の置き場所を求める。"""
    label = job.get("labels", {}).get(JOB_LABEL, "")
    project_key, _, job_id = label.partition("-")
    if not project_key or not job_id:
        raise VertexError(f"ジョブ {job.get('name')} に mlh の印がありません")
    return staging_prefix(project_key, job_id)


# --- Google Cloudへの接続 ---


def _connect_google_cloud(settings: VertexSettings) -> tuple[VertexApi, StagingBucket]:
    try:
        import google.auth
        from google.auth.transport.requests import AuthorizedSession
        from google.cloud import storage
    except ImportError as error:
        raise VertexError(
            "Vertex AIを使うためのライブラリがありません。"
            "`mlh[vertex]` を追加でインストールしてください"
        ) from error
    try:
        credentials, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-platform"]
        )
    except Exception as error:
        raise VertexError(f"Google Cloudの認証情報を取得できません: {error}") from error
    session = AuthorizedSession(credentials)
    session.headers["x-goog-user-project"] = settings.project_id
    client = storage.Client(project=settings.project_id, credentials=credentials)
    return _RestVertexApi(settings, session), _GcsBucket(client.bucket(settings.staging_bucket))


class _RestVertexApi:
    def __init__(self, settings: VertexSettings, session: Any) -> None:
        self._session = session
        self._project_id = settings.project_id
        self._base = f"https://{settings.location}-aiplatform.googleapis.com/v1"
        self._parent = f"projects/{settings.project_id}/locations/{settings.location}"

    def _request(self, method: str, url: str, **kwargs: Any) -> Any:
        try:
            response = self._session.request(method, url, timeout=60, **kwargs)
        except Exception as error:
            raise VertexError(f"{method} {url} に失敗しました: {error}") from error
        if response.status_code == 404:
            return None
        if response.status_code >= 400:
            raise VertexError(
                f"{method} {url} が {response.status_code} を返しました: {response.text[:500]}"
            )
        return response.json()

    def create_job(self, body: Mapping[str, Any]) -> Mapping[str, Any]:
        job = self._request("POST", f"{self._base}/{self._parent}/customJobs", json=dict(body))
        if job is None:
            raise VertexError("Vertex AIのジョブを作成できませんでした")
        return job

    def find_jobs(self, label: str) -> list[Mapping[str, Any]]:
        response = self._request(
            "GET",
            f"{self._base}/{self._parent}/customJobs",
            params={"filter": f'labels.{JOB_LABEL}="{label}"'},
        )
        return list((response or {}).get("customJobs", []))

    def get_job(self, name: str) -> Mapping[str, Any] | None:
        return self._request("GET", f"{self._base}/{name}")

    def cancel_job(self, name: str) -> None:
        self._request("POST", f"{self._base}/{name}:cancel", json={})

    def read_log(self, name: str) -> list[str]:
        """ジョブの作成以降のログを、新しいものから最大で `_LOG_LINES` 行読み、古い順に返す。"""
        job = self.get_job(name) or {}
        conditions = [
            'resource.type="ml_job"',
            f'resource.labels.job_id="{name.rsplit("/", 1)[-1]}"',
        ]
        if job.get("createTime"):
            conditions.append(f'timestamp>="{job["createTime"]}"')
        lines: list[str] = []
        page_token = None
        # 検索が長引くと、結果のないページと続きのトークンだけが返ることがある。
        for _ in range(_LOG_PAGES):
            response = self._request(
                "POST",
                "https://logging.googleapis.com/v2/entries:list",
                json={
                    "resourceNames": [f"projects/{self._project_id}"],
                    "filter": " AND ".join(conditions),
                    "orderBy": "timestamp desc",
                    "pageSize": _LOG_LINES,
                    **({"pageToken": page_token} if page_token else {}),
                },
            )
            for entry in (response or {}).get("entries", []):
                payload = entry.get("textPayload") or (entry.get("jsonPayload") or {}).get(
                    "message"
                )
                if payload:
                    lines.append(str(payload).rstrip("\n"))
            page_token = (response or {}).get("nextPageToken")
            if not page_token or len(lines) >= _LOG_LINES:
                break
        return list(reversed(lines[:_LOG_LINES]))


class _GcsBucket:
    def __init__(self, bucket: Any) -> None:
        self._bucket = bucket

    def upload(self, source: Path, prefix: str) -> None:
        try:
            if source.is_file():
                self._bucket.blob(prefix).upload_from_filename(str(source))
                return
            for path in sorted(item for item in source.rglob("*") if item.is_file()):
                name = f"{prefix}/{path.relative_to(source).as_posix()}"
                self._bucket.blob(name).upload_from_filename(str(path))
        except Exception as error:
            raise VertexError(
                f"gs://{self._bucket.name}/{prefix} へ書き込めません: {error}"
            ) from error

    def checksums(self, prefix: str) -> dict[str, str]:
        try:
            return {
                blob.name[len(prefix) + 1 :]: blob.md5_hash
                for blob in self._bucket.list_blobs(prefix=f"{prefix}/")
                if not blob.name.endswith("/")
            }
        except Exception as error:
            raise VertexError(
                f"gs://{self._bucket.name}/{prefix} を一覧できません: {error}"
            ) from error

    def delete(self, prefix: str) -> None:
        try:
            for blob in list(self._bucket.list_blobs(prefix=f"{prefix}/")):
                blob.delete()
        except Exception as error:
            raise VertexError(
                f"gs://{self._bucket.name}/{prefix} を削除できません: {error}"
            ) from error

    def download(self, prefix: str, destination: Path) -> None:
        try:
            destination.mkdir(parents=True, exist_ok=True)
            for blob in self._bucket.list_blobs(prefix=f"{prefix}/"):
                relative = blob.name[len(prefix) + 1 :]
                if not relative or relative.endswith("/"):
                    continue
                target = destination / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                blob.download_to_filename(str(target))
        except Exception as error:
            raise VertexError(
                f"gs://{self._bucket.name}/{prefix} から読み出せません: {error}"
            ) from error

