"""実行中の作業の停止。"""

import time
from dataclasses import dataclass

from mlh.models.errors import MlhError
from mlh.models.experiment import RunStatus
from mlh.models.search import CampaignStatus
from mlh.use_cases import run_execution
from mlh.use_cases.alphaevolve_search import controller_lock_key
from mlh.use_cases.project import Project

_CONTROLLER_SETTLE_SECONDS = 20.0


@dataclass(frozen=True)
class StopSummary:
    """cancelled_run_idsは中止したRun、left_running_run_idsは実行先で動かしたままにしたRun。"""

    cancelled_run_ids: tuple[str, ...]
    left_running_run_ids: tuple[str, ...]
    stopped_campaign_ids: tuple[str, ...]


def stop_activity(project: Project, *, cancel_remote: bool = False) -> StopSummary:
    """実行中の探索と、終了を待っているmlhのコマンドを止める。

    このマシンで動いているジョブは中止する。それ以外のジョブ（Vertex AI）は、cancel_remoteを
    指定した場合だけ中止し、指定しなければ実行先で動かしたままにする。
    止めた探索は `mlh alphaevolve resume` で、中止したRunは `mlh run retry` で続けられる。
    """
    # 停止を要求する前に、動いていた探索を覚えておく。
    # 要求のあとは、Controllerがすぐに状態を記録して、実行中ではなくなるためである。
    running = [
        campaign
        for campaign in project.registry.list_campaigns()
        if campaign.status == CampaignStatus.RUNNING
    ]
    project.files.request_stop()

    cancelled, left = [], []
    for run in run_execution.sync_unsettled_runs(project):
        if run.status != RunStatus.RUNNING:
            continue
        if run_execution.runs_on_this_machine(run) or cancel_remote:
            try:
                run_execution.cancel_run(project, run.id)
            except MlhError:
                # 別のプロセスが先に終了を記録した場合は、そのままにする。
                continue
            cancelled.append(run.id)
        else:
            left.append(run.id)

    # 動いているControllerが、評価を切り上げて探索の状態を記録するのを待つ。
    deadline = time.monotonic() + _CONTROLLER_SETTLE_SECONDS
    while time.monotonic() < deadline and any(
        project.files.launch_in_progress(controller_lock_key(campaign.id)) for campaign in running
    ):
        time.sleep(0.5)
    stopped = []
    for campaign in running:
        current = project.registry.get_campaign(campaign.id)
        if current.status == CampaignStatus.RUNNING and not project.files.launch_in_progress(
            controller_lock_key(campaign.id)
        ):
            # Controllerが状態を記録せずに終わっていた探索を、止まったものとして記録する。
            project.registry.finish_campaign(
                campaign.id,
                CampaignStatus.STOPPED,
                "Controllerが止まっている。`mlh alphaevolve resume` で続けられる",
            )
            current = project.registry.get_campaign(campaign.id)
        if current.status == CampaignStatus.STOPPED:
            stopped.append(campaign.id)
    return StopSummary(tuple(cancelled), tuple(left), tuple(stopped))

