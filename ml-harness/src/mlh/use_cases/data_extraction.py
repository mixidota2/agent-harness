"""宣言した取得範囲の中でSQLを実行し、結果をDatasetSnapshotとして登録する。"""

import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from mlh.data_access.access_policy import ensure_query_allowed, parse_policy
from mlh.models.dataset import DatasetRole, DatasetSnapshot
from mlh.models.errors import ConflictError, MlhError
from mlh.use_cases.budget_tracking import ensure_budget
from mlh.use_cases.experiment_setup import register_dataset
from mlh.use_cases.project import Project

_RESULT_FILE = "data.csv"


def extract_dataset(
    project: Project,
    dataset_id: str,
    sql: str,
    role: DatasetRole,
    parameters: Mapping[str, Any] | None = None,
) -> DatasetSnapshot:
    """SQLの参照先と処理量を実行前に確かめ、結果を出所の記録とともに保存する。"""
    parameters = dict(parameters or {})
    settings = project.files.read_project_definition()
    if "data_access" not in settings:
        raise MlhError(
            f"{project.files.project_definition_path} に data_access がありません。"
            "データの取得範囲を宣言してください"
        )
    policy = parse_policy(settings["data_access"])
    if project.registry.has_dataset(dataset_id):
        raise ConflictError(
            f"DatasetSnapshot {dataset_id} は登録済みです。"
            "内容を変えるなら新しいIDで登録してください"
        )

    plan = project.data_warehouse.plan(policy, sql, parameters)
    ensure_query_allowed(policy, plan)
    ensure_budget(project, bigquery_bytes=plan.estimated_bytes)

    with tempfile.TemporaryDirectory() as directory:
        result_file = Path(directory) / _RESULT_FILE
        execution = project.data_warehouse.export(policy, sql, parameters, result_file)
        return register_dataset(
            project,
            dataset_id,
            result_file,
            role,
            {
                "provider": policy.provider,
                "billing_project": policy.billing_project,
                "location": policy.location,
                "sql": sql,
                "parameters": parameters,
                "referenced_tables": list(plan.referenced_tables),
                "schema": [dict(field) for field in execution.schema],
                "row_count": execution.row_count,
                "job_id": execution.job_id,
                "bytes_billed": execution.bytes_billed,
                "executed_at": execution.finished_at,
            },
        )

