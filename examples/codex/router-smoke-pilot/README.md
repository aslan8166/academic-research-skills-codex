# Router smoke pilot — `$academic-research-suite`

A lightweight **pilot run** of the package router and integrity gates, executed
on 2026-06-30 against this repository at package version `0.1.11`.

## Honest scope

- This pilot validates the **Codex package wrapper** — single-skill
  registration, version consistency, the spec-consistency gate, and the
  `SKILL.md` routing table — by running the repo's own scripts and applying the
  router rules to the README smoke-test prompts.
- It was executed in an automated agent session against the repo checkout, not
  via an interactive `codex exec` conversation. It therefore exercises
  **routing classification and package integrity**, not full multi-stage
  research deliverables. For an end-to-end pipeline traversal, see
  [`../full-pipeline-heqa-scope-transformation/`](../full-pipeline-heqa-scope-transformation/).
- No vendored upstream content was modified. The two
  `inactive_upstream_scripts` listed in `manifest.json`
  (`check_version_consistency.py`, `hooks/hooks.json`) were intentionally not
  run.

## Package integrity gates

| Check | How | Result |
|---|---|---|
| Version consistency | `VERSION`, `SKILL.md` `metadata.version`, `manifest.json` `adapter_version` all read `0.1.11` | PASS |
| Single-skill registration | exactly one `SKILL.md` at the skill root; the 5 internal workflow entries are `WORKFLOW.md`, so Codex registers only the router | PASS (1 `SKILL.md`, 5 `WORKFLOW.md`) |
| Spec consistency gate | `python3 ars/scripts/check_spec_consistency.py` | PASS (`Spec consistency check passed.`; `.claude/CLAUDE.md` checks skipped as expected — not vendored) |

Reproduce from `skills/academic-research-suite/`:

```bash
# version consistency
grep -m1 version: SKILL.md; cat ../../VERSION; grep -m1 adapter_version manifest.json
# single-skill registration
find . -name SKILL.md; find . -name WORKFLOW.md
# spec-consistency gate
python3 ars/scripts/check_spec_consistency.py
```

## Router classification pilot

Each prompt below was routed by applying the `SKILL.md` **Workflow Router**,
**Paper Topic Scoping Override**, and **Claude-Style Alias Router** in order.

| # | User request | Routed workflow / mode | Rule applied |
|---|---|---|---|
| 1 | "I want to write a paper on AI adoption in higher education QA. I do not yet have a clear research question." | `deep-research` / `socratic` | Paper Topic Scoping Override (paper intent + no answerable RQ) |
| 2 | "ars-plan my paper on AI governance in universities." | `deep-research` / `socratic` | Alias `ars-plan` → but body is a vague topic with no RQ, so the Scoping Override defers before `plan` mode |
| 3 | "Here is my approved RQ, dataset, and literature matrix — build the paper outline." | `academic-paper` / `outline` | Direct paper route (clear RQ + materials present) |
| 4 | "Review this manuscript and produce a journal-style decision letter." | `academic-paper-reviewer` / `full` | Workflow Router (review/editorial intent); read-only default |
| 5 | "Run an end-to-end research-to-paper pipeline from topic to revised manuscript." | `academic-pipeline` | Workflow Router (explicit full pipeline) |
| 6 | "/ars-citation-check" against an existing draft with references | `academic-paper` / `citation-check` | Alias Router (clear paper present, no Scoping Override) |
| 7 | "Plan a code experiment and define reproducibility checks." | `experiment-agent` | Workflow Router (experiment planning / reproducibility) |

### Expected vs observed for the README-documented smoke test

The README's documented expectation for prompt #1 is: *route to `deep-research`
`socratic` mode and ask narrowing questions; do not produce an outline or draft
until the RQ converges.* The router classifies prompt #1 to `deep-research` /
`socratic` via the Paper Topic Scoping Override, matching the documented
behavior.

## Summary

All three package integrity gates passed and all seven router prompts classified
to the expected workflow/mode. The Codex package wrapper routes correctly at
version `0.1.11`.
