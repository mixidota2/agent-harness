import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { execFileSync } from "node:child_process";

const TASK_ID_RE = /\b(01[0-9A-HJKMNP-TV-Z]{10,24})\b/;
const CONTINUE_OR_TODO_RE =
	/(?:続けて|つづけて|続き|再開|今日(?:何|なに)?やる|やること(?:整理|確認|なんだっけ)|何やれば|これ進めて|進めておいて|タスク.*(?:確認|一覧|教えて|続けて|整理))/i;
const WRAP_UP_RE =
	/(?:今日は(?:もう|一旦|ここまでで|この辺で)?(?:終わり|終了|おわり)|終了しよう|終わりにしよう|続きは(?:明日|来週|次回)|一旦.*tkに記録|セッション.*リセット.*tkに記録|(?:寝る|帰る)から.*記録)/i;

type ExecRunner = (cmd: string, args: string[], cwd: string) => string;

function defaultRunner(cmd: string, args: string[], cwd: string): string {
	return execFileSync(cmd, args, {
		cwd,
		encoding: "utf8",
		timeout: 2500,
		stdio: ["ignore", "pipe", "ignore"],
	}).trim();
}

export default function tkHandoffExtension(pi: ExtensionAPI, customRunner?: ExecRunner): void {
	const run = customRunner ?? defaultRunner;
	const injectedKeys = new Set<string>();

	pi.on("session_start", async () => {
		injectedKeys.clear();
	});

	pi.on("tool_call", async (event) => {
		if (event.toolName !== "bash") return;
		const command = String((event.input as { command?: unknown })?.command ?? "");
		const tkErr = findTkCommandError(command);
		if (tkErr) {
			return {
				block: true,
				reason: tkErr,
			};
		}
	});

	pi.on("before_agent_start", async (event, ctx) => {
		if (event.messageType !== "user") return;
		const prompt = String(event.prompt ?? "").trim();
		if (!prompt) return;

		const intent = detectTkIntent(prompt);
		if (!intent) return;
		if (intent.kind !== "wrap_up" && injectedKeys.has(intent.dedupeKey)) return;

		const snapshot = buildTkContextSnapshot(intent, ctx?.cwd ?? process.cwd(), run);
		if (!snapshot) return;

		if (intent.kind !== "wrap_up") {
			injectedKeys.add(intent.dedupeKey);
		}
		return {
			message: {
				customType: "tk-handoff-context",
				content: snapshot,
				display: false,
			},
		};
	});

	pi.registerCommand("handoff", {
		description: "Audit and record current progress/decisions/findings/next-action to tk so the session can be cleanly reset (/new).",
		handler: async (args, ctx) => {
			const cwd = ctx.cwd ?? process.cwd();
			const trimmed = args.trim();
			const explicitId = extractTaskId(trimmed);
			const snapshot = collectHandoffSnapshot(explicitId, cwd, run);
			const prompt = buildHandoffPrompt(trimmed, snapshot);
			pi.sendUserMessage(prompt, { deliverAs: "followUp" });
			ctx.ui.notify("Queued tk handoff & session wrap-up prompt.", "info");
		},
	});

	pi.registerCommand("tk", {
		description: "Select an active tk task to continue, or pass a task ID / filter to resume immediately.",
		handler: async (args, ctx) => {
			const cwd = ctx.cwd ?? process.cwd();
			const trimmed = args.trim();
			const explicitId = extractTaskId(trimmed);
			if (explicitId) {
				pi.sendUserMessage(`${explicitId} これ続けて`, { deliverAs: "followUp" });
				ctx.ui.notify(`Queued continuation for ${explicitId}.`, "info");
				return;
			}

			const listOut = safeRun(run, "tk", ["list", "--all"], cwd);
			if (!listOut) {
				ctx.ui.notify("tk list returned no tasks or tk is unavailable.", "warning");
				return;
			}

			const tasks = parseTkTaskLines(listOut);
			if (tasks.length === 0) {
				ctx.ui.notify("No active tk tasks found.", "info");
				return;
			}

			if (!ctx.hasUI) {
				const top = tasks[0];
				pi.sendUserMessage(`${top.id} これ続けて`, { deliverAs: "followUp" });
				return;
			}

			const labels = tasks.map((t) => `${t.id} [${t.status}] ${t.summary}`);
			labels.push("Cancel");
			const choice = await ctx.ui.select("再開する tk タスクを選択", labels);
			if (!choice || choice === "Cancel") return;
			const chosenId = extractTaskId(choice);
			if (chosenId) {
				pi.sendUserMessage(`${chosenId} これ続けて`, { deliverAs: "followUp" });
				ctx.ui.notify(`Queued continuation for ${chosenId}.`, "info");
			}
		},
	});
}

type TkIntent = {
	kind: "task_id" | "general" | "wrap_up";
	taskId?: string;
	keyword?: string;
	dedupeKey: string;
};

function extractTaskId(text: string): string | undefined {
	return text.match(TASK_ID_RE)?.[1];
}

function detectTkIntent(prompt: string): TkIntent | null {
	const core = prompt.split(/\n\[(?:TK HANDOFF|TK WRAP-UP|EVIDENCE|DESIGN PLAN|PROPOSAL-ONLY)/)[0]?.trim() ?? prompt;
	const taskId = extractTaskId(core);
	if (WRAP_UP_RE.test(core)) {
		return {
			kind: "wrap_up",
			taskId,
			dedupeKey: `wrap_up:${taskId ?? "active"}`,
		};
	}
	if (taskId) {
		return {
			kind: "task_id",
			taskId,
			dedupeKey: `id:${taskId}`,
		};
	}
	if (!CONTINUE_OR_TODO_RE.test(core)) {
		return null;
	}
	const keyword = extractProjectKeyword(core);
	return {
		kind: "general",
		keyword,
		dedupeKey: `general:${keyword ?? "all"}`,
	};
}

function extractProjectKeyword(prompt: string): string | undefined {
	const m = prompt.match(/\b(dbt|orca|herdr|dotfiles)\b/i);
	return m ? m[1].toLowerCase() : undefined;
}

function safeRun(run: ExecRunner, cmd: string, args: string[], cwd: string): string {
	try {
		return run(cmd, args, cwd);
	} catch {
		return "";
	}
}

type ParsedTask = {
	id: string;
	status: string;
	summary: string;
};

function parseTkTaskLines(listOut: string): ParsedTask[] {
	const tasks: ParsedTask[] = [];
	for (const line of listOut.split(/\r?\n/)) {
		const m = line.match(/^(01[0-9A-HJKMNP-TV-Z]{10,24})\s+(\S+)\s+(.+)$/);
		if (m) {
			tasks.push({ id: m[1], status: m[2], summary: m[3].trim() });
		}
	}
	return tasks;
}

function filterActiveTkListLines(listOut: string): string {
	const kept: string[] = [];
	let omittedDone = 0;
	for (const line of listOut.split(/\r?\n/)) {
		if (!line.trim()) continue;
		if (/^\s*01[0-9A-HJKMNP-TV-Z]{10,24}\s+done\b/.test(line)) {
			omittedDone += 1;
			continue;
		}
		kept.push(line);
	}
	if (omittedDone > 0) {
		kept.push(`... (${omittedDone} done tasks omitted; run \`tk list --all\` if needed)`);
	}
	return kept.join("\n");
}

function inferCwdKeywords(cwd: string): string[] {
	const base = (cwd.split(/[\\/]/).filter(Boolean).pop() ?? "").toLowerCase();
	if (!base) return [];
	const kws: string[] = [];
	if (base.includes("dbt")) kws.push("dbt");
	if (kws.length === 0 && base.length >= 3) kws.push(base);
	return kws;
}

function selectRelevantTaskIds(tasks: ParsedTask[], cwd: string, keyword?: string): string[] {
	if (keyword) {
		const byKw = tasks.filter((t) => t.status !== "done" && t.summary.toLowerCase().includes(keyword));
		if (byKw.length > 0) return byKw.slice(0, 2).map((t) => t.id);
	}
	const inProgress = tasks.filter((t) => t.status === "in_progress");
	const cwdKws = inferCwdKeywords(cwd);
	if (cwdKws.length > 0) {
		const matched = inProgress.filter((t) => {
			const lower = t.summary.toLowerCase();
			return cwdKws.some((kw) => lower.includes(kw));
		});
		if (matched.length > 0) return matched.slice(0, 2).map((t) => t.id);
	}
	return inProgress.slice(0, 2).map((t) => t.id);
}

function buildTkContextSnapshot(intent: TkIntent, cwd: string, run: ExecRunner): string {
	if (intent.kind === "wrap_up") {
		const snap = collectHandoffSnapshot(intent.taskId, cwd, run);
		if (!snap) return "";
		return [
			"[TK WRAP-UP & AUDIT CONTEXT]",
			"セッションの区切り・終了指示に合わせて、`tk` と `git` の最新状態を事前取得しました（再度 `tk list` や `tk show` を叩き直す必要はありません）。",
			"以下の監査・記録を実施して完了報告してください：",
			"1. 今回の進捗・検証結果・残課題を対象タスクに `tk log <ID> --summary \"...\" --details \"...\" --next-action \"...\"` で記録する。",
			"2. 新たに確定した判断（`decision`）・事実（`finding`）・ブロッカー（`blocker`）・問い（`question`）・仮説（`hypothesis`）があれば上記で得た `--log-id` を使って `tk record add` し、解消済みの既存 record があれば `tk record resolve` / `obsolete` / `--supersedes` で整理する。",
			"3. タスク状態（`todo` / `in_progress` / `in_review` / `done`）を実態に合わせる。",
			snap,
		].join("\n\n");
	}

	const sections: string[] = [
		"[TK HANDOFF CONTEXT]",
		"ユーザーのタスク継続・確認指示に合わせて、`tk` と `git` の最新状態を事前取得しました（再度 `tk list` や `tk show` を叩き直す必要はありません。なお `tk task list` / `tk task show` というサブコマンドは存在しないため使わないでください）。",
		"主な `tk` コマンド構文: `tk list --all`, `tk show <ID> --logs 10`, `tk log <ID> --summary \"...\" --details \"...\" --next-action \"...\"`, `tk status <ID> <todo|in_progress|in_review|done>`, `tk record add <ID> --kind <decision|finding|blocker|question|hypothesis> ...`",
	];

	if (intent.kind === "task_id" && intent.taskId) {
		const showOut = safeRun(run, "tk", ["show", intent.taskId, "--logs", "8"], cwd);
		if (!showOut) return "";
		sections.push(`### tk show ${intent.taskId} --logs 8\n${showOut}`);
	} else {
		const listOut = safeRun(run, "tk", ["list", "--all"], cwd);
		if (!listOut) return "";
		sections.push(`### tk active tasks\n${filterActiveTkListLines(listOut)}`);

		const tasks = parseTkTaskLines(listOut);
		const targetIds = selectRelevantTaskIds(tasks, cwd, intent.keyword);

		for (const id of targetIds) {
			const showOut = safeRun(run, "tk", ["show", id, "--logs", "6"], cwd);
			if (showOut) {
				sections.push(`### tk show ${id} --logs 6\n${showOut}`);
			}
		}
	}

	const gitStatus = safeRun(run, "git", ["status", "-s"], cwd);
	if (gitStatus) {
		sections.push(`### git status -s\n${gitStatus}`);
	}

	return sections.join("\n\n");
}

function collectHandoffSnapshot(explicitId: string | undefined, cwd: string, run: ExecRunner): string {
	const parts: string[] = [];
	const listOut = safeRun(run, "tk", ["list", "--all"], cwd);
	if (listOut) parts.push(`### tk active tasks\n${filterActiveTkListLines(listOut)}`);

	const targetIds: string[] = [];
	if (explicitId) {
		targetIds.push(explicitId);
	} else if (listOut) {
		targetIds.push(...selectRelevantTaskIds(parseTkTaskLines(listOut), cwd));
	}

	for (const id of targetIds.slice(0, 2)) {
		const showOut = safeRun(run, "tk", ["show", id, "--logs", "5"], cwd);
		if (showOut) parts.push(`### tk show ${id} --logs 5\n${showOut}`);
	}

	const gitStatus = safeRun(run, "git", ["status", "-s"], cwd);
	if (gitStatus) parts.push(`### git status -s\n${gitStatus}`);

	return parts.join("\n\n");
}

function buildHandoffPrompt(userNote: string, snapshot: string): string {
	const noteSection = userNote ? `\nユーザーからの補足・対象指定:\n${userNote}\n` : "";
	return `現在のセッションを区切って新しいセッション（/new）へ引き継げるよう、tk（tasukura）の記録と監査を行ってください。${noteSection}
手順:
1. 今回のセッションで実施した進捗・検証結果・残課題を整理し、対象タスクに \`tk log <ID> --summary "..." --details "..." --next-action "..."\` で記録する（ステータス変更が必要なら \`tk status <ID> <todo|in_progress|in_review|done>\` も実行）。
2. 新たに確定した設計判断（\`decision\`）、判明した事実（\`finding\`）、ブロッカー（\`blocker\`）、未決の問い（\`question\`）、仮説（\`hypothesis\`）があれば \`tk record add\` で追加し、解消・更新された既存 record があれば \`resolve\` / \`supersede\` / \`obsolete\` する。
3. 次の新しいセッションで \`<ID> これ続けて\` と伝えるだけで即座に再開できるよう、現在の状態と次のアクションを簡潔に報告する。

現在の tk / git 状態:
${snapshot || "(取得なし)"}`;
}

function findTkCommandError(command: string): string | undefined {
	if (!/\btk\b/.test(command)) return undefined;
	const normalized = command.replace(/\\\n/g, " ").trim();
	const segments = normalized.split(/(?:&&|\|\||;|\n|\$\()/).map((s) => s.trim()).filter(Boolean);
	for (const seg of segments) {
		const m = seg.match(/^(?:[A-Za-z_][A-Za-z0-9_]*=\S+\s+)*tk\s+(.+)$/);
		if (!m) continue;
		const rest = m[1].trim();
		if (!rest || /(?:^|\s)(?:--help|-h)(?:\s|$)/.test(rest)) continue;

		if (/^(?:task|tasks)\b/.test(rest)) {
			return "Invalid tk command (`tk task` does not exist). Use `tk list --all`, `tk show <id> --logs 8`, `tk add \"Title\" --description \"...\"`, or `tk status <id> <todo|in_progress|in_review|done>`.";
		}
		if (/^records\b/.test(rest)) {
			return "Invalid tk command (`tk records` does not exist). Use `tk record list <task_id> [--kind X] [--all]` or `tk record add <task_id> --kind <kind> --log-id <log_id> --summary \"...\"`.";
		}
		if (/^(?:finding|decision|blocker|question|hypothesis)\b/.test(rest)) {
			return "Invalid tk subcommand. Use `tk record add <task_id> --kind <decision|finding|blocker|question|hypothesis> --log-id <log_id> --summary \"...\" [--details \"...\"]`.";
		}
		if (/^record\s+supersede\b/.test(rest)) {
			return "Invalid tk command (`tk record supersede` does not exist). Supersede by adding a new record with `--supersedes <old_record_id>`: `tk record add <task_id> --kind <kind> --log-id <log_id> --supersedes <old_record_id> --summary \"...\"`.";
		}
		if (/^record\s+list\b/.test(rest) && /(?:^|\s)--limit\b/.test(rest)) {
			return "Invalid tk option (`tk record list` does not accept `--limit`). Use `tk record list <task_id> [--kind X] [--all]`.";
		}
		if (/^record\s+add\b/.test(rest)) {
			if (/(?:^|\s)--title\b/.test(rest)) {
				return "Invalid tk option (`tk record add` uses `--summary`, not `--title`). Syntax: `tk record add <task_id> --kind <decision|finding|blocker|question|hypothesis> --log-id <log_id> --summary \"...\" [--details \"...\"]`.";
			}
			const missing: string[] = [];
			if (!/(?:^|\s)--kind(?:\s|=)/.test(rest)) missing.push("--kind");
			if (!/(?:^|\s)--log-id(?:\s|=)/.test(rest)) missing.push("--log-id");
			if (!/(?:^|\s)--summary(?:\s|=)/.test(rest)) missing.push("--summary");
			if (missing.length > 0) {
				return `Missing required option(s) ${missing.join(", ")} for \`tk record add\`. First create/get a log ID via \`tk log <task_id> --summary "..."\`, then run: \`tk record add <task_id> --kind <decision|finding|blocker|question|hypothesis> --log-id <log_id> --summary "..." [--details "..."]\`.`;
			}
		}
		if (/^log\b(?!-|s\b)/.test(rest) && !/(?:^|\s)--summary(?:\s|=)/.test(rest)) {
			return "Missing required option `--summary` for `tk log`. Syntax: `tk log <task_id> --summary \"...\" [--details \"...\"] [--next-action \"...\"]`.";
		}
		if (/^add\b/.test(rest) && !/(?:^|\s)--description(?:\s|=)/.test(rest)) {
			return "Missing required option `--description` for `tk add`. Syntax: `tk add \"Title\" --description \"目的：...\\n前提：...\\n完了条件：...\\nNon Goal：...\" [--parent <id>]`.";
		}
	}
	return undefined;
}

export const __test = {
	detectTkIntent,
	extractTaskId,
	parseTkTaskLines,
	filterActiveTkListLines,
	selectRelevantTaskIds,
	buildTkContextSnapshot,
	buildHandoffPrompt,
	findTkCommandError,
};

