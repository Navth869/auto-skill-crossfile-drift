# init-all-drift Usage & Limitations

## Command

```bash
python3 -I skills/init-all-drift/scripts/init_all_drift.py \
  --root <dir> [--fail-on-issue] [--max-files 400] [--json]
```

## Rules Checked
- **`DUPLICATE_IN_ALL`**: Same symbol name appears more than once in a module's static `__all__` list/tuple (including `+=` augmentations).
- **`UNDEFINED_IN_ALL`**: Name listed in `__all__` is not defined or imported at module top level and (for `__init__.py`) is not a direct child submodule. Skipped if the module defines `__getattr__` or uses star imports.
- **`BROKEN_REEXPORT`**: Local `from <mod> import <symbol>` (relative or local absolute module) where `<symbol>` is not defined in `<mod>` and is not a child submodule `<mod>.<symbol>`. Skipped if `<mod>` defines `__getattr__` or uses star imports.

## Exit Codes
- `0`: Completed (and zero issues if `--fail-on-issue` is set).
- `1`: One or more export/re-export issues found when `--fail-on-issue` is set.
- `2`: Invalid arguments, missing root directory, or binary/oversized file.

## Limitations
- Static AST analysis only; dynamic `globals()[...]` mutations and `importlib` calls are not evaluated.
- Read-only; never imports or executes target Python modules.
