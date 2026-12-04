"""Vertex AI Custom Jobsの設定の検証、ジョブの定義の組み立て、状態の読み替え。"""

from collections.abc import Mapping
from typing import Any

from mlh.models.errors import MlhError
from mlh.models.job import JobSpec, JobState, JobStatus, VertexSettings

DEFAULT_MACHINE_TYPE = "n1-standard-4"
JOB_LABEL = "mlh_job"

# Vertex AIがジョブのコンテナにGCSのバケットを見せる場所。
_GCS_MOUNT = "/gcs"

_RUNNING_STATES = frozenset(
    {
        "JOB_STATE_QUEUED",
        "JOB_STATE_PENDING",
        "JOB_STATE_RUNNING",
        "JOB_STATE_CANCELLING",
        "JOB_STATE_UPDATING",
    }
)


class InvalidVertexSettingsError(MlhError):
    pass


def parse_vertex_settings(raw: Any) -> VertexSettings:
    if not isinstance(raw, Mapping):
        raise InvalidVertexSettingsError("vertex はマッピングで記述してください")
    accelerator = raw.get("accelerator")
    if accelerator is not None and (
        not isinstance(accelerator, Mapping)
        or not isinstance(accelerator.get("type"), str)
        or not isinstance(accelerator.get("count", 1), int)
        or accelerator.get("count", 1) <= 0
    ):
        raise InvalidVertexSettingsError(
            "vertex.accelerator は type と count（正の整数）で指定してください"
        )
    bucket = _required_str(raw, "staging_bucket").removeprefix("gs://").rstrip("/")
    if "/" in bucket:
        raise InvalidVertexSettingsError("vertex.staging_bucket はバケットの名前で指定してください")
    return VertexSettings(
        project_id=_required_str(raw, "project_id"),
        location=_required_str(raw, "location"),
        staging_bucket=bucket,
        machine_type=str(raw.get("machine_type", DEFAULT_MACHINE_TYPE)),
        accelerator_type=accelerator["type"] if accelerator else None,
        accelerator_count=accelerator.get("count", 1) if accelerator else 0,
        service_account=raw.get("service_account"),
    )


def job_label(project_key: str, job_id: str) -> str:
    """ジョブに付ける印。同じクラウドのプロジェクトを使う他のML Projectと区別する鍵を含める。"""
    return f"{project_key}-{job_id}".lower()


def staging_prefix(project_key: str, job_id: str) -> str:
    """バケットの中で、このジョブのコード・設定・学習データ・出力を置く場所。"""
    return f"mlh/{project_key}/{job_id}"


def dataset_prefix(project_key: str, content_digest: str) -> str:
    """バケットの中で、学習データを置く場所。同じ内容の学習データは、複数のジョブで共有する。"""
    return f"mlh/{project_key}/datasets/{content_digest}"


def custom_job_body(
    settings: VertexSettings, spec: JobSpec, label: str, prefix: str, train_prefix: str | None
) -> dict[str, Any]:
    """Custom Jobの定義を組み立てる。

    コンテナは、バケットに置いたコードの場所へ移動してからコマンドを実行する。
    評価用の正解ラベルはバケットに置かないため、コンテナから見えない。
    """
    if spec.image is None:
        raise MlhError("Vertex AIで実行するには execution.image が必要です")
    mount = f"{_GCS_MOUNT}/{settings.staging_bucket}/{prefix}"
    environment = {
        **spec.environment,
        "MLH_PARAMS_FILE": f"{mount}/params.json",
        "MLH_OUTPUT_DIR": f"{mount}/output",
        # コードを置いたバケットへ、Pythonが実行時のキャッシュを書かないようにする。
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    if train_prefix is not None:
        environment["MLH_TRAIN_DATASET_DIR"] = (
            f"{_GCS_MOUNT}/{settings.staging_bucket}/{train_prefix}"
        )

    machine: dict[str, Any] = {"machineType": settings.machine_type}
    if settings.accelerator_type is not None:
        machine["acceleratorType"] = settings.accelerator_type
        machine["acceleratorCount"] = settings.accelerator_count
    job_spec: dict[str, Any] = {
        "workerPoolSpecs": [
            {
                "machineSpec": machine,
                "replicaCount": "1",
                "containerSpec": {
                    "imageUri": spec.image,
                    # バケットには空のフォルダがないため、出力先を作ってからコマンドを実行する。
                    "command": [
                        "sh",
                        "-c",
                        'mkdir -p "$MLH_OUTPUT_DIR" && cd "$0" && exec "$@"',
                        f"{mount}/code",
                    ],
                    "args": list(spec.command),
                    "env": [{"name": name, "value": value} for name, value in environment.items()],
                },
            }
        ],
        "scheduling": {"timeout": f"{spec.timeout_seconds}s"},
    }
    if settings.service_account:
        job_spec["serviceAccount"] = settings.service_account
    return {
        "displayName": f"mlh-{spec.job_id}",
        "labels": {JOB_LABEL: label},
        "jobSpec": job_spec,
    }


def job_status(job: Mapping[str, Any]) -> JobStatus:
    """Custom Jobの状態を、mlhのジョブの状態へ読み替える。"""
    state = job.get("state", "JOB_STATE_UNSPECIFIED")
    started_at, ended_at = job.get("startTime"), job.get("endTime")
    message = (job.get("error") or {}).get("message", "")
    if state in _RUNNING_STATES:
        return JobStatus(JobState.RUNNING)
    if state == "JOB_STATE_SUCCEEDED":
        return JobStatus(JobState.SUCCEEDED, started_at=started_at, ended_at=ended_at)
    if state == "JOB_STATE_EXPIRED" or (
        state == "JOB_STATE_FAILED" and "timeout" in message.lower().replace(" ", "")
    ):
        return JobStatus(
            JobState.TIMED_OUT,
            started_at=started_at,
            ended_at=ended_at,
            detail=f"タイムアウトしました: {message}" if message else "タイムアウトしました",
        )
    if state == "JOB_STATE_FAILED":
        return JobStatus(
            JobState.FAILED,
            started_at=started_at,
            ended_at=ended_at,
            detail=f"Vertex AIのジョブが失敗しました: {message}",
        )
    if state == "JOB_STATE_CANCELLED":
        return JobStatus(
            JobState.FAILED, started_at=started_at, ended_at=ended_at, detail="中止されました"
        )
    return JobStatus(JobState.UNKNOWN, detail=f"Vertex AIのジョブの状態を判定できません: {state}")


def _required_str(raw: Mapping[str, Any], key: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value:
        raise InvalidVertexSettingsError(f"vertex.{key} を指定してください")
    return value

