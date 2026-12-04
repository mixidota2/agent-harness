# Agent Harness

Pi extensions, reusable agent skills, and an autoresearch-style ML harness for coding agents to explore different approaches and iterate through implementation, experiments, evaluation, and improvement. Use each part independently.

| Directory | Contents |
| --- | --- |
| [pi](pi/README.md) | Eight extensions: harness improvement, verification gate, safety guard, design planning, autonomous loops, tk handoff, web tools, compact output |
| [skills](skills) | Python/ADK design, Design Docs, technical surveys, Japanese writing, artifact cleanup, iterative improvement, slides, handoff, Pi development |
| [ml-harness](ml-harness/README.md) | Agent-driven ML loops: research approaches, compare experiments, reflect on results, revise exploration, and integrate promising results |

## Pi and skills

Use a Pi version supporting `@earendil-works/pi-coding-agent` and its extension API. These extensions are not claimed to work with older `@mariozechner` builds. Node.js 24 or newer is used for the smoke tests.

```sh
cd pi
pnpm install --frozen-lockfile
cd ..
node scripts/install.mjs --home "$HOME" --skills --pi
# After reviewing the plan:
node scripts/install.mjs --home "$HOME" --skills --pi --apply
```

The installer creates individual symlinks. It refuses conflicts and never replaces an existing settings file. Windows requires permission to create symlinks (for example Developer Mode); no elevated mode is requested automatically. Select skills with `--only design-python-code,write-design-doc`. Codex and Pi skill discovery paths are installed; Claude Code is optional with `--claude`.

Review [Pi configuration and data access](pi/README.md) before enabling the extensions. Models, credentials, third-party packages and permission settings are configured locally.

## ML harness

macOS, Linux, or WSL with Python 3.13+; Docker for container runs. Native Windows is not supported because the implementation uses Unix file locks. Cloud integrations are optional.

```sh
uv tool install ./ml-harness
# Optional cloud integrations:
uv tool install './ml-harness[bigquery,vertex,alphaevolve]'
```

The ML skill is at `ml-harness/skills/ml-research`. Follow the [installation and usage](ml-harness/README.md). The installer supports `--ml-skill` for linking that skill without enabling Pi extensions.

## Development

```sh
node --test tests/*.test.mjs
cd pi && pnpm install --frozen-lockfile && pnpm test
cd ../ml-harness && uv sync && uv run mlh --help
```

Pi tests use mock host contexts, not live model calls. ML regression tests and examples remain in the private source repository. Cloud and Docker behavior requires the corresponding environment; a skipped test is not evidence that an integration works. See [validation notes](docs/validation.md).

## Contributions and updates

This is a curated export. Changes are reviewed in the private source projects and then exported in one direction; public commits do not contain their private Git history. Public fixes should be carried back to the source before the next export. The export only includes explicitly listed files; new files require a deliberate allowlist update. AI review is optional, not the synchronization mechanism.

MIT licensed, except where existing notices state otherwise. See [NOTICE](NOTICE) for third-party provenance.
