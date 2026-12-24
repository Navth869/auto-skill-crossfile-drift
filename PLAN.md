# Plan — `auto-skill-crossfile-drift`

## 1. Discovery & Gap Verification (GitHub Search, 2026-12-24)

All queries were executed against GitHub's REST API (`gh api search/repositories` and `gh api search/code`). All 12 previously built skills (`test-log-triage`, `dataset-profile`, `installed-api-probe`, `reuse-radar`, `thrash-loop-guard`, `fake-green-audit`, `json-skeleton`, `diff-impact-map`, `sql-migration-guard`, `repo-symbol-slice`, `import-cycle-check`, `dep-pin-audit`) and already-covered areas (including over-engineering / `DietrichGebert/ponytail`) were excluded.

### Five Verified Gaps (0 Dedicated `SKILL.md` Packages Each)

| # | Slug | Exact Queries Executed | Hits | Competing Non-`SKILL.md` Repos Inspected |
|---|---|---|---|---|
| 1 | `entrypoint-path-audit` | Repo: `SKILL.md project.scripts console_scripts`; Code: `filename:SKILL.md "project.scripts" "console_scripts"` | Repo: **0**; Code: 81 generic packaging/migration docs (0 entrypoint-target drift auditors) | `publint/publint` (MIT, 1,311★, 2026-10-01 — Node/npm-only CLI, no Python AST or `Dockerfile` audit, no `SKILL.md`) |
| 2 | `ci-path-drift` | Repo: `SKILL.md CODEOWNERS working-directory drift`; Code: `filename:SKILL.md CODEOWNERS "working-directory"` | Repo: **0**; Code: 60 generic workflow-authoring docs (0 CI/CODEOWNERS path drift skills) | `mszostok/codeowners-validator` (Apache-2.0, 249★, 2024-05-01 — Go CODEOWNERS binary); `rhysd/actionlint` (MIT, 4,507★, 2026-07-16 — Go YAML syntax checker, no path-existence check) |
| 3 | `fixture-model-drift` | Repo: `SKILL.md dataclass TypedDict fixture drift`, `json fixture schema drift python`; Code: `filename:SKILL.md TypedDict dataclass fixture drift` | Repo: **0** / **0**; Code: 0 fixture-to-model drift skills (generic Python guides only) | `pydantic/pydantic` (MIT, 30,428★, 2026-12-24 — runtime validation library requiring install/execution, not static AST-to-JSON fixture checking) |
| 4 | `init-all-drift` | Repo: `SKILL.md __all__ export drift`; Broad: `python __all__ checker linter`; Code: `filename:SKILL.md "__all__" "re-export"` | Repo: **0**; Broad: 2 (`python-coincidence/dep_checker`, MIT, 6★, 2026-11-11 — unused deps, not `__all__`); Code: 0 dedicated skills | `python-coincidence/dep_checker` (checks third-party deps, not `__all__`/local re-exports) |
| 5 | `compose-config-audit` | Repo: `SKILL.md docker-compose port collision depends_on`; Code: `filename:SKILL.md "port collision" "depends_on"` | Repo: **0**; Code: 0 dedicated `SKILL.md` packages | `zavoloklom/docker-compose-linter` (MIT, 336★, 2025-12-08 — Node CLI); `tmatens/compose-lint` (MIT, 127★, 2026-12-24 — standalone CLI) |

### Rejected Candidates (Overlap Found)
- `DietrichGebert/ponytail` (over-engineering — excluded per prompt).
- `unicode-hygiene-guard` — rejected (`raulkivi/unicode-smuggling-guard`, MIT, 2★, 2026-12-19, ships `SKILL.md`).
- `i18n-key-drift` — rejected (`voni1004-png/i18n-gate-mcp`, MIT, 0★, 2026-12-21).
- `cli-doc-drift` — rejected (`MoriMomo/docs-drift-gate`, MIT, 1★, 2026-12-13, ships `SKILL.md`).
- `pytest-fixture-audit` — rejected (`jllorencetti/pytest-deadfixtures` ships `.agents/skills/pytest-deadfixtures/SKILL.md`).
- `regex-backtrack-guard` — rejected (`BitterSecurity/Decepticon` and `xalgorix/xalgorix` ship ReDoS `SKILL.md` files).
- `patch-target-verify` — rejected (`brunofaust/claude-all` ships `mock-drift-sweep/SKILL.md`).
- `api-route-drift` — rejected (`saintgo7/claude-skills` ships `api-route-consistency-pattern/SKILL.md`).

## 2. File Layout

```text
auto-skill-crossfile-drift/
├── .github/
│   ├── ISSUE_TEMPLATE/bug_report.md
│   └── workflows/ci.yml
├── scripts/check_token_budget.py
├── skills/
│   ├── entrypoint-path-audit/{SKILL.md, scripts/entrypoint_path_audit.py, references/usage.md}
│   ├── ci-path-drift/{SKILL.md, scripts/ci_path_drift.py, references/usage.md}
│   ├── fixture-model-drift/{SKILL.md, scripts/fixture_model_drift.py, references/usage.md}
│   ├── init-all-drift/{SKILL.md, scripts/init_all_drift.py, references/usage.md}
│   └── compose-config-audit/{SKILL.md, scripts/compose_config_audit.py, references/usage.md}
├── tests/test_all_skills.py
├── LICENSE
├── PLAN.md
├── REVIEW.md
├── RESULTS.md
└── README.md
```

## 3. Acceptance Criteria & Cost
- Every `SKILL.md`: YAML frontmatter with `name`, `description` containing `"Use when..."` AND `"Do not use for..."`, `<= 500` total tokens and `<= 150` body words.
- Every script: Python 3.12 stdlib only (no PyYAML), zero network calls, read-only, 1 MB cap, binary rejection, symlink skip, control-char sanitization, truncation, `[UNTRUSTED_*]` frame, and `injection_patterns_flagged`.
- Offline gates: `ruff check skills scripts tests`, `pytest -v` (`python3 -I`), token-budget gate, shell-only A/B benchmarks, and `0/3` false negative triggers.
- Hard cost limit: `$0`.
