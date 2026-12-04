"""実験の記録から、研究レポートと次のセッション向けの情報をMarkdownで組み立てる。"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from mlh.models.evaluation import (
    EvaluationProtocol,
    MetricDirection,
    ProtocolRole,
    VerifiedResult,
)
from mlh.models.experiment import (
    Acceptance,
    Approach,
    Candidate,
    Promotion,
    PromotionStatus,
    Run,
    RunStatus,
)

_CONTEXT_TOP_RUNS = 5
_CONTEXT_RECENT_FAILURES = 5
_SETTLED_WITHOUT_SCORE = (RunStatus.FAILED, RunStatus.INVALID)
_UNSETTLED = (RunStatus.CREATED, RunStatus.RUNNING, RunStatus.VERIFYING, RunStatus.UNKNOWN)


@dataclass(frozen=True)
class ResearchRecords:
    """文書の材料。research_notesは、tkに記録された研究上の判断と知見。"""

    protocols: Sequence[EvaluationProtocol]
    approaches: Sequence[Approach]
    candidates: Sequence[Candidate]
    runs: Sequence[Run]
    results: Mapping[str, VerifiedResult]
    acceptances: Sequence[Acceptance]
    promotions: Sequence[Promotion]
    research_notes: str | None
    research_notes_unavailable: str | None
    budget_lines: Sequence[str] = ()


def render_report(records: ResearchRecords) -> str:
    sections = [
        "# 研究レポート",
        _protocols_section(records.protocols),
        _approaches_section(records),
        _candidates_section(records.candidates),
        "## 評価結果\n\n"
        + (
            "\n\n".join(
                f"### {protocol.id}\n\n{_ranking_table(records, protocol)}"
                for protocol in records.protocols
            )
            or "Evaluation Protocolが登録されていません。"
        ),
        _acceptances_section(records),
        _holdout_section(records),
        _promotions_section(records, records.promotions, "## mainへの統合"),
        _unscored_section(records, _runs_with(records.runs, _SETTLED_WITHOUT_SCORE)),
        _notes_section(records),
    ]
    return "\n\n".join(sections) + "\n"


def render_session_context(records: ResearchRecords) -> str:
    sections = ["# 研究の現在の状態"]
    validation_protocols = [p for p in records.protocols if p.role == ProtocolRole.VALIDATION]
    if validation_protocols:
        current = validation_protocols[-1]
        sections.append(
            "## 現在の評価条件\n\n"
            f"最後に登録された、モデル選択用のEvaluation Protocolは `{current.id}` である。\n\n"
            + _protocol_items(current)
        )
        sections.append(
            f"## `{current.id}` で検証済みのRun（上位{_CONTEXT_TOP_RUNS}件）\n\n"
            + _ranking_table(records, current, limit=_CONTEXT_TOP_RUNS)
        )
    else:
        sections.append("## 現在の評価条件\n\nEvaluation Protocolが登録されていません。")
    sections.append(_acceptances_section(records))
    sections.append(_holdout_section(records))
    open_promotions = [
        promotion
        for promotion in records.promotions
        if promotion.status != PromotionStatus.PROMOTED
    ]
    sections.append(_promotions_section(records, open_promotions, "## 進行中のmainへの統合"))
    unsettled = _runs_with(records.runs, _UNSETTLED)
    sections.append(
        "## 実行中または状態を確認できていないRun\n\n"
        + (
            "\n".join(f"- `{run.id}`：{run.status}{_reason(run)}" for run in unsettled)
            or "該当するRunはありません。"
        )
    )
    failures = _runs_with(records.runs, _SETTLED_WITHOUT_SCORE)[-_CONTEXT_RECENT_FAILURES:]
    sections.append(
        _unscored_section(
            records, failures, f"## 検証済みにならなかったRun（直近{_CONTEXT_RECENT_FAILURES}件）"
        )
    )
    sections.append(
        "## 使用量と残りの予算\n\n" + "\n".join(f"- {line}" for line in records.budget_lines)
    )
    sections.append(_notes_section(records))
    sections.append(
        "学習ログと各Runの詳細は、`mlh run status <Run ID>` で取得する。"
        "全Runの一覧は `mlh report` で取得する。"
    )
    return "\n\n".join(sections) + "\n"


def _protocols_section(protocols: Sequence[EvaluationProtocol]) -> str:
    if not protocols:
        return "## 評価条件\n\nEvaluation Protocolが登録されていません。"
    body = "\n\n".join(
        f"### {protocol.id}\n\n{_protocol_items(protocol)}" for protocol in protocols
    )
    note = (
        "\n\n異なるEvaluation Protocolで得たスコアは比較できない。"
        "評価結果はProtocolごとに分けて示す。"
        if len(protocols) > 1
        else ""
    )
    return f"## 評価条件\n\n{body}{note}"


def _protocol_items(protocol: EvaluationProtocol) -> str:
    items = [
        "用途：" + ("最終確認用" if protocol.role == ProtocolRole.HOLDOUT else "モデル選択用"),
        f"評価指標：{protocol.metric.name}（{_direction(protocol.metric.direction)}）",
        f"評価対象：{protocol.population}",
        f"分割：{protocol.split}",
        f"利用できる特徴量の時点：{protocol.feature_cutoff}",
        f"正解ラベル：DatasetSnapshot `{protocol.labels.dataset_id}`"
        f"（sha256:{protocol.label_snapshot_digest[:12]}）",
        (
            f"Evaluator：{protocol.evaluator_version}"
            if protocol.scoring_script is None
            else "採点スクリプト：`"
            + " ".join(protocol.scoring_script.command)
            + f"`（sha256:{protocol.scoring_script.code_digest[:12]}）、"
            + f"採点するArtifact：{'、'.join(protocol.required_artifacts)}"
        ),
    ]
    if protocol.description:
        items.insert(0, f"説明：{protocol.description}")
    return "\n".join(f"- {item}" for item in items)


def _holdout_section(records: ResearchRecords) -> str:
    """最終確認用のProtocolごとに、評価した回数とRunを示す。"""
    heading = "## 最終確認用の評価"
    holdouts = [p for p in records.protocols if p.role == ProtocolRole.HOLDOUT]
    if not holdouts:
        return f"{heading}\n\n最終確認用のEvaluation Protocolは登録されていません。"
    blocks = []
    for protocol in holdouts:
        runs = [run for run in records.runs if run.spec.evaluation_protocol_id == protocol.id]
        lines = [f"### {protocol.id}", "", f"このProtocolで評価した回数は {len(runs)} 回である。"]
        if runs:
            lines += ["", _ranking_table(records, protocol)]
        blocks.append("\n".join(lines))
    return (
        f"{heading}\n\n最終確認用のスコアは、採用済みのRunと同じ条件を確かめるためのもので、"
        "モデルや設定の選び直しには使わない。\n\n" + "\n\n".join(blocks)
    )


def _approaches_section(records: ResearchRecords) -> str:
    approach_by_candidate = {
        candidate.id: candidate.approach_id for candidate in records.candidates
    }
    rows = []
    for approach in records.approaches:
        candidates = [c for c in records.candidates if c.approach_id == approach.id]
        runs = [
            run
            for run in records.runs
            if approach_by_candidate.get(run.spec.candidate_id) == approach.id
        ]
        verified = [run for run in runs if run.status == RunStatus.VERIFIED]
        rows.append(
            [
                f"`{approach.id}`",
                approach.description,
                f"`{approach.branch}`" if approach.branch else "なし",
                str(len(candidates)),
                f"{len(verified)} / {len(runs)}",
            ]
        )
    return "## 解法の系列（Approach）\n\n" + _table(
        ["Approach", "説明", "研究ブランチ", "Candidateの数", "Runの数（検証済み / 全体）"],
        rows,
        empty="Approachが登録されていません。",
    )


def _candidates_section(candidates: Sequence[Candidate]) -> str:
    rows = []
    for candidate in candidates:
        revision = candidate.revision
        if revision is None:
            position = "Gitの管理外"
        else:
            position = f"`{revision.branch or 'HEAD'}` の `{revision.commit[:12]}`"
            if revision.dirty:
                position += "に、コミットしていない変更を加えたもの"
        rows.append(
            [
                f"`{candidate.id}`",
                f"`{candidate.approach_id}`",
                f"sha256:{candidate.code_digest[:12]}"
                + ("（コードは削除済み）" if candidate.code_removed_at else ""),
                position,
                candidate.description,
            ]
        )
    return "## Candidate\n\n" + _table(
        ["Candidate", "Approach", "コードBundle", "保存時のGit上の位置", "説明"],
        rows,
        empty="Candidateが登録されていません。",
    )


def _ranking_table(
    records: ResearchRecords, protocol: EvaluationProtocol, limit: int | None = None
) -> str:
    approach_by_candidate = {
        candidate.id: candidate.approach_id for candidate in records.candidates
    }
    accepted = {acceptance.run_id for acceptance in records.acceptances}
    scored = [
        (run, records.results[run.id])
        for run in records.runs
        if run.spec.evaluation_protocol_id == protocol.id and run.id in records.results
    ]
    scored.sort(
        key=lambda entry: entry[1].value,
        reverse=protocol.metric.direction == MetricDirection.MAXIMIZE,
    )
    rows = [
        [
            str(rank),
            f"`{run.id}`",
            f"{result.value:.6g}",
            f"`{approach_by_candidate.get(run.spec.candidate_id, '')}`",
            f"`{run.spec.candidate_id}`",
            str(run.spec.seed),
            f"`{run.spec.train_dataset_id}`" if run.spec.train_dataset_id else "なし",
            _parameters(run),
            "採用" if run.id in accepted else "",
        ]
        for rank, (run, result) in enumerate(scored[:limit], start=1)
    ]
    return _table(
        [
            "順位",
            "Run",
            protocol.metric.name,
            "Approach",
            "Candidate",
            "seed",
            "学習データ",
            "設定",
            "採用",
        ],
        rows,
        empty="検証済みのRunはありません。",
    )


def _acceptances_section(records: ResearchRecords) -> str:
    rows = [
        [f"`{acceptance.run_id}`", _score(records, acceptance.run_id), acceptance.reason]
        for acceptance in records.acceptances
    ]
    return "## 採用したRun\n\n" + _table(
        ["Run", "スコア", "採用の理由"], rows, empty="採用したRunはありません。"
    )


def _promotions_section(
    records: ResearchRecords, promotions: Sequence[Promotion], heading: str
) -> str:
    if not promotions:
        return f"{heading}\n\n該当する統合はありません。"
    blocks = []
    for promotion in promotions:
        sources = "、".join(
            f"`{run_id}`（{_score(records, run_id)}）" for run_id in promotion.source_run_ids
        )
        items = [
            f"状態：{promotion.status}",
            f"統合用ブランチ：`{promotion.branch}`（分岐元 `{promotion.base_branch}`）",
            f"採用元のRun：{sources}",
        ]
        if promotion.reevaluated_run_id:
            run_id = promotion.reevaluated_run_id
            items.append(f"統合後のコードを評価したRun：`{run_id}`（{_score(records, run_id)}）")
        else:
            items.append("統合後のコードを評価したRun：未記録")
        if promotion.merge_commit:
            items.append(f"統合したcommit：`{promotion.merge_commit[:12]}`")
        if promotion.pull_request:
            items.append(f"Pull Request：{promotion.pull_request}")
        blocks.append(f"### {promotion.id}\n\n" + "\n".join(f"- {item}" for item in items))
    return f"{heading}\n\n" + "\n\n".join(blocks)


def _unscored_section(
    records: ResearchRecords,
    runs: Sequence[Run],
    heading: str = "## 検証済みにならなかったRun",
) -> str:
    rows = [
        [
            f"`{run.id}`",
            str(run.status),
            f"`{run.spec.candidate_id}`",
            f"`{run.spec.evaluation_protocol_id}`",
            _parameters(run),
            run.status_reason or "",
        ]
        for run in runs
    ]
    return f"{heading}\n\n" + _table(
        ["Run", "状態", "Candidate", "Evaluation Protocol", "設定", "理由"],
        rows,
        empty="該当するRunはありません。",
    )


def _notes_section(records: ResearchRecords) -> str:
    heading = "## 研究上の判断と知見（tk）"
    if records.research_notes is None:
        return f"{heading}\n\n{records.research_notes_unavailable}"
    return f"{heading}\n\n~~~text\n{records.research_notes}\n~~~"


def _runs_with(runs: Sequence[Run], statuses: Sequence[RunStatus]) -> list[Run]:
    return [run for run in runs if run.status in statuses]


def _score(records: ResearchRecords, run_id: str) -> str:
    result = records.results.get(run_id)
    return f"{result.metric_name} {result.value:.6g}" if result else "スコアなし"


def _reason(run: Run) -> str:
    return f"（{run.status_reason}）" if run.status_reason else ""


def _parameters(run: Run) -> str:
    return f"`{json.dumps(run.spec.parameters, ensure_ascii=False, sort_keys=True)}`"


def _direction(direction: MetricDirection) -> str:
    return "小さいほどよい" if direction == MetricDirection.MINIMIZE else "大きいほどよい"


def _table(headers: Sequence[str], rows: Sequence[Sequence[str]], *, empty: str) -> str:
    if not rows:
        return empty
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    lines += ["| " + " | ".join(_cell(value) for value in row) + " |" for row in rows]
    return "\n".join(lines)


def _cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ")

