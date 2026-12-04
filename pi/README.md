# Pi extensions

| Extension | Purpose |
| --- | --- |
| `harness.ts` | `/harness`: propose and select improvements from recent session evidence |
| `verification-gate.ts` | `/verify`: track verification after edits; explicit waivers remain possible |
| `safety-guard.ts` | Guard selected destructive commands, credential paths, and live-main edits |
| `design-plan.ts` | `/design-plan`, `/dplan`: design discussion and restricted document editing |
| `autonomous-loop.ts` | `autonomy_control`: time-bounded review/fix/verify loops |
| `tk-handoff.ts` | `/tk`, `/handoff`: resume and record tasukura work |
| `web-tools/index.ts` | `web_search` through Vertex grounding; `web_fetch` for public URLs |
| `compact-tool-renderer.ts` | Compact tool output, retaining errors and image handling |

## Configuration

Install the dependencies with `pnpm install --frozen-lockfile` here, then use the root installer to link extensions and agent definitions. The Pi host supplies `@earendil-works/pi-ai/compat` for model calls. Configure a provider/model in your own Pi installation; no personal model IDs are distributed.

`settings.example.json` lists optional third-party packages. Merge only the packages you need into your existing Pi settings using Pi's package management. The example is never installed automatically. `permissions.example.json` is an optional starting point for `@gotgenes/pi-permission-system`; adapt its paths to the actual checkout and review it before use. `APPEND_SYSTEM.md` is also opt-in: merge selected instructions yourself.

`pi-subagents` is needed for the supplied reviewer definitions and multi-agent workflows. `@juicesharp/rpiv-ask-user-question` supplies structured questions used by the instructions. `pi-lens` supplies diagnostics referred to by the improvement skill. `tk-handoff` needs the [tasukura CLI](https://github.com/mixidota2/tasukura); its companion skill can be obtained from [tasukura-skills](https://github.com/mixidota2/tasukura-skills). No third-party packages are vendored.

The included `handoff`, `pi-extension-development`, `design-python-code`, `write-design-doc`, and `iterative-improvement` skills support these workflows. Some design skills describe optional external SDK skills; use official version-specific documentation when those are absent.

## Data access and execution

- `/harness` includes current and recent **same-workspace** Pi/Claude session excerpts in model input. Cross-project history is disabled unless `PI_HARNESS_CROSS_PROJECT=1`. Automatic tk context collection is disabled unless `PI_HARNESS_TK_CONTEXT=1`. Excerpts go to the configured model provider.
- `web_search` sends the query to the configured Google Vertex AI provider. Set `PI_WEB_SEARCH_MODEL` to a model supported by your account; the source default is `gemini-2.5-flash`.
- `web_fetch` accesses the target website directly. Jina Reader fallback is disabled unless `PI_WEB_JINA_FALLBACK=1`; enabling it sends the target URL to `r.jina.ai`.
- Autonomous loops can perform repeated edits and consume model usage. They retain time/round limits. The public safety guard still requires guarded-path confirmation in unattended mode; without an interactive UI it blocks that edit.
- Guards are application-level checks, not an OS sandbox or a guarantee against malicious code. Keep normal filesystem, cloud IAM, and network boundaries.

The initial source was prepared on macOS. Host integration, terminal rendering, cloud authentication, and OS-specific process inspection should be checked in your own Pi environment.
