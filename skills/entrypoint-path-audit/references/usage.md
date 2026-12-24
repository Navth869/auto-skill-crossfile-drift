# entrypoint-path-audit Usage & Limitations

## Command

```bash
python3 -I skills/entrypoint-path-audit/scripts/entrypoint_path_audit.py \
  --root <dir> [--fail-on-issue] [--max-files 200] [--json]
```

## Checks Performed
- **`pyproject.toml`** (`[project.scripts]`, `[project.gui-scripts]`, `[project.entry-points.*]`):
  - `MISSING_PY_MODULE`: Referenced module path does not resolve under root or `src/`.
  - `MISSING_PY_SYMBOL`: Referenced callable/attribute (or `Class.method`) is absent in module AST (skipped if module defines `__getattr__`).
- **`package.json`** (`main`, `module`, `types`, `typings`, `bin`, recursive `exports` starting with `./`):
  - `MISSING_PKG_PATH`: Target file or glob pattern matches zero local files.
- **`Dockerfile` / `Dockerfile.*`** (`COPY`, `ADD`):
  - `MISSING_DOCKER_SOURCE`: Local source path or glob matches nothing relative to the Dockerfile directory (`--from=` multi-stage copies and `http(s)://` URLs are skipped).

## Exit Codes
- `0`: Completed (and zero issues if `--fail-on-issue` is set).
- `1`: One or more issues found when `--fail-on-issue` is set.
- `2`: Invalid arguments, missing root directory, binary/oversized file, or malformed TOML/JSON.

## Limitations
- Python symbol lookup is static AST-only (no imports executed). Dynamic registrations via `exec` or runtime `__getattr__` are not resolved.
- Dockerfile glob/env-var expansion (`$VAR`) is skipped; multi-line `\` continuations are joined.
- Read-only; never executes repository code or network calls.
