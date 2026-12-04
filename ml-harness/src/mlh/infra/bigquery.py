"""BigQueryでのクエリの見積もりと、結果のCSVへの書き出し。"""

import csv
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mlh.models.data_access import DataAccessPolicy, QueryExecution, QueryPlan
from mlh.models.errors import MlhError


class BigQueryError(MlhError):
    pass


class BigQueryWarehouse:
    """google-cloud-bigqueryは、最初のクエリのときに読み込む。"""

    def plan(self, policy: DataAccessPolicy, sql: str, parameters: Mapping[str, Any]) -> QueryPlan:
        bigquery = _load_sdk()
        job = _run(
            policy,
            sql,
            bigquery.QueryJobConfig(
                dry_run=True, use_query_cache=False, query_parameters=_parameters(parameters)
            ),
        )
        return QueryPlan(
            statement_type=job.statement_type or "UNKNOWN",
            referenced_tables=tuple(
                f"{table.project}.{table.dataset_id}.{table.table_id}"
                for table in job.referenced_tables
            ),
            estimated_bytes=job.total_bytes_processed or 0,
        )

    def export(
        self, policy: DataAccessPolicy, sql: str, parameters: Mapping[str, Any], destination: Path
    ) -> QueryExecution:
        bigquery = _load_sdk()
        job = _run(
            policy,
            sql,
            bigquery.QueryJobConfig(
                maximum_bytes_billed=policy.max_bytes_billed,
                query_parameters=_parameters(parameters),
                labels={"created_by": "mlh"},
            ),
        )
        try:
            rows = job.result()
            fields = [field.name for field in rows.schema]
            row_count = 0
            with destination.open("w", newline="") as file:
                writer = csv.writer(file)
                writer.writerow(fields)
                for row in rows:
                    writer.writerow(["" if value is None else value for value in row.values()])
                    row_count += 1
        except Exception as error:
            raise BigQueryError(f"BigQueryのクエリが失敗しました: {error}") from error
        return QueryExecution(
            job_id=job.job_id,
            bytes_billed=job.total_bytes_billed or 0,
            row_count=row_count,
            schema=tuple({"name": field.name, "type": field.field_type} for field in rows.schema),
            finished_at=(job.ended or datetime.now(UTC)).isoformat(timespec="seconds"),
        )


def _load_sdk() -> Any:
    try:
        from google.cloud import bigquery
    except ImportError as error:
        raise BigQueryError(
            "google-cloud-bigquery がありません。`mlh[bigquery]` を追加でインストールしてください"
        ) from error
    return bigquery


def _run(policy: DataAccessPolicy, sql: str, job_config: Any) -> Any:
    bigquery = _load_sdk()
    try:
        client = bigquery.Client(project=policy.billing_project, location=policy.location)
        return client.query(sql, job_config=job_config)
    except Exception as error:
        raise BigQueryError(f"BigQueryへクエリを投入できません: {error}") from error


def _parameters(parameters: Mapping[str, Any]) -> list[Any]:
    bigquery = _load_sdk()
    types = {bool: "BOOL", int: "INT64", float: "FLOAT64", str: "STRING"}
    converted = []
    for name, value in parameters.items():
        if type(value) not in types:
            raise BigQueryError(
                f"クエリのパラメータ {name} には、文字列・整数・小数・真偽値だけを指定できます"
            )
        converted.append(bigquery.ScalarQueryParameter(name, types[type(value)], value))
    return converted

