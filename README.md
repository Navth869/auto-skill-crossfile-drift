# `auto-skill-crossfile-drift`

Five reusable, open-standard `SKILL.md` packages backed by deterministic, read-only Python 3.12 stdlib scripts (zero third-party runtime deps, zero network calls) for catching cross-file config and contract drift.

## Included Skills

| Skill | Purpose | `SKILL.md` Tokens |
|---|---|---:|
| [`entrypoint-path-audit`](skills/entrypoint-path-audit/SKILL.md) | Verify `pyproject.toml` scripts/entry-points, `package.json` main/types/bin/exports, and `Dockerfile*` `COPY`/`ADD` local sources resolve to real modules, AST symbols, and files. | 330 |
| [`ci-path-drift`](skills/ci-path-drift/SKILL.md) | Audit `.github/workflows/*.yml` (`working-directory`, `cache-dependency-path`, `paths`, `paths-ignore`) and `CODEOWNERS` for stale or deleted repo paths. | 284 |
| [`fixture-model-drift`](skills/fixture-model-drift/SKILL.md) | Statically compare JSON test fixtures against Python `@dataclass`, `TypedDict`, and Pydantic `BaseModel` AST definitions without importing code. | 290 |
| [`init-all-drift`](skills/init-all-drift/SKILL.md) | Statically audit Python `__all__` declarations and local re-exports for duplicates, undefined exports, and broken local from-imports. | 274 |
| [`compose-config-audit`](skills/compose-config-audit/SKILL.md) | Audit `docker-compose*.yml` / `compose*.yml` for host port collisions, unknown `depends_on` targets, missing local paths, and unpinned `:latest`/tagless images. | 303 |

## Usage

```bash
python3 -I skills/entrypoint-path-audit/scripts/entrypoint_path_audit.py --root /path/to/repo --fail-on-issue --json
python3 -I skills/ci-path-drift/scripts/ci_path_drift.py --root /path/to/repo --fail-on-issue --json
python3 -I skills/fixture-model-drift/scripts/fixture_model_drift.py --root /path/to/repo --fail-on-issue --json
python3 -I skills/init-all-drift/scripts/init_all_drift.py --root /path/to/repo --fail-on-issue --json
python3 -I skills/compose-config-audit/scripts/compose_config_audit.py --root /path/to/repo --fail-on-issue --json
```

## Verification

```bash
ruff check skills scripts tests
pytest -v
python3 -I scripts/check_token_budget.py skills/*/SKILL.md
```

See [PLAN.md](PLAN.md), [REVIEW.md](REVIEW.md), [RESULTS.md](RESULTS.md), and each skill's `references/usage.md` for search evidence, benchmark deltas, security invariants, and limitations.

## License
MIT — see [LICENSE](LICENSE).
