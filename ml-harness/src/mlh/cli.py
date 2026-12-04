"""mlhコマンドの入口。引数と出力の変換だけを行い、処理はuse_casesへ依頼する。"""

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

import yaml

from mlh.models.dataset import DatasetRole
from mlh.models.errors import MlhError
from mlh.models.experiment import Run, RunStatus
from mlh.use_cases import (
    activity_control,
    adoption,
    alphaevolve_search,
    budget_tracking,
    data_extraction,
    experiment_setup,
    registry_replication,
    research_branches,
    research_summary,
    run_execution,
    run_reporting,
    storage_cleanup,
)
from mlh.use_cases.project import Project, init_project, open_project
from mlh.use_cases.research_branches import DEFAULT_BASE_BRANCH

EXIT_OK = 0
EXIT_ERROR = 1
# コマンドは完了したが、Runがverifiedにならなかった。
EXIT_RUN_NOT_VERIFIED = 3
EXIT_INTERRUPTED = 130


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        code = args.handler(args)
    except MlhError as error:
        print(f"error: {error}", file=sys.stderr)
        code = EXIT_ERROR
    except KeyboardInterrupt:
        # Ctrl-Cで止めたときも、`mlh stop` と同じ状態にしてから終わる。
        print("\n中断されました。実行中の作業を止めます", file=sys.stderr)
        try:
            _stop(args)
        except MlhError as error:
            print(f"error: {error}", file=sys.stderr)
        code = EXIT_INTERRUPTED
    _replicate_registry(args)
    return code


def _replicate_registry(args: argparse.Namespace) -> None:
    """コマンドがRegistryを変えていれば、mlh.yamlのregistry_backupへ複製する。

    複製に失敗しても、コマンドの結果は変えない。次のコマンドの終了時にもう一度試みる。
    """
    try:
        project = open_project(args.project)
    except MlhError:
        return
    try:
        registry_replication.replicate_if_changed(project)
    except MlhError as error:
        print(
            f"warning: Registryを複製できませんでした: {error}\n"
            "  他のPCの記録を取り込むには `mlh registry pull`、"
            "手元の記録で上書きするには `mlh registry push --force` を実行してください",
            file=sys.stderr,
        )
    finally:
        project.registry.close()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mlh", description="機械学習研究の実験条件・評価結果・実行状態を記録する"
    )
    parser.add_argument(
        "--project", type=Path, default=Path.cwd(), help="ML Projectのディレクトリ（既定: 現在地）"
    )
    parser.add_argument("--json", action="store_true", help="結果をJSONで出力する")
    commands = parser.add_subparsers(dest="command", required=True)

    init = commands.add_parser("init", help="ML Projectに .mlh/ を作る")
    init.set_defaults(handler=_init)

    dataset = commands.add_parser("dataset", help="データSnapshot").add_subparsers(required=True)
    register = dataset.add_parser("register", help="データを複製して保存し、登録する")
    register.add_argument("dataset_id")
    register.add_argument("path", type=Path, help="保存するファイルまたはディレクトリ")
    register.add_argument("--role", choices=[role.value for role in DatasetRole], required=True)
    register.add_argument(
        "--source-file", type=Path, help="SQL・参照テーブル・取得時点など出所を記述したYAML/JSON"
    )
    register.set_defaults(handler=_dataset_register)
    restore = dataset.add_parser(
        "restore", help="登録済みのDatasetSnapshotのファイルを、内容を確かめて置き直す"
    )
    restore.add_argument("dataset_id")
    restore.add_argument("path", type=Path)
    restore.set_defaults(handler=_dataset_restore)
    query = dataset.add_parser(
        "query", help="mlh.yamlのdata_accessの範囲でSQLを実行し、結果を保存して登録する"
    )
    query.add_argument("dataset_id")
    query.add_argument("--sql", type=Path, required=True, help="SELECT文を書いたファイル")
    query.add_argument("--role", choices=[role.value for role in DatasetRole], required=True)
    query.add_argument(
        "--param",
        dest="parameters",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="SQLの @NAME に渡す値（複数指定可）",
    )
    query.set_defaults(handler=_dataset_query)

    protocol = commands.add_parser("protocol", help="Evaluation Protocol").add_subparsers(
        required=True
    )
    register = protocol.add_parser("register", help="評価条件を固定する")
    register.add_argument("definition_file", type=Path)
    register.set_defaults(handler=_protocol_register)

    scoring = commands.add_parser("scoring", help="採点スクリプト").add_subparsers(required=True)
    scoring_init = scoring.add_parser(
        "init", help="採点スクリプトの入出力の型と、採点の関数のひな形をディレクトリに置く"
    )
    scoring_init.add_argument("directory", type=Path)
    scoring_init.set_defaults(handler=_scoring_init)

    approach = commands.add_parser("approach", help="解法の系列").add_subparsers(required=True)
    create = approach.add_parser("create", help="新しいApproachを登録する")
    create.add_argument("approach_id")
    create.add_argument("--description", default="")
    create.add_argument(
        "--worktree", action="store_true", help="研究ブランチ approach/<ID> とworktreeも作る"
    )
    create.add_argument("--base", default=DEFAULT_BASE_BRANCH, help="研究ブランチの分岐元")
    create.set_defaults(handler=_approach_create)
    worktree = approach.add_parser(
        "worktree", help="登録済みのApproachに研究ブランチとworktreeを作る"
    )
    worktree.add_argument("approach_id")
    worktree.add_argument("--base", default=DEFAULT_BASE_BRANCH, help="研究ブランチの分岐元")
    worktree.set_defaults(handler=_approach_worktree)

    branch = commands.add_parser("branch", help="Approach内の分岐").add_subparsers(required=True)
    create = branch.add_parser(
        "create", help="同じApproachで競合する変更を並行して進めるbranchとworktreeを作る"
    )
    create.add_argument("approach_id")
    create.add_argument("name")
    create.set_defaults(handler=_branch_create)

    candidate = commands.add_parser("candidate", help="実装のSnapshot").add_subparsers(
        required=True
    )
    capture = candidate.add_parser("capture", help="実装を不変のCandidateとして保存する")
    capture.add_argument("source_dir", type=Path)
    capture.add_argument("--approach", required=True)
    capture.add_argument("--id", dest="candidate_id")
    capture.add_argument(
        "--defaults-file", help="設定項目とデフォルト値を記述した、実装内のYAML/JSONの相対パス"
    )
    capture.add_argument("--description", default="")
    capture.set_defaults(handler=_candidate_capture)

    export = candidate.add_parser("export", help="Candidateのコードをディレクトリへ書き出す")
    export.add_argument("candidate_id")
    export.add_argument("destination", type=Path)
    export.set_defaults(handler=_candidate_export)

    run = commands.add_parser("run", help="Runの実行と状態").add_subparsers(required=True)
    submit = run.add_parser("submit", help="Runを登録して実行する")
    submit.add_argument("spec_file", type=Path)
    submit.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="Run Specのparametersを上書きする（複数指定可）",
    )
    submit.add_argument("--seed", type=int, help="Run Specのseedを上書きする")
    submit.add_argument(
        "--replicate", action="store_true", help="同じ条件の独立した再現実験として新Runを作る"
    )
    submit.add_argument("--no-wait", action="store_true", help="ジョブの終了を待たずに戻る")
    submit.set_defaults(handler=_run_submit)

    status = run.add_parser("status", help="Runの条件・Attempt・結果を表示する")
    status.add_argument("run_id")
    status.set_defaults(handler=_run_status)

    sync = run.add_parser("sync", help="実行先の状態を取り込み、終了したRunを検証する")
    sync.add_argument("run_id", nargs="?", help="省略すると未確定の全Runを対象にする")
    sync.set_defaults(handler=_run_sync)

    retry = run.add_parser("retry", help="failedのRunを新しいAttemptで再試行する")
    retry.add_argument("run_id")
    retry.add_argument(
        "--declare-lost", action="store_true", help="unknownのAttemptを打ち切ってから再試行する"
    )
    retry.add_argument("--no-wait", action="store_true")
    retry.set_defaults(handler=_run_retry)

    cancel = run.add_parser("cancel", help="実行中のRunを中止する")
    cancel.add_argument("run_id")
    cancel.set_defaults(handler=_run_cancel)

    listing = run.add_parser("list", help="Runの一覧を表示する")
    listing.set_defaults(handler=_run_list)

    compare = commands.add_parser("compare", help="比較可能なRunの評価結果を並べる")
    compare.add_argument("run_ids", nargs="*")
    compare.add_argument("--protocol", help="このEvaluation Protocolの検証済みRunを比較する")
    compare.set_defaults(handler=_compare)

    accept = commands.add_parser("accept", help="検証済みのRunを理由付きで採用する")
    accept.add_argument("run_id")
    accept.add_argument("--reason", required=True)
    accept.set_defaults(handler=_accept)

    promote = commands.add_parser("promote", help="採用したRunのmainへの統合").add_subparsers(
        required=True
    )
    prepare = promote.add_parser("prepare", help="統合用ブランチとworktreeを作る")
    prepare.add_argument("promotion_id")
    prepare.add_argument(
        "--run", dest="run_ids", action="append", required=True, help="採用元のRun（複数指定可）"
    )
    prepare.add_argument("--base", default=DEFAULT_BASE_BRANCH, help="統合先のbranch")
    prepare.set_defaults(handler=_promote_prepare)
    reevaluate = promote.add_parser(
        "reevaluate", help="統合用ブランチのコードを評価したRunを記録する"
    )
    reevaluate.add_argument("promotion_id")
    reevaluate.add_argument("--run", dest="run_id", required=True)
    reevaluate.set_defaults(handler=_promote_reevaluate)
    complete = promote.add_parser("complete", help="統合したcommitを記録する")
    complete.add_argument("promotion_id")
    complete.add_argument("--merge-commit", required=True)
    complete.add_argument("--pull-request", help="Pull RequestのURL")
    complete.set_defaults(handler=_promote_complete)

    alphaevolve = commands.add_parser("alphaevolve", help="AlphaEvolveによる探索").add_subparsers(
        required=True
    )
    start = alphaevolve.add_parser(
        "start", help="検証済みのRunを出発点に探索を開始し、終了まで評価を続ける"
    )
    start.add_argument("campaign_id")
    start.add_argument("--seed-run", required=True, help="出発点にする検証済みのRun")
    start.add_argument(
        "--evolve-file", required=True, help="書き換えてよい範囲の印を付けた、実装内のファイル"
    )
    start.add_argument("--max-programs", type=int, required=True, help="評価するProgramの数")
    start.add_argument(
        "--concurrency", type=int, default=1, help="同時に評価するProgramの数（既定は1）"
    )
    start.add_argument(
        "--description-file", type=Path, required=True, help="問題・目的・制約を書いたファイル"
    )
    start.set_defaults(handler=_alphaevolve_start)
    resume = alphaevolve.add_parser(
        "resume", help="途中で止まった探索につなぎ直し、残りのProgramの評価を続ける"
    )
    resume.add_argument("campaign_id")
    resume.add_argument(
        "--concurrency", type=int, default=1, help="同時に評価するProgramの数（既定は1）"
    )
    resume.set_defaults(handler=_alphaevolve_resume)
    status = alphaevolve.add_parser("status", help="探索で評価したRunを指標のよい順に表示する")
    status.add_argument("campaign_id")
    status.set_defaults(handler=_alphaevolve_status)

    stop = commands.add_parser("stop", help="実行中の探索と、終了を待っているmlhのコマンドを止める")
    stop.add_argument(
        "--all",
        dest="cancel_remote",
        action="store_true",
        help="Vertex AIで動いているジョブも中止する（指定しなければ動かしたままにする）",
    )
    stop.set_defaults(handler=_stop)

    registry = commands.add_parser("registry", help="RegistryのGCSへの複製").add_subparsers(
        required=True
    )
    push = registry.add_parser("push", help="RegistryとコードBundleを複製先へ上げる")
    push.add_argument("--force", action="store_true", help="複製先の版を確かめずに上書きする")
    push.set_defaults(handler=_registry_push)
    pull = registry.add_parser("pull", help="複製先のRegistryとコードBundleを手元へ取り込む")
    pull.add_argument("--project-key", help=".mlh/ のないディレクトリで、取り込むML Projectの鍵")
    pull.add_argument("--force", action="store_true", help="手元の複製していない変更を捨てる")
    pull.set_defaults(handler=_registry_pull)
    status = registry.add_parser("status", help="ML Projectの鍵と、複製の状態を表示する")
    status.set_defaults(handler=_registry_status)

    budget = commands.add_parser("budget", help="使用量と、mlh.yamlのbudgetの上限を表示する")
    budget.set_defaults(handler=_budget)

    cleanup = commands.add_parser(
        "cleanup", help="残す理由のなくなったRunの出力とCandidateのコードを表示し、削除する"
    )
    cleanup.add_argument(
        "--keep-top",
        type=int,
        default=storage_cleanup.DEFAULT_KEEP_TOP,
        help="Evaluation Protocolごとに、出力とコードを残す上位のRunの数",
    )
    cleanup.add_argument("--apply", action="store_true", help="表示した対象を実際に削除する")
    cleanup.set_defaults(handler=_cleanup)

    tk = commands.add_parser("tk", help="tkとの連携").add_subparsers(required=True)
    link = tk.add_parser("link", help="研究上の判断と知見を記録するtkのタスクを関連付ける")
    link.add_argument("task_id")
    link.set_defaults(handler=_tk_link)

    report = commands.add_parser("report", help="研究レポートをMarkdownで出力する")
    report.add_argument("--out", type=Path, help="出力先のファイル（省略時は標準出力）")
    report.set_defaults(handler=_report)

    context = commands.add_parser(
        "context", help="次のエージェントセッションへ渡す情報をMarkdownで出力する"
    )
    context.set_defaults(handler=_context)
    return parser


# --- 各コマンド ---


def _init(args: argparse.Namespace) -> int:
    project = init_project(args.project)
    _emit(args, {"project_root": project.files.project_root}, f"{project.files.project_root}")
    return EXIT_OK


def _dataset_register(args: argparse.Namespace) -> int:
    source = _read_document(args.source_file) if args.source_file else None
    if source is not None and not isinstance(source, Mapping):
        raise MlhError(f"{args.source_file} は出所のマッピングで記述してください")
    dataset = experiment_setup.register_dataset(
        _open(args), args.dataset_id, args.path, DatasetRole(args.role), source
    )
    _emit(args, dataset, f"{dataset.id}  {dataset.role}  sha256:{dataset.content_digest[:12]}")
    return EXIT_OK


def _dataset_query(args: argparse.Namespace) -> int:
    try:
        sql = args.sql.read_text()
    except OSError as error:
        raise MlhError(f"{args.sql} を読めません: {error}") from error
    dataset = data_extraction.extract_dataset(
        _open(args),
        args.dataset_id,
        sql,
        DatasetRole(args.role),
        _key_values("--param", args.parameters),
    )
    _emit(
        args,
        dataset,
        f"{dataset.id}  {dataset.role}  sha256:{dataset.content_digest[:12]}"
        f"  {dataset.source['row_count']}行  {dataset.source['bytes_billed']:,}バイト課金",
    )
    return EXIT_OK


def _protocol_register(args: argparse.Namespace) -> int:
    definition = _read_document(args.definition_file)
    if not isinstance(definition, Mapping):
        raise MlhError(f"{args.definition_file} はProtocolのマッピングで記述してください")
    protocol = experiment_setup.register_protocol(
        _open(args), definition, base_dir=args.definition_file.resolve().parent
    )
    _emit(
        args,
        protocol,
        f"{protocol.id}  {protocol.metric.name}({protocol.metric.direction})"
        f"  sha256:{protocol.digest[:12]}",
    )
    return EXIT_OK


def _scoring_init(args: argparse.Namespace) -> int:
    created = experiment_setup.start_scoring_script(args.directory)
    _emit(
        args,
        {"created": created},
        "\n".join(str(path) for path in created) or "置くファイルはありません（既にあります）",
    )
    return EXIT_OK


def _approach_create(args: argparse.Namespace) -> int:
    project = _open(args)
    approach = experiment_setup.create_approach(project, args.approach_id, args.description)
    if not args.worktree:
        _emit(args, {"approach": approach, "worktree": None}, approach.id)
        return EXIT_OK
    return _emit_approach_worktree(args, project)


def _approach_worktree(args: argparse.Namespace) -> int:
    return _emit_approach_worktree(args, _open(args))


def _emit_approach_worktree(args: argparse.Namespace, project: Project) -> int:
    directory = research_branches.create_approach_worktree(
        project, args.approach_id, base=args.base
    )
    approach = project.registry.get_approach(args.approach_id)
    _emit(
        args,
        {"approach": approach, "worktree": directory},
        f"{approach.id}  {approach.branch}  {directory}",
    )
    return EXIT_OK


def _branch_create(args: argparse.Namespace) -> int:
    branch, directory = research_branches.create_variant_worktree(
        _open(args), args.approach_id, args.name
    )
    _emit(args, {"branch": branch, "worktree": directory}, f"{branch}  {directory}")
    return EXIT_OK


def _candidate_capture(args: argparse.Namespace) -> int:
    candidate, created = experiment_setup.capture_candidate(
        _open(args),
        args.approach,
        args.source_dir,
        candidate_id=args.candidate_id,
        defaults_file=args.defaults_file,
        description=args.description,
    )
    note = "新規" if created else "同じコードで登録済み"
    _emit(
        args,
        {"candidate": candidate, "created": created},
        f"{candidate.id}  sha256:{candidate.code_digest[:12]}  ({note})",
    )
    return EXIT_OK


def _candidate_export(args: argparse.Namespace) -> int:
    files = experiment_setup.export_candidate(_open(args), args.candidate_id, args.destination)
    _emit(
        args,
        {"destination": args.destination, "files": files},
        f"{args.destination}  {len(files)}ファイル",
    )
    return EXIT_OK


def _alphaevolve_start(args: argparse.Namespace) -> int:
    try:
        description = args.description_file.read_text()
    except OSError as error:
        raise MlhError(f"{args.description_file} を読めません: {error}") from error
    campaign = alphaevolve_search.start_search(
        _open(args),
        args.campaign_id,
        args.seed_run,
        args.evolve_file,
        max_programs=args.max_programs,
        problem_description=description,
        concurrency=args.concurrency,
    )
    _emit(args, campaign, f"{campaign.id}  {campaign.status}  {campaign.status_reason}")
    return EXIT_OK


def _alphaevolve_resume(args: argparse.Namespace) -> int:
    campaign = alphaevolve_search.resume_search(
        _open(args), args.campaign_id, concurrency=args.concurrency
    )
    _emit(args, campaign, f"{campaign.id}  {campaign.status}  {campaign.status_reason}")
    return EXIT_OK


def _alphaevolve_status(args: argparse.Namespace) -> int:
    summary = alphaevolve_search.summarize_search(_open(args), args.campaign_id)
    campaign, metric = summary.campaign, summary.protocol.metric
    seed_run, seed_result = summary.seed
    lines = [
        f"{campaign.id}  {campaign.status}  {campaign.status_reason or ''}",
        f"  AlphaEvolve側の名前: {campaign.external_id}",
        f"  出発点: {seed_run.id}  {metric.name} {seed_result.value:.6g}",
        f"  {metric.name}({metric.direction}) のよい順:",
    ]
    for rank, (run, result) in enumerate(summary.ranking, start=1):
        lines.append(f"  {rank:>4}  {run.id:<10} {result.value:>10.6g}  {run.spec.candidate_id}")
    for run in summary.unscored_runs:
        lines.append(f"     -  {run.id:<10} {run.status}  {run.status_reason or ''}")
    _emit(args, summary, "\n".join(lines))
    return EXIT_OK


def _run_submit(args: argparse.Namespace) -> int:
    spec = _read_document(args.spec_file)
    if not isinstance(spec, Mapping):
        raise MlhError(f"{args.spec_file} はRun Specのマッピングで記述してください")
    spec = _apply_overrides(spec, args.overrides, args.seed)
    run, created = run_execution.submit_run(
        _open(args), spec, replicate=args.replicate, wait=not args.no_wait
    )
    note = "" if created else "  (同じ条件で登録済みのRun。再現実験は --replicate)"
    _emit(args, {"run": run, "created": created}, _run_line(run) + note)
    return _run_exit_code(run, waited=not args.no_wait)


def _run_status(args: argparse.Namespace) -> int:
    detail = run_reporting.describe_run(_open(args), args.run_id)
    run = detail.run
    lines = [
        _run_line(run),
        f"  candidate: {run.spec.candidate_id}",
        f"  train_dataset: {run.spec.train_dataset_id}",
        f"  evaluation_protocol: {run.spec.evaluation_protocol_id}",
        f"  seed: {run.spec.seed}",
        f"  parameters: {json.dumps(run.spec.parameters, ensure_ascii=False, sort_keys=True)}",
        f"  command: {' '.join(run.spec.execution.command)}",
    ]
    for attempt in detail.attempts:
        lines.append(
            f"  attempt {attempt.number}: {attempt.status}"
            + (f"  exit={attempt.exit_code}" if attempt.exit_code is not None else "")
            + (f"  {attempt.failure_reason}" if attempt.failure_reason else "")
        )
        if "image" in attempt.environment:
            lines.append(f"    image: {attempt.environment['image']}")
        lines.append(f"    log: {detail.attempt_logs[attempt.id]}")
    if detail.result is not None:
        lines.append(f"  {detail.result.metric_name}: {detail.result.value:.6g}（検証済み）")
        for fold, value in detail.result.fold_values.items():
            lines.append(f"    fold {fold}: {value:.6g}")
        if detail.result.reported_metrics:
            reported = json.dumps(detail.result.reported_metrics, ensure_ascii=False)
            lines.append(f"  候補コードが出力した参考値: {reported}")
    _emit(args, detail, "\n".join(lines))
    return EXIT_OK


def _run_sync(args: argparse.Namespace) -> int:
    project = _open(args)
    if args.run_id:
        runs = [run_execution.sync_run(project, args.run_id)]
    else:
        runs = run_execution.sync_unsettled_runs(project)
    _emit(args, runs, "\n".join(_run_line(run) for run in runs) or "未確定のRunはありません")
    return EXIT_OK


def _run_retry(args: argparse.Namespace) -> int:
    run = run_execution.retry_run(
        _open(args), args.run_id, declare_lost=args.declare_lost, wait=not args.no_wait
    )
    _emit(args, run, _run_line(run))
    return _run_exit_code(run, waited=not args.no_wait)


def _run_cancel(args: argparse.Namespace) -> int:
    run = run_execution.cancel_run(_open(args), args.run_id)
    _emit(args, run, _run_line(run))
    return EXIT_OK


def _run_list(args: argparse.Namespace) -> int:
    runs = run_reporting.list_runs(_open(args))
    _emit(args, runs, "\n".join(_run_line(run) for run in runs) or "Runはありません")
    return EXIT_OK


def _compare(args: argparse.Namespace) -> int:
    comparison = run_reporting.compare_runs(
        _open(args), evaluation_protocol_id=args.protocol, run_ids=args.run_ids
    )
    protocol = comparison.protocol
    lines = [
        f"EvaluationProtocol: {protocol.id}  {protocol.metric.name}({protocol.metric.direction})",
        f"{'rank':>4}  {'run':<10} {protocol.metric.name:>10}  {'candidate':<24} {'seed':>6}"
        "  parameters",
    ]
    for entry in comparison.ranking:
        spec = entry.run.spec
        lines.append(
            f"{entry.rank:>4}  {entry.run.id:<10} {entry.result.value:>10.6g}"
            f"  {spec.candidate_id:<24} {spec.seed:>6}"
            f"  {json.dumps(spec.parameters, ensure_ascii=False, sort_keys=True)}"
        )
    _emit(args, comparison, "\n".join(lines))
    return EXIT_OK


def _accept(args: argparse.Namespace) -> int:
    acceptance = adoption.accept_run(_open(args), args.run_id, args.reason)
    _emit(args, acceptance, f"{acceptance.run_id}  accepted")
    return EXIT_OK


def _promote_prepare(args: argparse.Namespace) -> int:
    promotion, directory = adoption.prepare_promotion(
        _open(args), args.promotion_id, args.run_ids, base=args.base
    )
    _emit(
        args,
        {"promotion": promotion, "worktree": directory},
        f"{promotion.id}  {promotion.status}  {promotion.branch}  {directory}",
    )
    return EXIT_OK


def _promote_reevaluate(args: argparse.Namespace) -> int:
    promotion = adoption.record_reevaluation(_open(args), args.promotion_id, args.run_id)
    _emit(args, promotion, f"{promotion.id}  {promotion.status}  {promotion.reevaluated_run_id}")
    return EXIT_OK


def _promote_complete(args: argparse.Namespace) -> int:
    promotion = adoption.complete_promotion(
        _open(args), args.promotion_id, args.merge_commit, args.pull_request
    )
    _emit(args, promotion, f"{promotion.id}  {promotion.status}  {promotion.merge_commit}")
    return EXIT_OK


def _stop(args: argparse.Namespace) -> int:
    summary = activity_control.stop_activity(
        _open(args), cancel_remote=getattr(args, "cancel_remote", False)
    )
    lines = [
        "中止したRun: " + (", ".join(summary.cancelled_run_ids) or "なし"),
        "実行先で動かしたままのRun: " + (", ".join(summary.left_running_run_ids) or "なし"),
        "止めた探索: " + (", ".join(summary.stopped_campaign_ids) or "なし"),
    ]
    if summary.left_running_run_ids:
        lines.append("動かしたままのRunは、`mlh run sync` で結果を取り込めます")
    if summary.stopped_campaign_ids:
        lines.append("止めた探索は、`mlh alphaevolve resume <ID>` で続けられます")
    _emit(args, summary, "\n".join(lines))
    return EXIT_OK


def _dataset_restore(args: argparse.Namespace) -> int:
    dataset = registry_replication.restore_dataset(_open(args), args.dataset_id, args.path)
    _emit(args, dataset, f"{dataset.id}  {dataset.role}  sha256:{dataset.content_digest[:12]}")
    return EXIT_OK


def _registry_push(args: argparse.Namespace) -> int:
    project = _open(args)
    if not registry_replication.describe_replication(project).configured:
        raise MlhError("mlh.yaml に registry_backup がありません")
    pushed = registry_replication.replicate_if_changed(project, force=args.force)
    _emit(args, {"pushed": pushed}, "複製しました" if pushed else "前回の複製から変更はありません")
    return EXIT_OK


def _registry_pull(args: argparse.Namespace) -> int:
    status = registry_replication.pull_registry(
        args.project.resolve(), project_key=args.project_key, force=args.force
    )
    _emit(args, status, f"取り込みました（鍵 {status.project_key}）")
    return EXIT_OK


def _registry_status(args: argparse.Namespace) -> int:
    status = registry_replication.describe_replication(_open(args))
    lines = [
        f"ML Projectの鍵: {status.project_key}",
        f"複製先: {'mlh.yaml の registry_backup' if status.configured else '未設定'}",
        f"複製していない変更: {'あり' if status.has_unreplicated_changes else 'なし'}",
    ]
    _emit(args, status, "\n".join(lines))
    return EXIT_OK


def _budget(args: argparse.Namespace) -> int:
    lines = budget_tracking.describe_budget(_open(args))
    _emit(args, lines, "\n".join(lines))
    return EXIT_OK


def _cleanup(args: argparse.Namespace) -> int:
    plan = storage_cleanup.clean_up(_open(args), keep_top=args.keep_top, apply=args.apply)
    verb = "削除した" if plan.applied else "削除する"
    lines = [
        f"出力を{verb}Run（{len(plan.run_ids)}件）: " + (", ".join(plan.run_ids) or "なし"),
        f"コードを{verb}Candidate（{len(plan.candidate_ids)}件）: "
        + (", ".join(plan.candidate_ids) or "なし"),
        f"合計 {plan.bytes:,} バイト",
    ]
    if not plan.applied and (plan.run_ids or plan.candidate_ids):
        lines.append("実際に削除するには --apply を付けてください")
    _emit(args, plan, "\n".join(lines))
    return EXIT_OK


def _tk_link(args: argparse.Namespace) -> int:
    research_summary.link_tk_task(_open(args), args.task_id)
    _emit(args, {"tk_task_id": args.task_id}, args.task_id)
    return EXIT_OK


def _report(args: argparse.Namespace) -> int:
    document = research_summary.write_report(_open(args))
    if args.out is None:
        print(document, end="")
    else:
        args.out.write_text(document)
        _emit(args, {"path": args.out}, str(args.out))
    return EXIT_OK


def _context(args: argparse.Namespace) -> int:
    print(research_summary.describe_session_context(_open(args)), end="")
    return EXIT_OK


# --- 入出力の変換 ---


def _open(args: argparse.Namespace) -> Project:
    return open_project(args.project)


def _read_document(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text())
    except OSError as error:
        raise MlhError(f"{path} を読めません: {error}") from error
    except yaml.YAMLError as error:
        raise MlhError(f"{path} をYAML/JSONとして読めません: {error}") from error


def _apply_overrides(
    spec: Mapping[str, Any], overrides: Sequence[str], seed: int | None
) -> dict[str, Any]:
    wrapped = "run" in spec
    body = dict(spec["run"] if wrapped else spec)
    body["parameters"] = {**(body.get("parameters") or {}), **_key_values("--set", overrides)}
    if seed is not None:
        body["seed"] = seed
    return {"run": body} if wrapped else body


def _key_values(option: str, items: Sequence[str]) -> dict[str, Any]:
    values = {}
    for item in items:
        key, separator, value = item.partition("=")
        if not separator or not key:
            raise MlhError(f"{option} は KEY=VALUE の形で指定してください: {item!r}")
        try:
            values[key] = yaml.safe_load(value)
        except yaml.YAMLError as error:
            raise MlhError(f"{option} の値を読めません: {item!r}") from error
    return values


def _run_line(run: Run) -> str:
    reason = f"  {run.status_reason}" if run.status_reason else ""
    return f"{run.id}  {run.status}{reason}"


def _run_exit_code(run: Run, *, waited: bool) -> int:
    if waited and run.status != RunStatus.VERIFIED:
        return EXIT_RUN_NOT_VERIFIED
    return EXIT_OK


def _emit(args: argparse.Namespace, value: Any, text: str) -> None:
    if args.json:
        print(json.dumps(_plain(value), ensure_ascii=False, indent=2, default=str))
    else:
        print(text)


def _plain(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(item) for item in value]
    return value


if __name__ == "__main__":
    sys.exit(main())

