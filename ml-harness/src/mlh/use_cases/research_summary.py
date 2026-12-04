"""研究レポートと、次のエージェントセッションへ渡す情報の生成。"""

from mlh.infra import tk_cli
from mlh.models.errors import MlhError
from mlh.reporting.research_documents import (
    ResearchRecords,
    render_report,
    render_session_context,
)
from mlh.use_cases.budget_tracking import describe_budget
from mlh.use_cases.project import Project

_TK_TASK_SETTING = "tk_task_id"


def link_tk_task(project: Project, task_id: str) -> None:
    """研究上の判断と知見を記録するtkのタスクを、ML Projectに関連付ける。"""
    tk_cli.show_task(task_id)
    project.files.write_settings({**project.files.read_settings(), _TK_TASK_SETTING: task_id})


def write_report(project: Project) -> str:
    """Registryの記録と、tkの無効になった記録を含む全記録から、研究レポートを作る。"""
    return render_report(_collect(project, full_notes=True))


def describe_session_context(project: Project) -> str:
    """Registryの記録と、tkの有効な記録から、次のエージェントセッションへ渡す情報を作る。"""
    return render_session_context(_collect(project, full_notes=False))


def _collect(project: Project, *, full_notes: bool) -> ResearchRecords:
    registry = project.registry
    runs = registry.list_runs()
    results = {run.id: registry.find_verified_result(run.id) for run in runs}

    notes, notes_unavailable = None, None
    task_id = project.files.read_settings().get(_TK_TASK_SETTING)
    if task_id is None:
        notes_unavailable = "tkのタスクが関連付けられていません（`mlh tk link <タスクID>`）"
    else:
        try:
            notes = tk_cli.show_task(task_id, full=full_notes)
        except MlhError as error:
            notes_unavailable = str(error)

    return ResearchRecords(
        protocols=registry.list_protocols(),
        approaches=registry.list_approaches(),
        candidates=registry.list_candidates(),
        runs=runs,
        results={run_id: result for run_id, result in results.items() if result is not None},
        acceptances=registry.list_acceptances(),
        promotions=registry.list_promotions(),
        research_notes=notes,
        research_notes_unavailable=notes_unavailable,
        budget_lines=describe_budget(project),
    )

