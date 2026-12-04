"""使用量の上限と、現在の使用量のデータ構造。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class BudgetLimits:
    """ML Projectごとの使用量の上限。Noneの項目には上限を置かない。"""

    max_runs: int | None = None
    max_bigquery_bytes_billed: int | None = None
    max_vertex_cpu_hours: float | None = None
    max_vertex_gpu_hours: float | None = None
    max_alphaevolve_programs: int | None = None


@dataclass(frozen=True)
class Usage:
    """Registryの記録から求めた使用量。

    vertex_*_hoursは、Vertex AIが記録したジョブの実行の開始から終了までの時間の合計で、
    マシンの用意を待った時間を含まない。終了していないジョブは、作成から現在までを数える。
    """

    runs: int
    bigquery_bytes_billed: int
    vertex_cpu_hours: float
    vertex_gpu_hours: float
    alphaevolve_programs: int

