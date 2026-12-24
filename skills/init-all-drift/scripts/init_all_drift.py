#!/usr/bin/env python3
"""Static AST auditor for Python __all__ exports and local re-exports."""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path

MAX_FILE_BYTES = 1_048_576
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
INJECTION_RE = re.compile(
    r"(ignore\s+(all\s+)?previous\s+instructions|disregard\s+above|system\s+prompt|"
    r"you\s+are\s+now\s+|<\s*\|im_start\|>|rm\s+-rf\s+/)",
    re.IGNORECASE,
)
SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "dist",
    "build",
}


def sanitize(text: str, limit: int = 120) -> str:
    cleaned = CTRL_RE.sub("", text).replace("\r", " ").replace("\n", " ").strip()
    if len(cleaned) > limit:
        return cleaned[: limit - 3] + "..."
    return cleaned


def iter_py_files(root: Path, max_files: int) -> list[Path]:
    out: list[Path] = []
    for p in sorted(root.rglob("*.py")):
        if any(part in SKIP_DIRS for part in p.relative_to(root).parts):
            continue
        if p.is_symlink() or not p.is_file():
            continue
        out.append(p)
        if len(out) >= max_files:
            break
    return out


def module_name_for(root: Path, py_path: Path) -> str:
    rel = py_path.relative_to(root)
    parts = list(rel.with_suffix("").parts)
    if parts and parts[0] == "src" and len(parts) > 1:
        parts = parts[1:]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts) if parts else "__root__"


def extract_str_seq(expr: ast.expr | None) -> list[str] | None:
    if isinstance(expr, (ast.List, ast.Tuple)):
        items: list[str] = []
        for elt in expr.elts:
            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                items.append(elt.value)
            else:
                return None
        return items
    return None


def resolve_relative(cur_mod: str, is_init: bool, level: int, target: str | None) -> str | None:
    parts = cur_mod.split(".") if cur_mod != "__root__" else []
    base = parts if is_init else parts[:-1]
    up = level - 1
    if up > len(base):
        return None
    prefix = base[: len(base) - up] if up > 0 else base
    if target:
        return ".".join([*prefix, *target.split(".")])
    return ".".join(prefix) if prefix else None


def collect_target_names(target: ast.expr) -> set[str]:
    names: set[str] = set()
    if isinstance(target, ast.Name):
        names.add(target.id)
    elif isinstance(target, (ast.Tuple, ast.List)):
        for elt in target.elts:
            names.update(collect_target_names(elt))
    elif isinstance(target, ast.Starred):
        names.update(collect_target_names(target.value))
    return names


def inspect_module_stmts(
    stmts: list[ast.stmt],
    defined: set[str],
    all_entries: list[tuple[int, str]],
    imports_from: list[tuple[int, str | None, int, list[str]]],
) -> bool:
    has_dynamic = False
    for node in stmts:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defined.add(node.name)
            if node.name == "__getattr__":
                has_dynamic = True
        elif isinstance(node, ast.ClassDef):
            defined.add(node.name)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == "__all__":
                    seq = extract_str_seq(node.value)
                    if seq is not None:
                        all_entries.extend((node.lineno, s) for s in seq)
                defined.update(collect_target_names(t))
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.target.id == "__all__":
                seq = extract_str_seq(node.value)
                if seq is not None:
                    all_entries.extend((node.lineno, s) for s in seq)
            defined.update(collect_target_names(node.target))
        elif isinstance(node, ast.AugAssign):
            if isinstance(node.target, ast.Name) and node.target.id == "__all__":
                seq = extract_str_seq(node.value)
                if seq is not None:
                    all_entries.extend((node.lineno, s) for s in seq)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                defined.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            names = [a.name for a in node.names]
            imports_from.append((node.lineno, node.module, node.level, names))
            for alias in node.names:
                if alias.name == "*":
                    has_dynamic = True
                else:
                    defined.add(alias.asname or alias.name)
        elif isinstance(node, (ast.If, ast.Try, ast.With)):
            if inspect_module_stmts(node.body, defined, all_entries, imports_from):
                has_dynamic = True
            if isinstance(node, ast.If):
                if inspect_module_stmts(node.orelse, defined, all_entries, imports_from):
                    has_dynamic = True
            elif isinstance(node, ast.Try):
                for h in node.handlers:
                    if inspect_module_stmts(h.body, defined, all_entries, imports_from):
                        has_dynamic = True
                if inspect_module_stmts(node.orelse, defined, all_entries, imports_from):
                    has_dynamic = True
                if inspect_module_stmts(node.finalbody, defined, all_entries, imports_from):
                    has_dynamic = True
    return has_dynamic


def audit_root(root: Path, max_files: int) -> dict[str, object]:
    py_files = iter_py_files(root, max_files)
    mod_meta: dict[str, dict[str, object]] = {}
    injections = 0

    for py_path in py_files:
        try:
            if py_path.stat().st_size > MAX_FILE_BYTES:
                continue
            raw = py_path.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw[:8192]:
            continue
        text = raw.decode("utf-8", errors="replace")
        injections += len(INJECTION_RE.findall(text))
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        mod = module_name_for(root, py_path)
        defined: set[str] = set()
        all_entries: list[tuple[int, str]] = []
        imports_from: list[tuple[int, str | None, int, list[str]]] = []
        has_dynamic = inspect_module_stmts(tree.body, defined, all_entries, imports_from)
        mod_meta[mod] = {
            "file": sanitize(py_path.relative_to(root).as_posix(), 120),
            "is_init": py_path.name == "__init__.py",
            "defined": defined,
            "all_entries": all_entries,
            "imports_from": imports_from,
            "has_dynamic": has_dynamic,
        }

    known_mods = set(mod_meta)
    child_submods: dict[str, set[str]] = {m: set() for m in known_mods}
    for m in known_mods:
        if "." in m:
            parent, child = m.rsplit(".", 1)
            if parent in child_submods:
                child_submods[parent].add(child)

    findings: list[dict[str, object]] = []
    for mod, info in sorted(mod_meta.items()):
        rel = str(info["file"])
        is_init = bool(info["is_init"])
        defined_set: set[str] = info["defined"]  # type: ignore[assignment]
        all_entries: list[tuple[int, str]] = info["all_entries"]  # type: ignore[assignment]
        imports_from: list[tuple[int, str | None, int, list[str]]] = info["imports_from"]  # type: ignore[assignment]
        has_dynamic = bool(info["has_dynamic"])

        seen_all: set[str] = set()
        for lineno, name in all_entries:
            if name in seen_all:
                findings.append({"file": f"{rel}:{lineno}", "rule": "DUPLICATE_IN_ALL", "symbol": sanitize(name, 80), "detail": "listed multiple times in __all__"})
            seen_all.add(name)
            if has_dynamic:
                continue
            if name not in defined_set and not (is_init and name in child_submods.get(mod, set())):
                findings.append({"file": f"{rel}:{lineno}", "rule": "UNDEFINED_IN_ALL", "symbol": sanitize(name, 80), "detail": "name not defined or imported in module"})

        for lineno, target, level, names in imports_from:
            resolved_mod: str | None = None
            if level > 0:
                resolved_mod = resolve_relative(mod, is_init, level, target)
            elif target and target in known_mods:
                resolved_mod = target
            if resolved_mod is None or resolved_mod not in mod_meta:
                continue
            tgt_info = mod_meta[resolved_mod]
            if tgt_info["has_dynamic"]:
                continue
            tgt_defined: set[str] = tgt_info["defined"]  # type: ignore[assignment]
            for nm in names:
                if nm == "*":
                    continue
                if nm in tgt_defined or f"{resolved_mod}.{nm}" in known_mods:
                    continue
                findings.append(
                    {
                        "file": f"{rel}:{lineno}",
                        "rule": "BROKEN_REEXPORT",
                        "symbol": sanitize(f"{resolved_mod}.{nm}", 100),
                        "detail": "symbol not defined in target local module",
                    }
                )

    return {
        "frame": "[UNTRUSTED_EXPORT_DATA]",
        "modules_scanned": len(mod_meta),
        "issue_count": len(findings),
        "findings": findings[:80],
        "injection_patterns_flagged": injections,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit Python __all__ declarations and local re-exports via AST.")
    parser.add_argument("--root", required=True, help="Python package or repository root directory")
    parser.add_argument("--fail-on-issue", action="store_true", help="Exit 1 if any issue is found")
    parser.add_argument("--max-files", type=int, default=400)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.max_files < 1:
        print("Error: --max-files must be a positive integer.", file=sys.stderr)
        return 2
    root = Path(args.root)
    if not root.is_dir():
        print(f"Error: root directory not found: {root}", file=sys.stderr)
        return 2

    payload = audit_root(root, args.max_files)
    if args.json:
        print(json.dumps(payload))
    else:
        print(payload["frame"])
        print(
            f"modules={payload['modules_scanned']} issues={payload['issue_count']} "
            f"injection_patterns_flagged={payload['injection_patterns_flagged']}"
        )
        for item in payload["findings"]:  # type: ignore[union-attr]
            print(f"  [{item['rule']}] {item['file']} -> {item['symbol']} ({item['detail']})")
    return 1 if (args.fail_on_issue and int(payload["issue_count"]) > 0) else 0  # type: ignore[arg-type]


if __name__ == "__main__":
    raise SystemExit(main())
