"""Runの状態遷移の規則。"""

from mlh.models.errors import ConflictError
from mlh.models.experiment import RunStatus

# verifiedとinvalidは終端。再評価が必要なら新Runを作る。
_ALLOWED: dict[RunStatus, frozenset[RunStatus]] = {
    RunStatus.CREATED: frozenset({RunStatus.RUNNING}),
    RunStatus.RUNNING: frozenset({RunStatus.VERIFYING, RunStatus.FAILED, RunStatus.UNKNOWN}),
    RunStatus.UNKNOWN: frozenset({RunStatus.RUNNING, RunStatus.VERIFYING, RunStatus.FAILED}),
    RunStatus.VERIFYING: frozenset({RunStatus.VERIFIED, RunStatus.INVALID}),
    RunStatus.FAILED: frozenset({RunStatus.RUNNING}),
    RunStatus.VERIFIED: frozenset(),
    RunStatus.INVALID: frozenset(),
}

# 実行先との照合または検証が残っている状態。
UNSETTLED = frozenset({RunStatus.RUNNING, RunStatus.VERIFYING, RunStatus.UNKNOWN})


class IllegalRunTransitionError(ConflictError):
    pass


def ensure_transition(current: RunStatus, new: RunStatus) -> None:
    if new not in _ALLOWED[current]:
        raise IllegalRunTransitionError(f"Runの状態を {current} から {new} へ変更できません")

