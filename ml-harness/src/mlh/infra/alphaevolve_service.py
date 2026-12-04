"""Google Cloud公式のAlphaEvolveクライアントによる、探索の作成とControllerの実行。"""

import asyncio
from collections.abc import Callable, Mapping
from typing import Any

from mlh.models.errors import MlhError
from mlh.models.search import AlphaEvolveConnection, SearchOutcome

_BASE_URL = "discoveryengine.googleapis.com"


class AlphaEvolveError(MlhError):
    pass


def _official_client(connection: AlphaEvolveConnection) -> Any:
    from alpha_evolve.client import AlphaEvolveClient

    class _Client(AlphaEvolveClient):
        def create_session(self) -> str | None:
            """アシスタントを持たないアプリでは、セッションを直接作る。

            公式クライアントはアシスタントへの問い合わせでセッションを作るため、
            アシスタントのないアプリでは失敗する。
            """
            session = super().create_session()
            if session:
                return session
            created = self._post_request(
                self.get_sessions_endpoint(), data={"userPseudoId": connection.session_user}
            )
            return created.get("name") if created else None

    return _Client(
        project_id=connection.project_id,
        location=connection.location,
        collection=connection.collection,
        engine=connection.engine,
        assistant=connection.assistant,
        base_url=_BASE_URL,
    )


class AlphaEvolveService:
    """client_factoryは、公式の `AlphaEvolveClient` と同じ操作を持つものを返す。"""

    def __init__(
        self, client_factory: Callable[[AlphaEvolveConnection], Any] = _official_client
    ) -> None:
        self._client_factory = client_factory

    def run_search(
        self,
        connection: AlphaEvolveConnection,
        experiment_config: Mapping[str, Any],
        seed_program: Mapping[str, Any],
        evaluate: Callable[[Mapping[str, Any]], Mapping[str, Any]],
        *,
        max_programs_evaluated: int,
        concurrency: int,
        idle_timeout_seconds: int,
        on_created: Callable[[str], None],
        should_stop: Callable[[], bool] = lambda: False,
    ) -> SearchOutcome:
        """探索を作成して開始し、評価した数が上限に達するまでControllerを動かす。

        Controllerはこのプロセスの中で動く。concurrencyが2以上のとき、evaluateは
        最大でその数のスレッドから同時に呼ばれる。
        on_createdには、作成した探索のサービス側の名前を渡す。
        """
        try:
            from alpha_evolve.experiment import AlphaEvolveExperiment
        except ImportError as error:
            raise AlphaEvolveError(
                "AlphaEvolveの公式クライアントがありません。"
                "`mlh[alphaevolve]` を追加でインストールしてください"
            ) from error

        experiment = AlphaEvolveExperiment(
            self._client_factory(connection),
            evaluate,
            max_programs_evaluated,
            parallel_evaluation=concurrency > 1,
        )
        try:
            experiment.create_experiment(dict(experiment_config))
        except Exception as error:
            raise AlphaEvolveError(
                "AlphaEvolveの探索を作成できません。接続先（project_id・engine）、認証、"
                f"利用権限を確認してください: {error}"
            ) from error
        experiment_name = experiment.experiment_name
        if not experiment_name:
            raise AlphaEvolveError("AlphaEvolveが、作成した探索の名前を返しませんでした")
        on_created(experiment_name)

        experiment.create_initial_program(dict(seed_program))
        if not experiment.initial_program:
            raise AlphaEvolveError("AlphaEvolveへSeed Programを登録できませんでした")
        if experiment.client.start_experiment(experiment_name) is None:
            raise AlphaEvolveError("AlphaEvolveの探索を開始できませんでした")

        return _run_controller(experiment, concurrency, idle_timeout_seconds, should_stop)

    def resume_search(
        self,
        connection: AlphaEvolveConnection,
        experiment_name: str,
        evaluate: Callable[[Mapping[str, Any]], Mapping[str, Any]],
        *,
        max_programs_evaluated: int,
        concurrency: int,
        idle_timeout_seconds: int,
        should_stop: Callable[[], bool] = lambda: False,
    ) -> SearchOutcome:
        """作成済みの探索につなぎ直し、評価した数が上限に達するまでControllerを動かす。

        探索が一時停止していれば再開させる。動いていれば、そのままProgramを受け取り始める。
        """
        try:
            from alpha_evolve.experiment import AlphaEvolveExperiment
        except ImportError as error:
            raise AlphaEvolveError(
                "AlphaEvolveの公式クライアントがありません。"
                "`mlh[alphaevolve]` を追加でインストールしてください"
            ) from error
        client = self._client_factory(connection)
        info = client.get_alpha_evolve_experiment(experiment_name)
        if not info:
            raise AlphaEvolveError(
                f"AlphaEvolveの探索 {experiment_name} を取得できません。"
                "接続先、認証、利用権限を確認してください"
            )
        state = info.get("state", "STATE_UNSPECIFIED")
        if state in ("COMPLETED", "FAILED"):
            raise AlphaEvolveError(
                f"AlphaEvolveの側で探索が {state} になっているため、再開できません"
            )
        experiment = AlphaEvolveExperiment(
            client, evaluate, max_programs_evaluated, parallel_evaluation=concurrency > 1
        )
        experiment.experiment_name = experiment_name
        experiment.session_name = experiment_name.split("/alphaEvolveExperiments/")[0]
        if state == "PAUSED" and client.resume_experiment(experiment_name) is None:
            raise AlphaEvolveError("AlphaEvolveの探索を再開できませんでした")
        return _run_controller(experiment, concurrency, idle_timeout_seconds, should_stop)

    def return_evaluation(
        self,
        connection: AlphaEvolveConnection,
        experiment_name: str,
        program: Mapping[str, Any],
        evaluation: Mapping[str, Any],
    ) -> bool:
        """受け取り済みのProgramの評価結果を、受け取ったときの鍵を使って返す。

        探索サービスが結果を受け付けた場合にTrueを返す。
        """
        client = self._client_factory(connection)
        response = client.submit_program_evaluations(
            experiment_name,
            [
                {
                    "program": program["name"],
                    "lock_token": program["lockToken"],
                    "evaluation": {
                        key: evaluation[key] for key in ("scores", "insights") if key in evaluation
                    },
                }
            ],
        )
        return response is not None


def _run_controller(
    experiment: Any, concurrency: int, idle_timeout_seconds: int, should_stop: Callable[[], bool]
) -> SearchOutcome:
    """Controllerを動かす。should_stopがTrueを返したら、新しいProgramを受け取らずに終える。"""
    from alpha_evolve.controller import run_controller_loop

    reached_target = experiment.stopping_criteria_met
    experiment.stopping_criteria_met = lambda: reached_target() or should_stop()

    try:
        asyncio.run(
            run_controller_loop(
                experiment,
                num_samplers=1,
                num_evaluators=concurrency,
                idle_timeout_s=idle_timeout_seconds,
            )
        )
    except Exception as error:
        raise AlphaEvolveError(f"AlphaEvolveのControllerが停止しました: {error}") from error
    return SearchOutcome(
        programs_generated=experiment.stats["num_programs_generated"],
        programs_evaluated=experiment.stats["num_programs_evaluated"],
        stopped=should_stop() and not reached_target(),
    )

