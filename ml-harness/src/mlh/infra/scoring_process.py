"""採点スクリプトの実行。このマシンのプロセスか、ネットワークなしのコンテナで動かす。"""

import hashlib
import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mlh.models.evaluation import ScoringScript

_SCORE_FILE = "score.json"
_LOG_FILE = "log.txt"


@dataclass(frozen=True)
class ScoringOutcome:
    """exit_codeがNoneのときは、起動できなかったか、時間切れで止めた。"""

    exit_code: int | None
    failure: str | None
    score_document: Any
    log_path: Path


def run_scoring_script(
    script: ScoringScript,
    script_dir: Path,
    artifacts_dir: Path,
    labels_dir: Path,
    work_dir: Path,
) -> ScoringOutcome:
    """採点スクリプトを実行し、スクリプトが書いた結果を読む。

    スクリプトには、Runの出力の場所を `MLH_ARTIFACTS_DIR`、正解ラベルの場所を `MLH_LABELS_DIR`、
    結果を書くファイルを `MLH_SCORE_FILE` で渡す。
    """
    work_dir.mkdir(parents=True, exist_ok=True)
    score_file, log_path = work_dir / _SCORE_FILE, work_dir / _LOG_FILE
    score_file.unlink(missing_ok=True)
    if script.image is None:
        command = list(script.command)
        cwd: Path | None = script_dir
        environment = {
            **os.environ,
            "MLH_ARTIFACTS_DIR": str(artifacts_dir),
            "MLH_LABELS_DIR": str(labels_dir),
            "MLH_SCORE_FILE": str(score_file),
            # 固定したスクリプトのディレクトリへ、Pythonがキャッシュを書かないようにする。
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        stop_command = None
    else:
        container = "mlh-score-" + hashlib.sha256(str(work_dir).encode()).hexdigest()[:16]
        command = ["docker", "run", "--rm", "--name", container, "--network", "none"]
        command += ["--user", f"{os.getuid()}:{os.getgid()}", "--workdir", "/mlh/scoring"]
        for source, target in (
            (script_dir, "/mlh/scoring:ro"),
            (artifacts_dir, "/mlh/artifacts:ro"),
            (labels_dir, "/mlh/labels:ro"),
            (work_dir, "/mlh/work"),
        ):
            command += ["--volume", f"{source}:{target}"]
        for name, value in (
            ("MLH_ARTIFACTS_DIR", "/mlh/artifacts"),
            ("MLH_LABELS_DIR", "/mlh/labels"),
            ("MLH_SCORE_FILE", f"/mlh/work/{_SCORE_FILE}"),
        ):
            command += ["--env", f"{name}={value}"]
        command += [script.image, *script.command]
        cwd, environment = None, dict(os.environ)
        stop_command = ["docker", "rm", "--force", container]

    exit_code, failure = None, None
    try:
        with log_path.open("wb") as log:
            completed = subprocess.run(
                command,
                cwd=cwd,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=script.timeout_seconds,
                check=False,
            )
        exit_code = completed.returncode
    except subprocess.TimeoutExpired:
        failure = f"{script.timeout_seconds}秒で終わらなかったため止めました"
        if stop_command is not None:
            subprocess.run(stop_command, capture_output=True, check=False)
    except OSError as error:
        failure = f"起動できません: {error}"

    document = None
    if exit_code == 0:
        try:
            document = json.loads(score_file.read_text())
        except FileNotFoundError:
            failure = "結果のファイル（MLH_SCORE_FILE）を書きませんでした"
        except json.JSONDecodeError as error:
            failure = f"結果のファイルをJSONとして読めません: {error}"
    elif exit_code is not None:
        failure = f"終了コード {exit_code} で終了しました"
    return ScoringOutcome(exit_code, failure, document, log_path)

