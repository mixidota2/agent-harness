"""Runの投入、実行先との状態照合、固定Evaluatorによる検証、再試行。"""

import json
import platform
import shutil
import socket
import time
from collections.abc import Mapping
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mlh.evaluation.script_scoring import parse_score_document
from mlh.evaluation.tabular_scoring import (
    EVALUATOR_VERSION,
    UnverifiableArtifactError,
    score_predictions,
)
from mlh.experiments.adoption_rules import ensure_final_confirmation
from mlh.experiments.run_lifecycle import UNSETTLED, ensure_transition
from mlh.experiments.run_spec import parse_run_spec, run_spec_digest, with_default_parameters
from mlh.infra.file_store import read_document, read_table, write_json
from mlh.infra.scoring_process import run_scoring_script
from mlh.models.dataset import DatasetRole
from mlh.models.errors import ConflictError, MlhError
from mlh.models.evaluation import EvaluationProtocol, ProtocolRole, Score, VerifiedResult
from mlh.models.experiment import Attempt, AttemptStatus, Run, RunStatus
from mlh.models.job import ArtifactManifest, JobHandle, JobSpec, JobState
from mlh.use_cases.budget_tracking import ensure_budget
from mlh.use_cases.project import Project

_ATTEMPT_STATUS_BY_JOB_STATE = {
    JobState.SUCCEEDED: AttemptStatus.SUCCEEDED,
    JobState.FAILED: AttemptStatus.FAILED,
    JobState.TIMED_OUT: AttemptStatus.TIMED_OUT,
}
_REPORTED_METRICS_FILE = "metrics.json"


def submit_run(
    project: Project,
    raw_spec: Mapping[str, Any],
    *,
    replicate: bool = False,
    wait: bool = True,
) -> tuple[Run, bool]:
    """Runを登録して起動する。

    同じ条件のRunが既にあれば、起動せずに既存のRunを返す。replicateを指定すると、
    同じ条件の独立した再現実験として新しいRunを作る。
    戻り値の2番目は、新しいRunを作ったかどうかを表す。
    """
    spec = parse_run_spec(raw_spec)
    candidate = project.registry.get_candidate(spec.candidate_id)
    if candidate.code_removed_at is not None:
        raise MlhError(
            f"Candidate {candidate.id} のコードは `mlh cleanup` で削除済みのため、"
            "新しいRunを実行できません"
        )
    spec = with_default_parameters(spec, candidate.default_parameters)

    protocol = project.registry.get_protocol(spec.evaluation_protocol_id)
    if protocol.scoring_script is None and protocol.evaluator_version != EVALUATOR_VERSION:
        raise MlhError(
            f"EvaluationProtocol {protocol.id} はEvaluator {protocol.evaluator_version} に固定"
            f"されており、現行の {EVALUATOR_VERSION} では採点できません。"
            "新しいIDでProtocolを登録してください"
        )
    if protocol.role == ProtocolRole.HOLDOUT:
        ensure_final_confirmation(
            spec,
            [
                project.registry.get_run(acceptance.run_id)
                for acceptance in project.registry.list_acceptances()
            ],
        )
    if spec.train_dataset_id is not None:
        dataset = project.registry.get_dataset(spec.train_dataset_id)
        if dataset.role != DatasetRole.TRAIN:
            raise MlhError(
                f"DatasetSnapshot {dataset.id} は {dataset.role} であり、学習側へ渡せません"
            )
    project.job_backend(spec.execution.backend)

    spec_digest = run_spec_digest(spec)
    # 同じ条件のRunを別のプロセスが投入している間は、その投入が終わるのを待つ。
    with project.files.launch_lock(spec_digest):
        if replicate or not project.registry.find_runs_by_spec(spec_digest):
            ensure_budget(project, runs=1, backend=project.job_backend(spec.execution.backend))
        run, attempt = project.registry.create_run(
            spec, spec_digest, replicate=replicate, environment=_environment()
        )
        if attempt is not None:
            _launch(project, run, attempt)
    return (wait_for_run(project, run.id) if wait else sync_run(project, run.id)), (
        attempt is not None
    )


def retry_run(
    project: Project, run_id: str, *, declare_lost: bool = False, wait: bool = True
) -> Run:
    """失敗したRunを、同じRunの新しいAttemptとして再試行する。

    状態がunknownのRunは、declare_lostを指定した場合だけ、照合できなかったAttemptを
    打ち切って再試行する。
    """
    run = sync_run(project, run_id)
    if run.status == RunStatus.UNKNOWN:
        if not declare_lost:
            raise MlhError(
                f"Run {run.id} は実行状態を確認できていません。ジョブが動いていないことを"
                "確かめたうえで --declare-lost を指定してください"
            )
        reason = "実行状態を照合できないまま、指示により打ち切りました"
        attempt = project.registry.latest_attempt(run.id)
        project.registry.finish_attempt(attempt.id, AttemptStatus.UNKNOWN, failure_reason=reason)
        run = _change_status(project, run, RunStatus.FAILED, reason)
    if run.status != RunStatus.FAILED:
        raise MlhError(
            f"Run {run.id} は {run.status} のため再試行できません。"
            "再試行できるのは failed のRunです"
        )
    ensure_budget(project, backend=project.job_backend(run.spec.execution.backend))
    with project.files.launch_lock(run.spec_digest):
        attempt = project.registry.start_retry(run.id, _environment())
        if attempt is None:
            raise ConflictError(f"Run {run.id} の再試行を、別の処理が先に始めました")
        _launch(project, project.registry.get_run(run.id), attempt)
    return wait_for_run(project, run.id) if wait else project.registry.get_run(run.id)


def cancel_run(project: Project, run_id: str, *, settle_seconds: float = 5.0) -> Run:
    """実行中のジョブを中止し、中止が反映された状態を返す。"""
    run = sync_run(project, run_id)
    if run.status != RunStatus.RUNNING:
        raise MlhError(f"Run {run.id} は {run.status} のため中止できません")
    attempt = project.registry.latest_attempt(run.id)
    backend = project.job_backend(attempt.job_backend)
    handle = _job_handle(project, attempt)
    if handle is None:
        raise MlhError(f"Run {run.id} のジョブを実行先で確認できないため、中止できません")
    backend.cancel(handle)
    deadline = time.monotonic() + settle_seconds
    while run.status == RunStatus.RUNNING and time.monotonic() < deadline:
        time.sleep(min(backend.poll_seconds, settle_seconds))
        run = sync_run(project, run_id)
    return run


def wait_for_run(project: Project, run_id: str) -> Run:
    """ジョブの終了と検証が済むか、実行状態を確認できなくなるまで待つ。

    待っている間に `mlh stop` で停止が要求されたら、待つのをやめる。このマシンで動いている
    ジョブは中止し、それ以外のジョブは実行先で動かしたままにする。
    """
    began = time.time()
    while True:
        run = sync_run(project, run_id)
        # verifyingは、別のプロセスが採点している最中にだけ見える。
        if run.status not in (RunStatus.RUNNING, RunStatus.VERIFYING):
            return run
        if project.files.stop_requested_after(began):
            if run.status == RunStatus.RUNNING and runs_on_this_machine(run):
                return cancel_run(project, run_id)
            return run
        attempt = project.registry.latest_attempt(run.id)
        time.sleep(project.job_backend(attempt.job_backend).poll_seconds)


def runs_on_this_machine(run: Run) -> bool:
    """Runのジョブが、このマシンの資源を使って動くものかを返す。"""
    return run.spec.execution.backend.startswith("local")


def sync_unsettled_runs(project: Project) -> list[Run]:
    """照合または検証が残っている全Runについて、実行先の状態を取り込む。"""
    return [sync_run(project, run.id) for run in project.registry.list_runs(statuses=UNSETTLED)]


def sync_run(project: Project, run_id: str) -> Run:
    """実行先の状態を取り込み、ジョブが成功していれば固定Evaluatorで検証する。

    別のプロセスが同じRunの状態を先に進めた場合は、そのプロセスが記録した状態を返す。
    """
    try:
        return _sync(project, run_id)
    except ConflictError:
        return project.registry.get_run(run_id)


def _sync(project: Project, run_id: str) -> Run:
    run = project.registry.get_run(run_id)
    if run.status not in UNSETTLED:
        return run
    attempt = project.registry.latest_attempt(run.id)
    backend = project.job_backend(attempt.job_backend)
    handle = _job_handle(project, attempt)
    if handle is None:
        if project.files.launch_in_progress(run.spec_digest):
            return run
        if run.status == RunStatus.RUNNING:
            run = _change_status(
                project,
                run,
                RunStatus.UNKNOWN,
                "実行先でジョブを確認できません。投入が完了する前に処理が止まった可能性があります",
            )
        return run
    log_path = project.files.job_log_path(run.id, attempt.number)

    if run.status in (RunStatus.RUNNING, RunStatus.UNKNOWN):
        status = backend.status(handle)
        if status.state == JobState.RUNNING:
            if run.status == RunStatus.UNKNOWN:
                run = _change_status(project, run, RunStatus.RUNNING, None)
            return run
        if status.state == JobState.UNKNOWN:
            if run.status == RunStatus.RUNNING:
                run = _change_status(project, run, RunStatus.UNKNOWN, status.detail)
            return run
        project.registry.finish_attempt(
            attempt.id,
            _ATTEMPT_STATUS_BY_JOB_STATE[status.state],
            exit_code=status.exit_code,
            started_at=status.started_at,
            ended_at=status.ended_at,
            failure_reason=status.detail,
        )
        backend.save_log(handle, log_path)
        if status.state != JobState.SUCCEEDED:
            _discard_working_files(project, attempt)
            return _change_status(
                project, run, RunStatus.FAILED, f"{status.detail}（ログ: {log_path}）"
            )
        run = _change_status(project, run, RunStatus.VERIFYING, None)

    return _verify(project, run, attempt, handle)


def _launch(project: Project, run: Run, attempt: Attempt) -> None:
    """Registryへ登録済みのAttemptのジョブを投入し、外部ジョブIDを保存する。"""
    spec = run.spec
    backend = project.job_backend(spec.execution.backend)
    try:
        candidate = project.registry.get_candidate(spec.candidate_id)
        attempt_dir = project.files.attempt_dir(run.id, attempt.number)
        code_dir = attempt_dir / "code"
        output_dir = attempt_dir / "output"
        params_file = attempt_dir / "params.json"
        project.files.checkout_code(candidate.code_digest, code_dir)
        write_json(params_file, {"seed": spec.seed, "parameters": dict(spec.parameters)})

        train_dataset_dir, train_dataset_digest = None, None
        if spec.train_dataset_id is not None:
            dataset = project.registry.get_dataset(spec.train_dataset_id)
            train_dataset_dir = project.files.verify_dataset(dataset.id, dataset.content_digest)
            train_dataset_digest = dataset.content_digest
        # イメージの名前が指す内容は後から変わりうるため、投入時の内容を特定して記録する。
        image = spec.execution.image
        if image is not None:
            image = backend.pin_image(image)
            project.registry.add_attempt_environment(attempt.id, {"image": image})
        resources = backend.describe_resources()
        if resources:
            project.registry.add_attempt_environment(attempt.id, resources)
        handle = backend.submit(
            JobSpec(
                job_id=attempt.id,
                command=spec.execution.command,
                image=image,
                code_dir=code_dir,
                params_file=params_file,
                train_dataset_dir=train_dataset_dir,
                train_dataset_digest=train_dataset_digest,
                network=spec.execution.network,
                output_dir=output_dir,
                environment={
                    "MLH_RUN_ID": run.id,
                    "MLH_ATTEMPT_ID": attempt.id,
                    "MLH_SEED": str(spec.seed),
                },
                timeout_seconds=spec.execution.timeout_seconds,
                job_dir=_job_dir(project, attempt),
                log_path=project.files.job_log_path(run.id, attempt.number),
            )
        )
        project.registry.set_attempt_job(attempt.id, handle.external_id)
    except (MlhError, OSError) as error:
        reason = f"ジョブを投入できませんでした: {error}"
        project.registry.finish_attempt(attempt.id, AttemptStatus.FAILED, failure_reason=reason)
        _change_status(project, run, RunStatus.FAILED, reason)


def _verify(project: Project, run: Run, attempt: Attempt, handle: JobHandle) -> Run:
    """Artifactを回収して採点する。採点できなければ、理由を残してinvalidにする。"""
    protocol = project.registry.get_protocol(run.spec.evaluation_protocol_id)
    manifest = project.job_backend(attempt.job_backend).collect(
        handle, project.files.attempt_dir(run.id, attempt.number) / "output"
    )
    write_json(
        project.files.attempt_dir(run.id, attempt.number) / "artifact_manifest.json",
        [asdict(file) for file in manifest.files],
    )
    try:
        labels_dir = project.files.verify_dataset(
            protocol.labels.dataset_id, protocol.label_snapshot_digest
        )
        if protocol.scoring_script is None:
            score = _score_table(protocol, manifest, labels_dir)
        else:
            score = _score_with_script(
                project, protocol, manifest, labels_dir, run.id, attempt.number
            )
    except MlhError as error:
        _discard_working_files(project, attempt)
        return _change_status(project, run, RunStatus.INVALID, str(error))

    _discard_working_files(project, attempt)
    project.registry.record_verification(
        VerifiedResult(
            run_id=run.id,
            attempt_id=attempt.id,
            evaluation_protocol_id=protocol.id,
            metric_name=protocol.metric.name,
            value=score.value,
            fold_values=dict(score.fold_values),
            row_count=score.row_count,
            evaluator_version=(
                EVALUATOR_VERSION
                if protocol.scoring_script is None
                else f"scoring-script:{protocol.scoring_script.code_digest[:12]}"
            ),
            reported_metrics=_reported_metrics(manifest.root / _REPORTED_METRICS_FILE),
            evaluated_at=datetime.now(UTC).isoformat(timespec="seconds"),
        )
    )
    return project.registry.get_run(run.id)


def _score_table(
    protocol: EvaluationProtocol, manifest: ArtifactManifest, labels_dir: Path
) -> Score:
    """予測の表を、正解ラベルの表と突き合わせて採点する。"""
    if protocol.evaluator_version != EVALUATOR_VERSION:
        raise UnverifiableArtifactError(
            f"Protocolが固定するEvaluator {protocol.evaluator_version} が現行の"
            f" {EVALUATOR_VERSION} と異なります"
        )
    if protocol.predictions is None or protocol.labels.file is None:
        raise UnverifiableArtifactError(
            f"EvaluationProtocol {protocol.id} に、予測の表と正解ラベルの表の指定がありません"
        )
    if not manifest.has(protocol.predictions.file):
        raise UnverifiableArtifactError(
            f"予測Artifact {protocol.predictions.file} が出力されていません"
        )
    return score_predictions(
        protocol,
        read_table(labels_dir / protocol.labels.file),
        read_table(manifest.root / protocol.predictions.file),
    )


def _score_with_script(
    project: Project,
    protocol: EvaluationProtocol,
    manifest: ArtifactManifest,
    labels_dir: Path,
    run_id: str,
    attempt_number: int,
) -> Score:
    """Protocolの登録時に固定した採点スクリプトで、Runの出力を採点する。"""
    script = protocol.scoring_script
    assert script is not None
    missing = [name for name in protocol.required_artifacts if not manifest.has(name)]
    if missing:
        raise UnverifiableArtifactError(
            f"採点に必要なArtifactが出力されていません: {', '.join(missing)}"
        )
    outcome = run_scoring_script(
        script,
        project.files.verify_scoring_script(script.code_digest),
        manifest.root,
        labels_dir,
        project.files.attempt_dir(run_id, attempt_number) / "scoring",
    )
    if outcome.failure is not None:
        raise UnverifiableArtifactError(
            f"採点スクリプトが結果を返しませんでした: {outcome.failure}（ログ: {outcome.log_path}）"
        )
    return parse_score_document(outcome.score_document)


def _discard_working_files(project: Project, attempt: Attempt) -> None:
    """終了したAttemptの、コードBundleとDatasetSnapshotから作り直せるファイルを削除する。

    手元のコードの複製と、実行先へ置いたコード・設定・出力が対象である。
    手元へ回収した出力とログは残す。削除に失敗しても、Runの結果には影響させない。
    """
    shutil.rmtree(project.files.attempt_dir(attempt.run_id, attempt.number) / "code", True)
    try:
        project.job_backend(attempt.job_backend).discard_staging(attempt.id)
    except MlhError:
        pass


def _reported_metrics(path: Path) -> dict[str, Any]:
    """候補コードが出力した参考値を読む。読めない場合は空として扱う。"""
    if not path.is_file():
        return {}
    try:
        content = read_document(path)
        json.dumps(content)
    except (MlhError, TypeError, ValueError):
        return {}
    return dict(content) if isinstance(content, Mapping) else {}


def _change_status(project: Project, run: Run, new: RunStatus, reason: str | None) -> Run:
    ensure_transition(run.status, new)
    if not project.registry.change_run_status(run.id, expected=run.status, new=new, reason=reason):
        raise ConflictError(
            f"Run {run.id} の状態が別の処理によって変更されました。状態を確認し直してください"
        )
    return project.registry.get_run(run.id)


def _job_dir(project: Project, attempt: Attempt) -> Path:
    return project.files.attempt_dir(attempt.run_id, attempt.number) / "job"


def _job_handle(project: Project, attempt: Attempt) -> JobHandle | None:
    """Attemptのジョブを指すハンドルを返す。実行先にジョブがなければNoneを返す。"""
    if attempt.external_job_id is not None:
        return JobHandle(attempt.job_backend, attempt.external_job_id)
    # 外部ジョブIDの保存前に処理が止まった場合は、AttemptのIDから実行先のジョブを探す。
    handle = project.job_backend(attempt.job_backend).locate(attempt.id, _job_dir(project, attempt))
    if handle is not None:
        project.registry.set_attempt_job(attempt.id, handle.external_id)
    return handle


def _environment() -> dict[str, str]:
    return {
        "hostname": socket.gethostname(),
        "platform": platform.platform(),
        "mlh_python": platform.python_version(),
    }

