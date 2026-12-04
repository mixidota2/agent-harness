"""タスク管理ツールtkからの、タスクの記録の取得。"""

import subprocess

from mlh.models.errors import MlhError


class TkError(MlhError):
    pass


def show_task(task_id: str, *, full: bool = False) -> str:
    """タスクの定義・有効な記録・直近の進捗を返す。fullでは無効になった記録と全進捗も含める。"""
    command = ["tk", "show", task_id, *(["--full"] if full else [])]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError as error:
        raise TkError(f"tkを実行できません: {error}") from error
    if completed.returncode != 0:
        raise TkError(f"tk show {task_id} が失敗しました: {completed.stderr.strip()}")
    return completed.stdout.strip()

