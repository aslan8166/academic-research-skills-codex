# ars-codex examples

Codex-platform examples for the `$academic-research-suite` skill,
provided per [upstream CONTRIBUTING.md § Platform ports L55](https://github.com/Imbad0202/academic-research-skills/blob/main/CONTRIBUTING.md#platform-ports-community-maintained-only)
regression-evidence requirement.

| Directory | Purpose |
|---|---|
| [`codex/full-pipeline-heqa-scope-transformation/`](codex/full-pipeline-heqa-scope-transformation/) | One Codex-platform `academic-pipeline` **smoke traversal** on Codex CLI 0.130.0 — 6 stages (1, 2, 2.5, 3, 4, 4.5+6) routed via `codex exec` on 2026-05-11; Stage 5 artifact imported from a prior `ars-codex` session on 2026-05-10. Both MANDATORY integrity gates engaged. See the directory README for the full honest-scope statement. |
| [`codex/router-smoke-pilot/`](codex/router-smoke-pilot/) | A **router smoke pilot** on 2026-06-30 at package `0.1.11` — version consistency, single-skill registration, and the spec-consistency gate all PASS; 7 README/router prompts classify to their expected workflow/mode. Validates the package wrapper and routing, not full deliverables. |

> Note: separate from the vendored `skills/academic-research-suite/ars/*/examples/`
> directories, which are upstream Claude Code examples copied as part of
> the workflow content and are not Codex-platform evidence.
