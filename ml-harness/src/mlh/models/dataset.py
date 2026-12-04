"""DatasetSnapshotのデータ構造。"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class DatasetRole(StrEnum):
    TRAIN = "train"
    EVALUATION_LABELS = "evaluation_labels"


@dataclass(frozen=True)
class DatasetSnapshot:
    """保存したデータの識別情報。

    sourceには実行SQL・パラメータ・参照テーブル・取得時点など、データの出所を記録する。
    同じSQLでも元テーブルの更新で結果が変わるため、識別にはcontent_digestを使う。
    """

    id: str
    role: DatasetRole
    content_digest: str
    source: Mapping[str, Any]
    created_at: str

