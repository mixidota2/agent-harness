"""探索活動（SearchCampaign）と、AlphaEvolveへの接続で受け渡すデータ構造。"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class CampaignStatus(StrEnum):
    RUNNING = "running"
    FINISHED = "finished"
    FAILED = "failed"
    STOPPED = "stopped"


@dataclass(frozen=True)
class SearchCampaign:
    """複数のCandidateとRunを横断する、ひとまとまりの探索活動。

    seed_run_idは、探索の出発点にした検証済みのRun。
    external_idは、探索サービスの側でこの探索を指す名前。
    """

    id: str
    kind: str
    seed_run_id: str
    settings: Mapping[str, Any]
    external_id: str | None
    status: CampaignStatus
    status_reason: str | None
    created_at: str


@dataclass(frozen=True)
class CampaignRun:
    """探索の中で評価したRun。external_programは、探索サービスの側のProgramの名前。"""

    campaign_id: str
    run_id: str
    external_program: str


@dataclass(frozen=True)
class AlphaEvolveConnection:
    """AlphaEvolveを提供するGemini Enterpriseアプリへの接続先。

    session_userは、アプリの中で探索の作成者を見分けるための名前。
    """

    project_id: str
    engine: str
    session_user: str
    location: str
    collection: str
    assistant: str
    models: tuple[Mapping[str, Any], ...]


@dataclass(frozen=True)
class SearchOutcome:
    """stoppedは、停止の要求を受けてControllerを止めたことを表す。"""

    programs_generated: int
    programs_evaluated: int
    stopped: bool = False

