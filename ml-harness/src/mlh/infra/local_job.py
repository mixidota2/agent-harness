"""このマシンでジョブを実行するJob Backend。

投入したコマンドは、このモジュールを `python -m` で起動した監視プロセスの下で動く。
監視プロセスが終了状態を `result.json` に残すため、投入したCLIが途中で終了しても、
後から状態を照合できる。

監視プロセスは、起動から終了までジョブのディレクトリのロックを持ち続ける。
プロセスが消えるとOSがロックを外すため、照会側はロックを取れるかどうかで
監視プロセスが動いているかを判定する。
"""

import fcntl
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mlh.infra.container_registry import resolve_image_digest
from mlh.infra.file_store import build_manifest
from mlh.models.errors import MlhError
from mlh.models.job import (
    ArtifactManifest,
    JobHandle,
    JobSpec,
    JobState,
    JobStatus,
)

_JOB_FILE = "job.json"
_RESULT_FILE = "result.json"
_LOCK_FILE = "runner.lock"
_CANCEL_FILE = "cancel_requested"

# コンテナの中で、コード・設定・学習データ・出力先を置く場所。
_CONTAINER_CODE_DIR = "/mlh/code"
_CONTAINER_PARAMS_FILE = "/mlh/params.json"
_CONTAINER_TRAIN_DIR = "/mlh/train"
_CONTAINER_OUTPUT_DIR = "/mlh/output"


class LocalProcessJobBackend:
    """コマンドをこのマシンのプロセスとして直接実行する。

    コマンドは `mlh` と同じOSユーザーの権限で動くため、ファイルへのアクセスを制限しない。
    """

    name = "local-process"
    poll_seconds = 0.2

    def describe_resources(self) -> dict[str, str]:
        return {}

    def pin_image(self, image: str) -> str:
        raise MlhError(f"Job Backend {self.name} はコンテナイメージを使いません")

    def submit(self, spec: JobSpec) -> JobHandle:
        handle = JobHandle(self.name, str(spec.job_dir))
        job_file = spec.job_dir / _JOB_FILE
        if job_file.exists():
            return handle
        spec.job_dir.mkdir(parents=True, exist_ok=True)
        spec.output_dir.mkdir(parents=True, exist_ok=True)
        job_file.write_text(
            json.dumps(
                {
                    "job_id": spec.job_id,
                    "timeout_seconds": spec.timeout_seconds,
                    "output_dir": str(spec.output_dir),
                    "log_path": str(spec.log_path),
                    **self._launch(spec),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        # 投入側でロックを取ってから監視プロセスへ引き継ぎ、ロックのない時間を作らない。
        with (spec.job_dir / _LOCK_FILE).open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            subprocess.Popen(
                [sys.executable, "-m", "mlh.infra.local_job", str(spec.job_dir)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                pass_fds=(lock.fileno(),),
            )
        return handle

    def _launch(self, spec: JobSpec) -> dict[str, Any]:
        """監視プロセスが実行するコマンドと、その実行環境を返す。"""
        if not spec.network:
            raise MlhError(
                f"Job Backend {self.name} は、ネットワークへの接続を止めて実行できません。"
                "execution.network: false は backend: local で使ってください"
            )
        environment = {
            **spec.environment,
            "MLH_PARAMS_FILE": str(spec.params_file),
            "MLH_OUTPUT_DIR": str(spec.output_dir),
        }
        if spec.train_dataset_dir is not None:
            environment["MLH_TRAIN_DATASET_DIR"] = str(spec.train_dataset_dir)
        return {
            "command": list(spec.command),
            "working_dir": str(spec.code_dir),
            "environment": environment,
            "stop_command": None,
        }

    def status(self, handle: JobHandle) -> JobStatus:
        job_dir = Path(handle.external_id)
        result = _read_result(job_dir)
        if result is None and _runner_holds_lock(job_dir):
            return JobStatus(JobState.RUNNING)
        # 監視プロセスの生存確認の直前に終了した場合に備え、結果を読み直す。
        result = result or _read_result(job_dir)
        if result is None:
            return JobStatus(
                JobState.UNKNOWN,
                detail="監視プロセスが終了状態を残さずに停止したため、実行結果を確認できません",
            )
        if result["timed_out"]:
            state, detail = JobState.TIMED_OUT, "タイムアウトしました"
        elif result["error"] or result["exit_code"] != 0:
            state = JobState.FAILED
            detail = result["error"] or f"終了コード {result['exit_code']} で終了しました"
        else:
            state, detail = JobState.SUCCEEDED, None
        return JobStatus(
            state=state,
            exit_code=result["exit_code"],
            started_at=result["started_at"],
            ended_at=result["ended_at"],
            detail=detail,
        )

    def cancel(self, handle: JobHandle) -> None:
        """中止の要求を残す。監視プロセスが要求を読み、コマンドを止める。"""
        (Path(handle.external_id) / _CANCEL_FILE).touch()

    def collect(self, handle: JobHandle, output_dir: Path) -> ArtifactManifest:
        """コマンドがoutput_dirへ直接書いたArtifactの一覧を返す。"""
        return build_manifest(output_dir)

    def save_log(self, handle: JobHandle, log_path: Path) -> None:
        """監視プロセスがログをlog_pathへ直接書くため、何もしない。"""

    def discard_staging(self, job_id: str) -> None:
        """実行先へ置いたファイルがないため、何もしない。"""

    def locate(self, job_id: str, job_dir: Path) -> JobHandle | None:
        return JobHandle(self.name, str(job_dir)) if (job_dir / _JOB_FILE).exists() else None


class LocalContainerJobBackend(LocalProcessJobBackend):
    """コマンドをこのマシンのDockerコンテナの中で実行する。

    コンテナへ渡すのは、コード・設定・学習データ（読み取り専用）と出力先だけである。
    評価用の正解ラベルを含め、それ以外のホストのファイルはコンテナから見えない。
    """

    name = "local"

    def __init__(self, resolve_image: Callable[[str], str] = resolve_image_digest) -> None:
        self._resolve_image = resolve_image

    def pin_image(self, image: str) -> str:
        """レジストリのdigestを返す。レジストリにないイメージは、このマシンにあるイメージのIDを返す。"""
        try:
            return self._resolve_image(image)
        except MlhError as registry_error:
            try:
                inspected = subprocess.run(
                    ["docker", "image", "inspect", "--format", "{{.Id}}", image],
                    capture_output=True,
                    text=True,
                    check=False,
                )
            except OSError as error:
                raise MlhError(f"dockerを実行できません: {error}") from error
            if inspected.returncode != 0:
                raise MlhError(
                    f"イメージ {image} を特定できません。レジストリからも取得できず"
                    f"（{registry_error}）、このマシンにもありません"
                ) from registry_error
            return inspected.stdout.strip()

    def _launch(self, spec: JobSpec) -> dict[str, Any]:
        if spec.image is None:
            raise MlhError(f"Job Backend {self.name} には execution.image が必要です")
        # Attempt IDはML Projectごとに振るため、ジョブの場所を加えてマシン内で一意にする。
        suffix = hashlib.sha256(str(spec.job_dir).encode()).hexdigest()[:8]
        container = f"mlh-{spec.job_id}-{suffix}"
        environment = {
            **spec.environment,
            "MLH_PARAMS_FILE": _CONTAINER_PARAMS_FILE,
            "MLH_OUTPUT_DIR": _CONTAINER_OUTPUT_DIR,
        }
        mounts = [
            f"{spec.code_dir}:{_CONTAINER_CODE_DIR}:ro",
            f"{spec.params_file}:{_CONTAINER_PARAMS_FILE}:ro",
            f"{spec.output_dir}:{_CONTAINER_OUTPUT_DIR}",
        ]
        if spec.train_dataset_dir is not None:
            environment["MLH_TRAIN_DATASET_DIR"] = _CONTAINER_TRAIN_DIR
            mounts.append(f"{spec.train_dataset_dir}:{_CONTAINER_TRAIN_DIR}:ro")

        command = ["docker", "run", "--rm", "--name", container]
        if not spec.network:
            command += ["--network", "none"]
        # 出力したファイルの所有者を、mlhを実行するOSユーザーに揃える。
        command += ["--user", f"{os.getuid()}:{os.getgid()}", "--workdir", _CONTAINER_CODE_DIR]
        for mount in mounts:
            command += ["--volume", mount]
        for key, value in environment.items():
            command += ["--env", f"{key}={value}"]
        return {
            "command": [*command, spec.image, *spec.command],
            "working_dir": None,
            "environment": {},
            # dockerコマンドを止めてもコンテナは止まらないため、コンテナを指定して止める。
            "stop_command": ["docker", "rm", "--force", container],
        }


def _read_result(job_dir: Path) -> dict[str, Any] | None:
    try:
        return json.loads((job_dir / _RESULT_FILE).read_text())
    except FileNotFoundError:
        return None


def _runner_holds_lock(job_dir: Path) -> bool:
    try:
        lock = (job_dir / _LOCK_FILE).open("r")
    except FileNotFoundError:
        return False
    with lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        return False


# --- 監視プロセス ---

_CANCEL_POLL_SECONDS = 0.2


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _stop(process: subprocess.Popen[bytes], stop_command: list[str] | None) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()
    if stop_command is not None:
        try:
            subprocess.run(stop_command, capture_output=True, timeout=60, check=False)
        except (OSError, subprocess.TimeoutExpired):
            pass


def _supervise(job_dir: Path) -> None:
    """コマンドを実行し、終了状態を `result.json` へ書く。

    投入側から引き継いだロックは、このプロセスが終了するまで保持される。
    """
    job = json.loads((job_dir / _JOB_FILE).read_text())
    cancel_file = job_dir / _CANCEL_FILE
    result: dict[str, Any] = {
        "exit_code": None,
        "timed_out": False,
        "error": None,
        "started_at": _now(),
        "ended_at": None,
    }
    try:
        log_path = Path(job["log_path"])
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("ab") as log:
            if cancel_file.exists():
                result["error"] = "中止されました"
            else:
                process = subprocess.Popen(
                    job["command"],
                    cwd=job["working_dir"],
                    env={**os.environ, **job["environment"]},
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
                deadline = time.monotonic() + job["timeout_seconds"]
                while True:
                    try:
                        result["exit_code"] = process.wait(timeout=_CANCEL_POLL_SECONDS)
                        break
                    except subprocess.TimeoutExpired:
                        pass
                    if cancel_file.exists():
                        result["error"] = "中止されました"
                    elif time.monotonic() >= deadline:
                        result["timed_out"] = True
                    else:
                        continue
                    _stop(process, job["stop_command"])
                    break
    except OSError as error:
        result["error"] = f"コマンドを起動できません: {error}"
    result["ended_at"] = _now()

    temporary = job_dir / f"{_RESULT_FILE}.tmp"
    temporary.write_text(json.dumps(result, ensure_ascii=False))
    os.replace(temporary, job_dir / _RESULT_FILE)


if __name__ == "__main__":
    _supervise(Path(sys.argv[1]))

