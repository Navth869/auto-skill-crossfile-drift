# ci-path-drift Usage & Limitations

## Command

```bash
python3 -I skills/ci-path-drift/scripts/ci_path_drift.py \
  --root <dir> [--fail-on-issue] [--json]
```

## Rules Checked
- **`DEAD_CODEOWNERS_PATH`**: Non-wildcard path patterns in `CODEOWNERS`, `.github/CODEOWNERS`, or `docs/CODEOWNERS` matching zero files or directories in `--root`.
- **`MISSING_WORKING_DIR`**: `working-directory:` value in `.github/workflows/*.yml|yaml` that is not an existing directory.
- **`MISSING_CACHE_PATH`**: `cache-dependency-path:` scalar, multiline block, or list item matching zero files/globs.
- **`STALE_WORKFLOW_PATH`**: `paths:` / `paths-ignore:` entry with a concrete path prefix whose target directory/glob no longer exists.

## Exit Codes
- `0`: Completed (and zero issues if `--fail-on-issue` is set).
- `1`: One or more stale paths found when `--fail-on-issue` is set.
- `2`: Invalid arguments, missing root directory, or binary/oversized config file.

## Limitations
- Indentation-aware stdlib YAML parser (no PyYAML dependency).
- Dynamic `${{ ... }}` expressions and pure extension wildcards (`*`, `*.py`, `**/*.md`) are intentionally skipped.
- Read-only; never executes workflows or makes network calls.
