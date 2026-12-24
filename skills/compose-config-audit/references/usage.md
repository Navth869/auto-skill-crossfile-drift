# compose-config-audit Usage & Limitations

## Command

```bash
python3 -I skills/compose-config-audit/scripts/compose_config_audit.py \
  --root <dir> [--file <compose.yml>] [--fail-on-issue] [--json]
```

## Rules Checked
- **`HOST_PORT_COLLISION`**: Two services (or two entries in one service) bind the same host `(ip, port, proto)` (`0.0.0.0`/unspecified collides with specific IPs on the same port and protocol). Container-only ports and `${...}` interpolated ports are skipped.
- **`UNKNOWN_DEPENDS_ON`**: `depends_on` references a service not defined under `services:` in the same file.
- **`MISSING_LOCAL_PATH`**: Local `build` context directory, `dockerfile` path (relative to build context), or `env_file` path does not exist. URLs and `${...}` interpolations are skipped.
- **`UNPINNED_IMAGE`**: `image:` ends in `:latest` or specifies neither an explicit tag nor `@sha256:` digest.

## Exit Codes
- `0`: Completed (and zero issues if `--fail-on-issue` is set).
- `1`: One or more issues found when `--fail-on-issue` is set.
- `2`: Invalid arguments, missing root/file, or binary/oversized Compose file.

## Limitations
- Indentation-aware stdlib YAML parser (no PyYAML dependency).
- Multi-file Compose overrides (`-f base.yml -f override.yml`) and YAML anchors (`&`/`*`) are not merged.
- Read-only; never invokes Docker or makes network calls.
