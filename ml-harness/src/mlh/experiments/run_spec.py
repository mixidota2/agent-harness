"""Run Specの解釈・確定と、同一条件の判定に使うdigestの計算。"""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict, replace
from typing import Any, TypeGuard

from mlh.models.errors import MlhError
from mlh.models.experiment import ExecutionSpec, RunSpec

DEFAULT_BACKEND = "local"
# コンテナを使わず、ホストのプロセスとしてコマンドを実行するJob Backend。
PROCESS_BACKEND = "local-process"


class InvalidRunSpecError(MlhError):
    pass


def parse_run_spec(raw: Mapping[str, Any]) -> RunSpec:
    """Run Specの記述を検証する。最上位の `run:` の有無はどちらも受け付ける。"""
    body = raw.get("run", raw)
    if not isinstance(body, Mapping):
        raise InvalidRunSpecError("Run Specはマッピングで記述してください")

    execution = body.get("execution")
    if not isinstance(execution, Mapping):
        raise InvalidRunSpecError("execution を指定してください")
    command = execution.get("command")
    if (
        not isinstance(command, list)
        or not command
        or not all(isinstance(part, str) for part in command)
    ):
        raise InvalidRunSpecError("execution.command は文字列のリストで指定してください")
    timeout = execution.get("timeout_seconds")
    if not _is_int(timeout) or timeout <= 0:
        raise InvalidRunSpecError("execution.timeout_seconds は正の整数で指定してください")

    backend = str(execution.get("backend", DEFAULT_BACKEND))
    image = execution.get("image")
    if image is not None and (not isinstance(image, str) or not image):
        raise InvalidRunSpecError("execution.image はコンテナイメージの名前で指定してください")
    if backend == PROCESS_BACKEND and image is not None:
        raise InvalidRunSpecError(f"Job Backend {backend} は execution.image を使いません")
    if backend != PROCESS_BACKEND and image is None:
        raise InvalidRunSpecError(
            f"Job Backend {backend} はコマンドをコンテナで実行するため、"
            "execution.image を指定してください"
        )

    network = execution.get("network", True)
    if not isinstance(network, bool):
        raise InvalidRunSpecError("execution.network は true か false で指定してください")

    seed = body.get("seed")
    if not _is_int(seed):
        raise InvalidRunSpecError("seed は整数で指定してください")

    parameters = body.get("parameters") or {}
    if not isinstance(parameters, Mapping) or not all(isinstance(k, str) for k in parameters):
        raise InvalidRunSpecError("parameters はキーが文字列のマッピングで指定してください")
    try:
        json.dumps(parameters, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise InvalidRunSpecError(f"parameters をJSONとして保存できません: {error}") from error

    train_dataset_id = body.get("train_dataset_id")
    if train_dataset_id is not None and not isinstance(train_dataset_id, str):
        raise InvalidRunSpecError("train_dataset_id は文字列で指定してください")

    return RunSpec(
        candidate_id=_required_str(body, "candidate_id"),
        train_dataset_id=train_dataset_id,
        evaluation_protocol_id=_required_str(body, "evaluation_protocol_id"),
        seed=seed,
        parameters=dict(parameters),
        execution=ExecutionSpec(
            backend=backend,
            image=image,
            command=tuple(command),
            timeout_seconds=timeout,
            network=network,
        ),
    )


def with_default_parameters(spec: RunSpec, default_parameters: Mapping[str, Any]) -> RunSpec:
    """Candidateのデフォルト値を補い、全設定を確定する。

    Candidateがデフォルト値を宣言している場合、宣言にない設定項目は受け付けない。
    設定項目を増やすにはコードの変更が必要で、それは新Candidateになるためである。
    """
    if default_parameters:
        unknown = sorted(set(spec.parameters) - set(default_parameters))
        if unknown:
            raise InvalidRunSpecError(
                f"Candidate {spec.candidate_id} が宣言していない設定項目です: {', '.join(unknown)}"
            )
    return replace(spec, parameters={**default_parameters, **spec.parameters})


def run_spec_digest(spec: RunSpec) -> str:
    canonical = json.dumps(asdict(spec), sort_keys=True, ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def _required_str(body: Mapping[str, Any], key: str) -> str:
    value = body.get(key)
    if not isinstance(value, str) or not value:
        raise InvalidRunSpecError(f"{key} を指定してください")
    return value


def _is_int(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)

