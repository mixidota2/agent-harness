"""データの取得範囲の宣言の検証と、クエリが宣言の範囲に収まるかの判定。"""

from collections.abc import Mapping
from typing import Any

from mlh.models.data_access import DataAccessPolicy, QueryPlan
from mlh.models.errors import MlhError

SUPPORTED_PROVIDERS = ("bigquery",)


class InvalidDataAccessError(MlhError):
    pass


class QueryNotAllowedError(MlhError):
    pass


def parse_policy(raw: Any) -> DataAccessPolicy:
    if not isinstance(raw, Mapping):
        raise InvalidDataAccessError("data_access はマッピングで記述してください")
    provider = raw.get("provider")
    if provider not in SUPPORTED_PROVIDERS:
        raise InvalidDataAccessError(
            f"data_access.provider は {', '.join(SUPPORTED_PROVIDERS)} のいずれかで指定してください"
        )
    datasets = raw.get("allowed_datasets")
    if (
        not isinstance(datasets, list)
        or not datasets
        or not all(isinstance(name, str) and len(name.split(".")) == 2 for name in datasets)
    ):
        raise InvalidDataAccessError(
            "data_access.allowed_datasets は `プロジェクト.データセット` のリストで指定してください"
        )
    max_bytes = raw.get("max_bytes_billed")
    if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes <= 0:
        raise InvalidDataAccessError("data_access.max_bytes_billed は正の整数で指定してください")
    return DataAccessPolicy(
        provider=provider,
        billing_project=_required_str(raw, "billing_project"),
        location=_required_str(raw, "location"),
        allowed_datasets=tuple(datasets),
        max_bytes_billed=max_bytes,
    )


def ensure_query_allowed(policy: DataAccessPolicy, plan: QueryPlan) -> None:
    """クエリが読み取りだけで、許可したデータセットと処理量の上限に収まることを確かめる。"""
    if plan.statement_type != "SELECT":
        raise QueryNotAllowedError(
            f"実行できるのはSELECT文だけです（指定されたSQLは {plan.statement_type}）"
        )
    outside = sorted(
        table
        for table in plan.referenced_tables
        if table.rsplit(".", 1)[0] not in policy.allowed_datasets
    )
    if outside:
        raise QueryNotAllowedError(
            "data_access.allowed_datasets にないデータセットのテーブルを参照しています: "
            + ", ".join(outside)
        )
    if plan.estimated_bytes > policy.max_bytes_billed:
        raise QueryNotAllowedError(
            f"処理量の見積もり {plan.estimated_bytes:,} バイトが、"
            f"data_access.max_bytes_billed の {policy.max_bytes_billed:,} バイトを超えています"
        )


def _required_str(raw: Mapping[str, Any], key: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value:
        raise InvalidDataAccessError(f"data_access.{key} を指定してください")
    return value

