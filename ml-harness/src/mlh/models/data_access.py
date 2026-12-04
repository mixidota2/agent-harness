"""データの取得範囲と、データウェアハウスへのクエリで受け渡すデータ構造。"""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol


@dataclass(frozen=True)
class DataAccessPolicy:
    """ML Projectが宣言する、データの取得範囲と費用の上限。

    allowed_datasetsは `プロジェクト.データセット` の形で書く。
    この宣言はmlhがクエリを実行する前の確認に使うもので、アクセス権限の代わりにはならない。
    """

    provider: str
    billing_project: str
    location: str
    allowed_datasets: tuple[str, ...]
    max_bytes_billed: int


@dataclass(frozen=True)
class QueryPlan:
    """クエリを実行せずに得た、参照するテーブルと処理量の見積もり。"""

    statement_type: str
    referenced_tables: tuple[str, ...]
    estimated_bytes: int


@dataclass(frozen=True)
class QueryExecution:
    """クエリを実行して結果をファイルへ保存した記録。"""

    job_id: str
    bytes_billed: int
    row_count: int
    schema: tuple[Mapping[str, str], ...]
    finished_at: str


class DataWarehouse(Protocol):
    def plan(
        self, policy: DataAccessPolicy, sql: str, parameters: Mapping[str, Any]
    ) -> QueryPlan: ...

    def export(
        self, policy: DataAccessPolicy, sql: str, parameters: Mapping[str, Any], destination: Path
    ) -> QueryExecution:
        """クエリを実行し、結果をヘッダ付きのCSVとしてdestinationへ書く。"""
        ...

