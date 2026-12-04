"""検証済みのRunを出発点にしたAlphaEvolveの探索と、生成されたProgramの評価・記録。"""

import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from typing import Any

from mlh.alphaevolve.program_exchange import (
    evaluation_payload,
    parse_connection,
    program_payload,
    program_source,
    require_evolve_block,
    service_metric_name,
)
from mlh.experiments.run_comparison import rank_by_metric
from mlh.models.errors import ConflictError, MlhError
from mlh.models.evaluation import EvaluationProtocol, ProtocolRole, VerifiedResult
from mlh.models.experiment import Candidate, Run, RunStatus
from mlh.models.search import CampaignStatus, SearchCampaign, SearchOutcome
from mlh.use_cases import run_execution
from mlh.use_cases.budget_tracking import ensure_budget
from mlh.use_cases.project import Project

CAMPAIGN_KIND = "alphaevolve"
_LOG_TAIL_CHARACTERS = 2000


@dataclass(frozen=True)
class SearchSummary:
    campaign: SearchCampaign
    protocol: EvaluationProtocol
    seed: tuple[Run, VerifiedResult]
    ranking: tuple[tuple[Run, VerifiedResult], ...]
    unscored_runs: tuple[Run, ...]


def start_search(
    project: Project,
    campaign_id: str,
    seed_run_id: str,
    evolve_file: str,
    *,
    max_programs: int,
    problem_description: str,
    concurrency: int = 1,
    idle_timeout_seconds: int = 300,
) -> SearchCampaign:
    """seed_run_idのCandidateをSeed Programとして探索を開始し、終了まで評価を続ける。

    AlphaEvolveが書き換えるのは、Candidateのコードのうちevolve_fileの、印で示した範囲だけである。
    生成されたProgramは、evolve_fileを差し替えた新しいCandidateとして保存し、
    seed_run_idと同じ設定・学習データ・Evaluation ProtocolのRunとして評価する。
    concurrencyは、同時に評価するProgramの数。
    """
    definition = project.files.read_project_definition()
    if "alphaevolve" not in definition:
        raise MlhError(
            f"{project.files.project_definition_path} に alphaevolve がありません。"
            "接続先を記述してください"
        )
    connection = parse_connection(definition["alphaevolve"])
    if max_programs <= 0:
        raise MlhError("評価するProgramの数は正の整数で指定してください")
    if concurrency <= 0:
        raise MlhError("同時に評価するProgramの数は正の整数で指定してください")
    if project.registry.find_campaign(campaign_id) is not None:
        raise ConflictError(f"SearchCampaign {campaign_id} は登録済みです")
    ensure_budget(project, runs=max_programs, alphaevolve_programs=max_programs)

    seed_run = project.registry.get_run(seed_run_id)
    seed_result = project.registry.find_verified_result(seed_run_id)
    if seed_run.status != RunStatus.VERIFIED or seed_result is None:
        raise MlhError(
            f"Run {seed_run_id} は {seed_run.status} です。"
            "探索の出発点にできるのは verified のRunだけです"
        )
    seed_candidate = project.registry.get_candidate(seed_run.spec.candidate_id)
    seed_source = project.files.read_bundle_text(seed_candidate.code_digest, evolve_file)
    require_evolve_block(evolve_file, seed_source)
    protocol = project.registry.get_protocol(seed_run.spec.evaluation_protocol_id)
    if protocol.role == ProtocolRole.HOLDOUT:
        raise MlhError(
            f"Run {seed_run_id} は最終確認用のEvaluation Protocol {protocol.id} のRunです。"
            "探索の評価には、モデル選択用のProtocolのRunを出発点にしてください"
        )

    campaign = project.registry.add_campaign(
        campaign_id,
        CAMPAIGN_KIND,
        seed_run_id,
        {
            "evolve_file": evolve_file,
            "max_programs": max_programs,
            "concurrency": concurrency,
            "problem_description": problem_description,
            "project_id": connection.project_id,
            "engine": connection.engine,
            "session_user": connection.session_user,
            "location": connection.location,
            "models": list(connection.models),
            "service_metric": service_metric_name(protocol.metric),
        },
    )

    return _control_search(
        project,
        campaign,
        seed_run,
        seed_candidate,
        protocol,
        lambda evaluate, should_stop: project.alphaevolve.run_search(
            connection,
            {
                "title": campaign_id,
                "problem_description": problem_description,
                "program_language": "python",
                # AlphaEvolveはSeed ProgramもProgramの数に含めるため、1件分を足す。
                "run_settings": {"max_programs": max_programs + 1, "concurrency": concurrency},
                "generation_settings": {"models": list(connection.models)},
            },
            program_payload(
                evolve_file, seed_source, evaluation_payload(protocol.metric, seed_result.value)
            ),
            evaluate,
            max_programs_evaluated=max_programs,
            concurrency=concurrency,
            idle_timeout_seconds=idle_timeout_seconds,
            on_created=lambda name: project.registry.set_campaign_external_id(campaign_id, name),
            should_stop=should_stop,
        ),
    )


def resume_search(
    project: Project,
    campaign_id: str,
    *,
    concurrency: int = 1,
    idle_timeout_seconds: int = 300,
) -> SearchCampaign:
    """途中で止まった探索につなぎ直し、残りのProgramの評価を続ける。

    評価済みのProgramはRegistryのRunをそのまま使う。AlphaEvolveの側で探索が終了または
    失敗している場合は、再開できない。
    """
    campaign = project.registry.get_campaign(campaign_id)
    if campaign.kind != CAMPAIGN_KIND:
        raise MlhError(f"SearchCampaign {campaign_id} はAlphaEvolveの探索ではありません")
    if campaign.external_id is None:
        raise MlhError(
            f"SearchCampaign {campaign_id} は、AlphaEvolveの側に探索が作られる前に止まっています。"
            "新しいIDで `mlh alphaevolve start` を実行してください"
        )
    if concurrency <= 0:
        raise MlhError("同時に評価するProgramの数は正の整数で指定してください")
    definition = project.files.read_project_definition()
    if "alphaevolve" not in definition:
        raise MlhError(f"{project.files.project_definition_path} に alphaevolve がありません")
    connection = parse_connection(definition["alphaevolve"])

    seed_run = project.registry.get_run(campaign.seed_run_id)
    seed_candidate = project.registry.get_candidate(seed_run.spec.candidate_id)
    protocol = project.registry.get_protocol(seed_run.spec.evaluation_protocol_id)
    external_id = campaign.external_id
    requested = int(campaign.settings["max_programs"])

    def evaluated_count() -> int:
        return len(
            {link.external_program for link in project.registry.list_campaign_runs(campaign_id)}
        )

    # 止まったときに実行中だったRunがあれば、先に結果を取り込む。
    run_execution.sync_unsettled_runs(project)
    pending = project.registry.list_pending_programs(campaign_id)
    if not pending and evaluated_count() >= requested:
        raise MlhError(
            f"SearchCampaign {campaign_id} は、指定した数（{requested} 件）のProgramを評価済みです"
        )
    project.registry.reopen_campaign(campaign_id)

    # 前回、受け取ったまま結果を返していないProgramを、先に評価して返す。AlphaEvolveは、
    # 渡したProgramの結果が返るまで、次のProgramを生成しないことがある。
    unreturned = 0
    for program in pending:
        evaluation = _evaluate_program(
            project,
            campaign,
            seed_run,
            seed_candidate,
            protocol,
            campaign.settings["evolve_file"],
            program,
            lambda: False,
        )
        try:
            accepted = project.alphaevolve.return_evaluation(
                connection, external_id, program, evaluation
            )
        except Exception:
            accepted = False
        unreturned += 0 if accepted else 1
        project.registry.remove_pending_program(campaign_id, str(program.get("name", "")))

    remaining = requested - evaluated_count()
    if remaining <= 0:
        project.registry.finish_campaign(
            campaign_id,
            CampaignStatus.FINISHED,
            f"指定 {requested} 件のうち、Runとして評価 {evaluated_count()} 件。"
            f"前回受け取ったままだった {len(pending)} 件を評価して返した"
            + (f"（うち {unreturned} 件はAlphaEvolveが受け付けなかった）" if unreturned else ""),
        )
        return project.registry.get_campaign(campaign_id)
    return _control_search(
        project,
        project.registry.get_campaign(campaign_id),
        seed_run,
        seed_candidate,
        protocol,
        lambda evaluate, should_stop: project.alphaevolve.resume_search(
            connection,
            external_id,
            evaluate,
            max_programs_evaluated=remaining,
            concurrency=concurrency,
            idle_timeout_seconds=idle_timeout_seconds,
            should_stop=should_stop,
        ),
    )


def _control_search(
    project: Project,
    campaign: SearchCampaign,
    seed_run: Run,
    seed_candidate: Candidate,
    protocol: EvaluationProtocol,
    run_controller: Callable[
        [Callable[[Mapping[str, Any]], Mapping[str, Any]], Callable[[], bool]], SearchOutcome
    ],
) -> SearchCampaign:
    """Controllerを動かし、終了したら探索の状態を記録する。

    run_controllerは、Programを評価する関数と、停止が要求されたかを返す関数を受け取って、
    Controllerを動かす。
    """
    evolve_file = campaign.settings["evolve_file"]
    lock_key = controller_lock_key(campaign.id)
    if project.files.launch_in_progress(lock_key):
        raise ConflictError(
            f"SearchCampaign {campaign.id} のControllerを、別のmlhのプロセスが動かしています"
        )
    began = time.time()

    def should_stop() -> bool:
        return project.files.stop_requested_after(began)

    # 評価は複数のスレッドから呼ばれるため、スレッドごとにRegistryへの接続を持つ。
    per_thread = threading.local()
    in_flight = _InFlight()

    def evaluate(program: Mapping[str, Any]) -> Mapping[str, Any]:
        if not hasattr(per_thread, "project"):
            per_thread.project = project.with_own_registry()
        # 受け取ったProgramを記録する。結果を返す前に止まった場合、再開のときに評価して返す。
        per_thread.project.registry.add_pending_program(campaign.id, program)
        if should_stop():
            raise SearchStopped
        with in_flight:
            evaluation = _evaluate_program(
                per_thread.project,
                campaign,
                seed_run,
                seed_candidate,
                protocol,
                evolve_file,
                program,
                should_stop,
            )
        # 停止のために中止した評価の結果を、Programの評価としてAlphaEvolveへ返さない。
        if should_stop():
            raise SearchStopped
        per_thread.project.registry.remove_pending_program(
            campaign.id, str(program.get("name", ""))
        )
        return evaluation

    try:
        with project.files.launch_lock(lock_key):
            outcome = run_controller(evaluate, should_stop)
    except MlhError as error:
        in_flight.wait_until_idle()
        project.registry.finish_campaign(campaign.id, CampaignStatus.FAILED, str(error))
        raise
    # AlphaEvolveは指定より多くProgramを生成することがあり、Controllerの終了時に評価の途中の
    # ものが残る。そのRunを記録し終えてから、探索の終了を記録する。
    in_flight.wait_until_idle()
    evaluated = len(project.registry.list_campaign_runs(campaign.id))
    requested = int(campaign.settings["max_programs"])
    project.registry.finish_campaign(
        campaign.id,
        CampaignStatus.FINISHED if evaluated >= requested else CampaignStatus.STOPPED,
        f"指定 {requested} 件のうち、Runとして評価 {evaluated} 件。"
        f"今回のControllerが取得 {outcome.programs_generated} 件、"
        f"AlphaEvolveへ結果を返したもの {outcome.programs_evaluated} 件"
        + ("。残りは `mlh alphaevolve resume` で続けられる" if evaluated < requested else ""),
    )
    return project.registry.get_campaign(campaign.id)


class SearchStopped(Exception):
    """停止の要求を受けて、Programの評価をやめた。

    公式のControllerは、評価の例外を記録して結果を返さないため、このProgramは評価済みにならない。
    """


def controller_lock_key(campaign_id: str) -> str:
    """探索のControllerが動いている間、保持するロックの名前。"""
    return f"campaign-{campaign_id}"


class _InFlight:
    """評価の途中のProgramの数を数え、0になるのを待てるようにする。"""

    def __init__(self) -> None:
        self._count = 0
        self._changed = threading.Condition()

    def __enter__(self) -> None:
        with self._changed:
            self._count += 1

    def __exit__(self, *_: object) -> None:
        with self._changed:
            self._count -= 1
            self._changed.notify_all()

    def wait_until_idle(self) -> None:
        with self._changed:
            self._changed.wait_for(lambda: self._count == 0)


def summarize_search(project: Project, campaign_id: str) -> SearchSummary:
    """探索で評価したRunを、出発点のRunとあわせて指標のよい順に並べる。"""
    campaign = project.registry.get_campaign(campaign_id)
    seed_run = project.registry.get_run(campaign.seed_run_id)
    seed_result = project.registry.find_verified_result(seed_run.id)
    if seed_result is None:
        raise MlhError(f"Run {seed_run.id} の検証済みスコアがRegistryにありません")
    protocol = project.registry.get_protocol(seed_run.spec.evaluation_protocol_id)

    scored, unscored = [], []
    for run_id in dict.fromkeys(
        link.run_id for link in project.registry.list_campaign_runs(campaign_id)
    ):
        run = project.registry.get_run(run_id)
        result = project.registry.find_verified_result(run_id)
        if result is None:
            unscored.append(run)
        else:
            scored.append((run, result))
    return SearchSummary(
        campaign=campaign,
        protocol=protocol,
        seed=(seed_run, seed_result),
        ranking=tuple(rank_by_metric(scored, protocol.metric.direction)),
        unscored_runs=tuple(unscored),
    )


def _evaluate_program(
    project: Project,
    campaign: SearchCampaign,
    seed_run: Run,
    seed_candidate: Candidate,
    protocol: EvaluationProtocol,
    evolve_file: str,
    program: Mapping[str, Any],
    should_stop: Callable[[], bool],
) -> Mapping[str, Any]:
    """Programを1つ評価する。評価できない場合も例外を出さず、理由を添えた評価結果を返す。

    公式のControllerは、評価の例外を記録するだけで結果を返さないため、
    理由をAlphaEvolveへ伝えるには評価結果として返す必要がある。
    """
    program_name = str(program.get("name", ""))
    try:
        source = program_source(program, evolve_file)
        code_digest = project.files.store_code_bundle_with(
            seed_candidate.code_digest, {evolve_file: source}
        )
        candidate = project.registry.find_candidate_by_code(
            seed_candidate.approach_id, code_digest
        ) or project.registry.add_candidate(
            f"{campaign.id}-{code_digest[:8]}",
            seed_candidate.approach_id,
            code_digest,
            dict(seed_candidate.default_parameters),
            f"AlphaEvolveの探索 {campaign.id} が生成したProgram",
            None,
        )
        spec = asdict(seed_run.spec)
        spec["candidate_id"] = candidate.id
        spec["execution"]["command"] = list(spec["execution"]["command"])
        run, created = run_execution.submit_run(project, spec)
        if not created and run.status == RunStatus.FAILED:
            # 前回の停止や障害で途中になったRunは、同じRunの新しいAttemptでやり直す。
            run = run_execution.retry_run(project, run.id)
        # 停止のために評価を切り上げたProgramは、評価済みとして数えない。
        if not should_stop():
            project.registry.add_campaign_run(campaign.id, run.id, program_name)
    except MlhError as error:
        return evaluation_payload(protocol.metric, None, [("mlh_error", str(error))])

    result = project.registry.find_verified_result(run.id)
    if run.status == RunStatus.VERIFIED and result is not None:
        return evaluation_payload(protocol.metric, result.value)
    insights = [("run_status", f"{run.status}: {run.status_reason or ''}")]
    attempts = project.registry.list_attempts(run.id)
    if attempts:
        log = project.files.job_log_path(run.id, attempts[-1].number)
        if log.is_file():
            insights.append(("log_tail", log.read_text(errors="replace")[-_LOG_TAIL_CHARACTERS:]))
    return evaluation_payload(protocol.metric, None, insights)

