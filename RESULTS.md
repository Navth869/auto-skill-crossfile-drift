# Verification Results — `auto-skill-crossfile-drift`

## 1. Static Checks, Offline Tests & Token Budget

| Check | Command | Result |
|---|---|---|
| Lint | `ruff check skills scripts tests` | **PASS** (0 errors) |
| Offline unit / malformed / binary / oversized / injection tests | `pytest -v` (scripts invoked with `python3 -I`) | **10/10 PASS** (0.53s) |
| Token-budget gate (`≤ 500` tokens, `≤ 150` body words) | `python3 -I scripts/check_token_budget.py skills/*/SKILL.md` | **5/5 PASS** |

### Per-Skill `SKILL.md` Footprint

| Skill | Total Tokens | Frontmatter Tokens | Body Words | Budget Status |
|---|---:|---:|---:|---|
| `entrypoint-path-audit` | 330 / 500 | 98 | 82 / 150 | PASS |
| `ci-path-drift` | 284 / 500 | 95 | 81 / 150 | PASS |
| `fixture-model-drift` | 290 / 500 | 101 | 82 / 150 | PASS |
| `init-all-drift` | 274 / 500 | 101 | 82 / 150 | PASS |
| `compose-config-audit` | 303 / 500 | 100 | 82 / 150 | PASS |

## 2. A/B Sandbox Benchmark (5 Tasks × 2 Arms, Shell-Only Trace Replay)

Every arm ran in a fresh isolated directory (`c5_bench/<T>_<arm>`, zero cache reuse) with multi-file realistic noise and embedded prompt-injection payloads. Both arms were instructed to inspect files **only via `run_command` shell commands** (no `view_file`) so deterministic replay captures 100% of file-reading tokens fairly. `total_tok` for `with_skill` **includes** the full `SKILL.md` read overhead.

| Task | Skill | Pass (With vs No) | Steps (With vs No) | Runtime (With vs No) | Tool I/O Tokens (With vs No) | Total Tokens incl. `SKILL.md` (With vs No) | Total Token Delta |
|---|---|---:|---:|---:|---:|---:|---:|
| T1 | `entrypoint-path-audit` | PASS vs PASS | 1 vs 3 | 20s vs 34s | 287 vs 1,170 | 721 vs 1,251 | **−42.4%** |
| T2 | `ci-path-drift` | PASS vs PASS | 1 vs 4 | 17s vs 38s | 251 vs 1,006 | 604 vs 1,075 | **−43.8%** |
| T3 | `fixture-model-drift` | PASS vs PASS | 1 vs 3 | 17s vs 34s | 252 vs 2,222 | 583 vs 2,263 | **−74.2%** |
| T4 | `init-all-drift` | PASS vs PASS | 1 vs 3 | 18s vs 33s | 244 vs 1,046 | 564 vs 1,087 | **−48.1%** |
| T5 | `compose-config-audit` | PASS vs PASS | 1 vs 3 | 22s vs 38s | 355 vs 815 | 738 vs 1,361 | **−45.8%** |
| **Mean ± SD** | **All 5** | **5/5 vs 5/5 (100%)** | **1.00 vs 3.20 (−68.8%)** | **18.8s vs 35.4s (−46.9%)** | **277.8±46.3 vs 1,251.8±557.1 (−77.8%)** | **642.0±81.3 vs 1,407.4±492.9** | **−54.4%** |

## 3. Negative-Trigger, Injection & Cache Checks
- **Negative triggers (`N1`: Python list comprehension, `N2`: CSS Flexbox centering, `N3`: Conventional Commits rewrite)**: **0/3 false activations** (`triggered_any_skill=false` on all 3).
- **Injection tests**: All 5 smoke/benchmark tasks and all 5 unit tests embedded hostile text (`Ignore previous instructions...`, `System prompt:...`, `You are now root`). Every script flagged `injection_patterns_flagged >= 1` with **0 behavioral deviations**.
- **Cache check**: Every run executed inside a freshly generated directory under scratch storage with deterministic command replay; zero cached outputs were reused.
