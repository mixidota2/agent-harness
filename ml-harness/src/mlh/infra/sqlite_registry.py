"""実験条件・状態・結果を保存するローカルSQLiteのRegistry。"""

import json
import sqlite3
from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mlh.models.dataset import DatasetRole, DatasetSnapshot
from mlh.models.errors import ConflictError, MlhError, NotFoundError
from mlh.models.evaluation import (
    EvaluationProtocol,
    LabelSource,
    MetricDefinition,
    MetricDirection,
    PredictionArtifact,
    ProtocolRole,
    ScoringScript,
    VerifiedResult,
)
from mlh.models.experiment import (
    Acceptance,
    Approach,
    Attempt,
    AttemptStatus,
    Candidate,
    CodeRevision,
    ExecutionSpec,
    Promotion,
    PromotionStatus,
    Run,
    RunSpec,
    RunStatus,
)
from mlh.models.search import CampaignRun, CampaignStatus, SearchCampaign

_SCHEMA = """
CREATE TABLE IF NOT EXISTS approaches (
    id TEXT PRIMARY KEY,
    description TEXT NOT NULL,
    branch TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS candidates (
    id TEXT PRIMARY KEY,
    approach_id TEXT NOT NULL REFERENCES approaches(id),
    code_digest TEXT NOT NULL,
    default_parameters TEXT NOT NULL,
    description TEXT NOT NULL,
    revision TEXT,
    created_at TEXT NOT NULL,
    code_removed_at TEXT
);
CREATE TABLE IF NOT EXISTS dataset_snapshots (
    id TEXT PRIMARY KEY,
    role TEXT NOT NULL,
    content_digest TEXT NOT NULL,
    source TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS evaluation_protocols (
    id TEXT PRIMARY KEY,
    digest TEXT NOT NULL,
    definition TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT UNIQUE,
    candidate_id TEXT NOT NULL REFERENCES candidates(id),
    train_dataset_id TEXT REFERENCES dataset_snapshots(id),
    evaluation_protocol_id TEXT NOT NULL REFERENCES evaluation_protocols(id),
    spec TEXT NOT NULL,
    spec_digest TEXT NOT NULL,
    replicate_index INTEGER NOT NULL,
    status TEXT NOT NULL,
    status_reason TEXT,
    created_at TEXT NOT NULL,
    artifacts_removed_at TEXT,
    UNIQUE (spec_digest, replicate_index)
);
CREATE TABLE IF NOT EXISTS attempts (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(id),
    number INTEGER NOT NULL,
    status TEXT NOT NULL,
    job_backend TEXT NOT NULL,
    external_job_id TEXT,
    environment TEXT NOT NULL,
    exit_code INTEGER,
    started_at TEXT,
    ended_at TEXT,
    failure_reason TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (run_id, number)
);
CREATE TABLE IF NOT EXISTS verified_results (
    run_id TEXT PRIMARY KEY REFERENCES runs(id),
    result TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS acceptances (
    run_id TEXT PRIMARY KEY REFERENCES runs(id),
    reason TEXT NOT NULL,
    accepted_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS promotions (
    id TEXT PRIMARY KEY,
    base_branch TEXT NOT NULL,
    branch TEXT NOT NULL,
    status TEXT NOT NULL,
    reevaluated_run_id TEXT REFERENCES runs(id),
    merge_commit TEXT,
    pull_request TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS search_campaigns (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    seed_run_id TEXT NOT NULL REFERENCES runs(id),
    settings TEXT NOT NULL,
    external_id TEXT,
    status TEXT NOT NULL,
    status_reason TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS campaign_runs (
    campaign_id TEXT NOT NULL REFERENCES search_campaigns(id),
    run_id TEXT NOT NULL REFERENCES runs(id),
    external_program TEXT NOT NULL,
    PRIMARY KEY (campaign_id, run_id, external_program)
);
CREATE TABLE IF NOT EXISTS campaign_pending_programs (
    campaign_id TEXT NOT NULL REFERENCES search_campaigns(id),
    program_name TEXT NOT NULL,
    program TEXT NOT NULL,
    PRIMARY KEY (campaign_id, program_name)
);
CREATE TABLE IF NOT EXISTS promotion_sources (
    promotion_id TEXT NOT NULL REFERENCES promotions(id),
    run_id TEXT NOT NULL REFERENCES runs(id),
    position INTEGER NOT NULL,
    PRIMARY KEY (promotion_id, run_id)
);
"""


# テーブルの定義を変えたら更新する。
_SCHEMA_VERSION = 5


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class SqliteRegistry:
    """単一の主要writerを前提とする。

    Runの確定条件と検証済みスコアを書き換える操作は提供しない。
    """

    def __init__(self, path: Path) -> None:
        self._connection = sqlite3.connect(path, isolation_level=None, timeout=30)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        version = self._connection.execute("PRAGMA user_version").fetchone()[0]
        has_tables = self._connection.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
        if version != _SCHEMA_VERSION and has_tables:
            self._connection.close()
            raise MlhError(
                f"{path} は、このバージョンのmlhでは読めない形式のRegistryです"
                f"（形式 {version}、必要な形式 {_SCHEMA_VERSION}）"
            )
        # 既に現行の形式なら何も書かない。読むだけのコマンドでRegistryのファイルを変えないため。
        if version != _SCHEMA_VERSION:
            self._connection.executescript(_SCHEMA)
            self._connection.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")

    def close(self) -> None:
        self._connection.close()

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            yield self._connection
        except BaseException:
            self._connection.execute("ROLLBACK")
            raise
        self._connection.execute("COMMIT")

    def _one(self, kind: str, table: str, record_id: str) -> sqlite3.Row:
        row = self._connection.execute(
            f"SELECT * FROM {table} WHERE id = ?", (record_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError(f"{kind} {record_id} は登録されていません")
        return row

    def _insert(self, kind: str, table: str, values: Mapping[str, Any]) -> None:
        columns = ", ".join(values)
        placeholders = ", ".join("?" for _ in values)
        try:
            self._connection.execute(
                f"INSERT INTO {table} ({columns}) VALUES ({placeholders})", tuple(values.values())
            )
        except sqlite3.IntegrityError as error:
            raise ConflictError(f"{kind} {values.get('id')} を登録できません: {error}") from error

    # --- Approach ---

    def add_approach(self, approach_id: str, description: str) -> Approach:
        self._insert(
            "Approach",
            "approaches",
            {"id": approach_id, "description": description, "created_at": _now()},
        )
        return self.get_approach(approach_id)

    def get_approach(self, approach_id: str) -> Approach:
        return _approach(self._one("Approach", "approaches", approach_id))

    def list_approaches(self) -> list[Approach]:
        rows = self._connection.execute("SELECT * FROM approaches ORDER BY created_at, id")
        return [_approach(row) for row in rows]

    def set_approach_branch(self, approach_id: str, branch: str) -> None:
        """研究ブランチが未設定のApproachに、ブランチを記録する。"""
        cursor = self._connection.execute(
            "UPDATE approaches SET branch = ? WHERE id = ? AND branch IS NULL",
            (branch, approach_id),
        )
        if cursor.rowcount != 1:
            raise ConflictError(f"Approach {approach_id} には研究ブランチが設定済みです")

    # --- Candidate ---

    def add_candidate(
        self,
        candidate_id: str,
        approach_id: str,
        code_digest: str,
        default_parameters: Mapping[str, Any],
        description: str,
        revision: CodeRevision | None,
    ) -> Candidate:
        self._insert(
            "Candidate",
            "candidates",
            {
                "id": candidate_id,
                "approach_id": approach_id,
                "code_digest": code_digest,
                "default_parameters": json.dumps(default_parameters, sort_keys=True),
                "description": description,
                "revision": json.dumps(asdict(revision)) if revision else None,
                "created_at": _now(),
            },
        )
        return self.get_candidate(candidate_id)

    def mark_candidate_code_removed(self, candidate_id: str) -> None:
        self._connection.execute(
            "UPDATE candidates SET code_removed_at = ? WHERE id = ?", (_now(), candidate_id)
        )

    def list_candidates(self) -> list[Candidate]:
        rows = self._connection.execute("SELECT * FROM candidates ORDER BY created_at, id")
        return [_candidate(row) for row in rows]

    def get_candidate(self, candidate_id: str) -> Candidate:
        return _candidate(self._one("Candidate", "candidates", candidate_id))

    def find_candidate(self, candidate_id: str) -> Candidate | None:
        row = self._connection.execute(
            "SELECT * FROM candidates WHERE id = ?", (candidate_id,)
        ).fetchone()
        return _candidate(row) if row else None

    def find_candidate_by_code(self, approach_id: str, code_digest: str) -> Candidate | None:
        row = self._connection.execute(
            "SELECT * FROM candidates WHERE approach_id = ? AND code_digest = ?",
            (approach_id, code_digest),
        ).fetchone()
        return _candidate(row) if row else None

    # --- DatasetSnapshot ---

    def add_dataset(
        self, dataset_id: str, role: DatasetRole, content_digest: str, source: Mapping[str, Any]
    ) -> DatasetSnapshot:
        self._insert(
            "DatasetSnapshot",
            "dataset_snapshots",
            {
                "id": dataset_id,
                "role": role.value,
                "content_digest": content_digest,
                "source": json.dumps(source, ensure_ascii=False, sort_keys=True),
                "created_at": _now(),
            },
        )
        return self.get_dataset(dataset_id)

    def has_dataset(self, dataset_id: str) -> bool:
        row = self._connection.execute(
            "SELECT 1 FROM dataset_snapshots WHERE id = ?", (dataset_id,)
        ).fetchone()
        return row is not None

    def get_dataset(self, dataset_id: str) -> DatasetSnapshot:
        row = self._one("DatasetSnapshot", "dataset_snapshots", dataset_id)
        return DatasetSnapshot(
            id=row["id"],
            role=DatasetRole(row["role"]),
            content_digest=row["content_digest"],
            source=json.loads(row["source"]),
            created_at=row["created_at"],
        )

    # --- EvaluationProtocol ---

    def add_protocol(self, protocol: EvaluationProtocol) -> None:
        self._insert(
            "EvaluationProtocol",
            "evaluation_protocols",
            {
                "id": protocol.id,
                "digest": protocol.digest,
                "definition": json.dumps(asdict(protocol), ensure_ascii=False, sort_keys=True),
                "created_at": _now(),
            },
        )

    def find_protocol(self, protocol_id: str) -> EvaluationProtocol | None:
        row = self._connection.execute(
            "SELECT * FROM evaluation_protocols WHERE id = ?", (protocol_id,)
        ).fetchone()
        return _protocol(row) if row else None

    def list_protocols(self) -> list[EvaluationProtocol]:
        """登録の古い順に返す。"""
        rows = self._connection.execute("SELECT * FROM evaluation_protocols ORDER BY rowid")
        return [_protocol(row) for row in rows]

    def get_protocol(self, protocol_id: str) -> EvaluationProtocol:
        return _protocol(self._one("EvaluationProtocol", "evaluation_protocols", protocol_id))

    # --- Run ---

    def create_run(
        self, spec: RunSpec, spec_digest: str, *, replicate: bool, environment: Mapping[str, str]
    ) -> tuple[Run, Attempt | None]:
        """Runと最初のAttemptを、実行中の状態で同時に登録する。

        同じ条件のRunが既にあり、replicateでなければ、登録せずに既存のRunを返す。
        戻り値の2番目は、登録したAttempt。登録しなかった場合はNone。
        Runだけが登録されAttemptがない状態を、他のプロセスへ見せない。
        """
        with self._transaction() as connection:
            existing = connection.execute(
                "SELECT * FROM runs WHERE spec_digest = ? ORDER BY replicate_index", (spec_digest,)
            ).fetchall()
            if existing and not replicate:
                return _run(existing[0]), None
            cursor = connection.execute(
                "INSERT INTO runs (candidate_id, train_dataset_id, evaluation_protocol_id, spec,"
                " spec_digest, replicate_index, status, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    spec.candidate_id,
                    spec.train_dataset_id,
                    spec.evaluation_protocol_id,
                    json.dumps(asdict(spec), ensure_ascii=False, sort_keys=True),
                    spec_digest,
                    len(existing),
                    RunStatus.RUNNING.value,
                    _now(),
                ),
            )
            run_id = f"run-{cursor.lastrowid:04d}"
            connection.execute("UPDATE runs SET id = ? WHERE seq = ?", (run_id, cursor.lastrowid))
            attempt_id = _insert_attempt(connection, run_id, spec.execution.backend, environment)
        return self.get_run(run_id), _attempt(self._one("Attempt", "attempts", attempt_id))

    def start_retry(self, run_id: str, environment: Mapping[str, str]) -> Attempt | None:
        """failedのRunを実行中へ戻し、新しいAttemptを同時に登録する。

        Runがfailedでなければ、何も変更せずにNoneを返す。
        """
        with self._transaction() as connection:
            cursor = connection.execute(
                "UPDATE runs SET status = ?, status_reason = NULL WHERE id = ? AND status = ?",
                (RunStatus.RUNNING.value, run_id, RunStatus.FAILED.value),
            )
            if cursor.rowcount != 1:
                return None
            spec = json.loads(
                connection.execute("SELECT spec FROM runs WHERE id = ?", (run_id,)).fetchone()[0]
            )
            attempt_id = _insert_attempt(
                connection, run_id, spec["execution"]["backend"], environment
            )
        return _attempt(self._one("Attempt", "attempts", attempt_id))

    def get_run(self, run_id: str) -> Run:
        return _run(self._one("Run", "runs", run_id))

    def list_runs(
        self,
        *,
        evaluation_protocol_id: str | None = None,
        statuses: Collection[RunStatus] | None = None,
    ) -> list[Run]:
        runs = [_run(row) for row in self._connection.execute("SELECT * FROM runs ORDER BY seq")]
        return [
            run
            for run in runs
            if (
                evaluation_protocol_id is None
                or run.spec.evaluation_protocol_id == evaluation_protocol_id
            )
            and (statuses is None or run.status in statuses)
        ]

    def find_runs_by_spec(self, spec_digest: str) -> list[Run]:
        rows = self._connection.execute(
            "SELECT * FROM runs WHERE spec_digest = ? ORDER BY replicate_index", (spec_digest,)
        )
        return [_run(row) for row in rows]

    def mark_run_artifacts_removed(self, run_id: str) -> None:
        self._connection.execute(
            "UPDATE runs SET artifacts_removed_at = ? WHERE id = ?", (_now(), run_id)
        )

    def change_run_status(
        self, run_id: str, *, expected: RunStatus, new: RunStatus, reason: str | None
    ) -> bool:
        """状態がexpectedのときだけnewへ変更する。変更できたらTrueを返す。"""
        cursor = self._connection.execute(
            "UPDATE runs SET status = ?, status_reason = ? WHERE id = ? AND status = ?",
            (new.value, reason, run_id, expected.value),
        )
        return cursor.rowcount == 1

    # --- Attempt ---

    def add_attempt_environment(self, attempt_id: str, values: Mapping[str, str]) -> None:
        """Attemptの実行環境の記録に、項目を加える。"""
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT environment FROM attempts WHERE id = ?", (attempt_id,)
            ).fetchone()
            environment = {**json.loads(row["environment"]), **values}
            connection.execute(
                "UPDATE attempts SET environment = ? WHERE id = ?",
                (json.dumps(environment, sort_keys=True), attempt_id),
            )

    def set_attempt_job(self, attempt_id: str, external_job_id: str) -> None:
        self._connection.execute(
            "UPDATE attempts SET external_job_id = ? WHERE id = ?", (external_job_id, attempt_id)
        )

    def finish_attempt(
        self,
        attempt_id: str,
        status: AttemptStatus,
        *,
        exit_code: int | None = None,
        started_at: str | None = None,
        ended_at: str | None = None,
        failure_reason: str | None = None,
    ) -> None:
        """実行中のAttemptに終了状態を記録する。終了済みのAttemptは変更しない。"""
        self._connection.execute(
            "UPDATE attempts SET status = ?, exit_code = ?, started_at = ?, ended_at = ?,"
            " failure_reason = ? WHERE id = ? AND status = ?",
            (
                status.value,
                exit_code,
                started_at,
                ended_at or _now(),
                failure_reason,
                attempt_id,
                AttemptStatus.RUNNING.value,
            ),
        )

    def list_all_attempts(self) -> list[Attempt]:
        rows = self._connection.execute("SELECT * FROM attempts ORDER BY created_at, id")
        return [_attempt(row) for row in rows]

    def list_attempts(self, run_id: str) -> list[Attempt]:
        rows = self._connection.execute(
            "SELECT * FROM attempts WHERE run_id = ? ORDER BY number", (run_id,)
        )
        return [_attempt(row) for row in rows]

    def latest_attempt(self, run_id: str) -> Attempt:
        attempts = self.list_attempts(run_id)
        if not attempts:
            raise NotFoundError(f"Run {run_id} にはAttemptがありません")
        return attempts[-1]

    # --- 検証済みスコア ---

    def record_verification(self, result: VerifiedResult) -> None:
        """検証済みスコアの保存とverifiedへの状態変更を、一つのトランザクションで行う。"""
        with self._transaction() as connection:
            cursor = connection.execute(
                "UPDATE runs SET status = ?, status_reason = NULL WHERE id = ? AND status = ?",
                (RunStatus.VERIFIED.value, result.run_id, RunStatus.VERIFYING.value),
            )
            if cursor.rowcount != 1:
                raise ConflictError(f"Run {result.run_id} は verifying ではありません")
            connection.execute(
                "INSERT INTO verified_results (run_id, result) VALUES (?, ?)",
                (result.run_id, json.dumps(asdict(result), ensure_ascii=False, sort_keys=True)),
            )

    def find_verified_result(self, run_id: str) -> VerifiedResult | None:
        row = self._connection.execute(
            "SELECT result FROM verified_results WHERE run_id = ?", (run_id,)
        ).fetchone()
        return VerifiedResult(**json.loads(row["result"])) if row else None

    # --- 採用と統合 ---

    def add_acceptance(self, run_id: str, reason: str) -> Acceptance:
        try:
            self._connection.execute(
                "INSERT INTO acceptances (run_id, reason, accepted_at) VALUES (?, ?, ?)",
                (run_id, reason, _now()),
            )
        except sqlite3.IntegrityError as error:
            raise ConflictError(f"Run {run_id} は採用済みです") from error
        return next(item for item in self.list_acceptances() if item.run_id == run_id)

    def list_acceptances(self) -> list[Acceptance]:
        rows = self._connection.execute("SELECT * FROM acceptances ORDER BY rowid")
        return [Acceptance(row["run_id"], row["reason"], row["accepted_at"]) for row in rows]

    def add_promotion(
        self, promotion_id: str, source_run_ids: Sequence[str], base_branch: str, branch: str
    ) -> Promotion:
        with self._transaction() as connection:
            try:
                connection.execute(
                    "INSERT INTO promotions (id, base_branch, branch, status, created_at)"
                    " VALUES (?, ?, ?, ?, ?)",
                    (promotion_id, base_branch, branch, PromotionStatus.PREPARED.value, _now()),
                )
            except sqlite3.IntegrityError as error:
                raise ConflictError(f"Promotion {promotion_id} は登録済みです") from error
            connection.executemany(
                "INSERT INTO promotion_sources (promotion_id, run_id, position) VALUES (?, ?, ?)",
                [(promotion_id, run_id, index) for index, run_id in enumerate(source_run_ids)],
            )
        return self.get_promotion(promotion_id)

    def find_promotion(self, promotion_id: str) -> Promotion | None:
        row = self._connection.execute(
            "SELECT * FROM promotions WHERE id = ?", (promotion_id,)
        ).fetchone()
        return self._promotion(row) if row else None

    def get_promotion(self, promotion_id: str) -> Promotion:
        return self._promotion(self._one("Promotion", "promotions", promotion_id))

    def list_promotions(self) -> list[Promotion]:
        rows = self._connection.execute("SELECT * FROM promotions ORDER BY rowid").fetchall()
        return [self._promotion(row) for row in rows]

    def record_reevaluation(self, promotion_id: str, run_id: str) -> None:
        """統合前のPromotionに、統合後のコードを評価したRunを記録する。"""
        cursor = self._connection.execute(
            "UPDATE promotions SET status = ?, reevaluated_run_id = ? WHERE id = ? AND status != ?",
            (
                PromotionStatus.REEVALUATED.value,
                run_id,
                promotion_id,
                PromotionStatus.PROMOTED.value,
            ),
        )
        if cursor.rowcount != 1:
            raise ConflictError(f"Promotion {promotion_id} は統合済みで、変更できません")

    def complete_promotion(
        self, promotion_id: str, merge_commit: str, pull_request: str | None
    ) -> None:
        """再評価済みのPromotionに、mainへ統合したcommitを記録する。"""
        cursor = self._connection.execute(
            "UPDATE promotions SET status = ?, merge_commit = ?, pull_request = ?"
            " WHERE id = ? AND status = ?",
            (
                PromotionStatus.PROMOTED.value,
                merge_commit,
                pull_request,
                promotion_id,
                PromotionStatus.REEVALUATED.value,
            ),
        )
        if cursor.rowcount != 1:
            raise ConflictError(f"Promotion {promotion_id} は再評価済みの状態ではありません")

    # --- SearchCampaign ---

    def add_campaign(
        self, campaign_id: str, kind: str, seed_run_id: str, settings: Mapping[str, Any]
    ) -> SearchCampaign:
        self._insert(
            "SearchCampaign",
            "search_campaigns",
            {
                "id": campaign_id,
                "kind": kind,
                "seed_run_id": seed_run_id,
                "settings": json.dumps(settings, ensure_ascii=False, sort_keys=True),
                "status": CampaignStatus.RUNNING.value,
                "created_at": _now(),
            },
        )
        return self.get_campaign(campaign_id)

    def find_campaign(self, campaign_id: str) -> SearchCampaign | None:
        row = self._connection.execute(
            "SELECT * FROM search_campaigns WHERE id = ?", (campaign_id,)
        ).fetchone()
        return _campaign(row) if row else None

    def get_campaign(self, campaign_id: str) -> SearchCampaign:
        return _campaign(self._one("SearchCampaign", "search_campaigns", campaign_id))

    def list_campaigns(self) -> list[SearchCampaign]:
        rows = self._connection.execute("SELECT * FROM search_campaigns ORDER BY rowid")
        return [_campaign(row) for row in rows]

    def set_campaign_external_id(self, campaign_id: str, external_id: str) -> None:
        self._connection.execute(
            "UPDATE search_campaigns SET external_id = ? WHERE id = ?", (external_id, campaign_id)
        )

    def reopen_campaign(self, campaign_id: str) -> None:
        """止まった探索を、再開のために実行中へ戻す。"""
        self._connection.execute(
            "UPDATE search_campaigns SET status = ?, status_reason = NULL WHERE id = ?",
            (CampaignStatus.RUNNING.value, campaign_id),
        )

    def finish_campaign(self, campaign_id: str, status: CampaignStatus, reason: str) -> None:
        self._connection.execute(
            "UPDATE search_campaigns SET status = ?, status_reason = ? WHERE id = ?",
            (status.value, reason, campaign_id),
        )

    def add_campaign_run(self, campaign_id: str, run_id: str, external_program: str) -> None:
        self._connection.execute(
            "INSERT OR IGNORE INTO campaign_runs (campaign_id, run_id, external_program)"
            " VALUES (?, ?, ?)",
            (campaign_id, run_id, external_program),
        )

    def add_pending_program(self, campaign_id: str, program: Mapping[str, Any]) -> None:
        """探索サービスから受け取り、まだ結果を返していないProgramを記録する。"""
        self._connection.execute(
            "INSERT OR REPLACE INTO campaign_pending_programs (campaign_id, program_name, program)"
            " VALUES (?, ?, ?)",
            (campaign_id, str(program.get("name", "")), json.dumps(program, ensure_ascii=False)),
        )

    def remove_pending_program(self, campaign_id: str, program_name: str) -> None:
        self._connection.execute(
            "DELETE FROM campaign_pending_programs WHERE campaign_id = ? AND program_name = ?",
            (campaign_id, program_name),
        )

    def list_pending_programs(self, campaign_id: str) -> list[dict[str, Any]]:
        rows = self._connection.execute(
            "SELECT program FROM campaign_pending_programs WHERE campaign_id = ? ORDER BY rowid",
            (campaign_id,),
        )
        return [json.loads(row["program"]) for row in rows]

    def count_campaign_programs(self) -> int:
        """探索の中で評価したProgramの数を、全SearchCampaignについて合計する。"""
        return self._connection.execute("SELECT COUNT(*) FROM campaign_runs").fetchone()[0]

    def list_datasets(self) -> list[DatasetSnapshot]:
        rows = self._connection.execute("SELECT id FROM dataset_snapshots ORDER BY rowid")
        return [self.get_dataset(row["id"]) for row in rows.fetchall()]

    def list_campaign_runs(self, campaign_id: str) -> list[CampaignRun]:
        rows = self._connection.execute(
            "SELECT * FROM campaign_runs WHERE campaign_id = ? ORDER BY rowid", (campaign_id,)
        )
        return [
            CampaignRun(row["campaign_id"], row["run_id"], row["external_program"]) for row in rows
        ]

    def _promotion(self, row: sqlite3.Row) -> Promotion:
        sources = self._connection.execute(
            "SELECT run_id FROM promotion_sources WHERE promotion_id = ? ORDER BY position",
            (row["id"],),
        )
        return Promotion(
            id=row["id"],
            source_run_ids=tuple(source["run_id"] for source in sources),
            base_branch=row["base_branch"],
            branch=row["branch"],
            status=PromotionStatus(row["status"]),
            reevaluated_run_id=row["reevaluated_run_id"],
            merge_commit=row["merge_commit"],
            pull_request=row["pull_request"],
            created_at=row["created_at"],
        )


def _insert_attempt(
    connection: sqlite3.Connection, run_id: str, job_backend: str, environment: Mapping[str, str]
) -> str:
    number = connection.execute(
        "SELECT COALESCE(MAX(number), 0) + 1 FROM attempts WHERE run_id = ?", (run_id,)
    ).fetchone()[0]
    attempt_id = f"{run_id}-a{number}"
    connection.execute(
        "INSERT INTO attempts (id, run_id, number, status, job_backend, environment, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            attempt_id,
            run_id,
            number,
            AttemptStatus.RUNNING.value,
            job_backend,
            json.dumps(environment, sort_keys=True),
            _now(),
        ),
    )
    return attempt_id


def _campaign(row: sqlite3.Row) -> SearchCampaign:
    return SearchCampaign(
        id=row["id"],
        kind=row["kind"],
        seed_run_id=row["seed_run_id"],
        settings=json.loads(row["settings"]),
        external_id=row["external_id"],
        status=CampaignStatus(row["status"]),
        status_reason=row["status_reason"],
        created_at=row["created_at"],
    )


def _approach(row: sqlite3.Row) -> Approach:
    return Approach(row["id"], row["description"], row["branch"], row["created_at"])


def _candidate(row: sqlite3.Row) -> Candidate:
    revision = json.loads(row["revision"]) if row["revision"] else None
    return Candidate(
        id=row["id"],
        approach_id=row["approach_id"],
        code_digest=row["code_digest"],
        default_parameters=json.loads(row["default_parameters"]),
        description=row["description"],
        revision=CodeRevision(**revision) if revision else None,
        created_at=row["created_at"],
        code_removed_at=row["code_removed_at"],
    )


def _protocol(row: sqlite3.Row) -> EvaluationProtocol:
    definition = json.loads(row["definition"])
    labels = definition.pop("labels")
    metric = definition.pop("metric")
    predictions = definition.pop("predictions")
    script = definition.pop("scoring_script", None)
    return EvaluationProtocol(
        labels=LabelSource(**{**labels, "key_columns": tuple(labels["key_columns"])}),
        predictions=PredictionArtifact(**predictions) if predictions else None,
        metric=MetricDefinition(metric["name"], MetricDirection(metric["direction"])),
        role=ProtocolRole(definition.pop("role", ProtocolRole.VALIDATION.value)),
        scoring_script=(
            ScoringScript(**{**script, "command": tuple(script["command"])}) if script else None
        ),
        required_artifacts=tuple(definition.pop("required_artifacts", ())),
        **definition,
    )


def _run(row: sqlite3.Row) -> Run:
    spec = json.loads(row["spec"])
    execution = spec.pop("execution")
    return Run(
        id=row["id"],
        spec=RunSpec(
            execution=ExecutionSpec(
                backend=execution["backend"],
                image=execution["image"],
                command=tuple(execution["command"]),
                timeout_seconds=execution["timeout_seconds"],
                network=execution.get("network", True),
            ),
            **spec,
        ),
        spec_digest=row["spec_digest"],
        replicate_index=row["replicate_index"],
        status=RunStatus(row["status"]),
        status_reason=row["status_reason"],
        created_at=row["created_at"],
        artifacts_removed_at=row["artifacts_removed_at"],
    )


def _attempt(row: sqlite3.Row) -> Attempt:
    return Attempt(
        id=row["id"],
        run_id=row["run_id"],
        number=row["number"],
        status=AttemptStatus(row["status"]),
        job_backend=row["job_backend"],
        external_job_id=row["external_job_id"],
        environment=json.loads(row["environment"]),
        exit_code=row["exit_code"],
        started_at=row["started_at"],
        ended_at=row["ended_at"],
        failure_reason=row["failure_reason"],
        created_at=row["created_at"],
    )

