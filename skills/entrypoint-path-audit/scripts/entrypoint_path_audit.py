#!/usr/bin/env python3
"""Offline auditor for declared entrypoints in pyproject.toml, package.json, and Dockerfiles."""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
import tomllib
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
EXTRA_SUFFIX_RE = re.compile(r"\s*\[[^\]]+\]\s*$")


def sanitize(text: str, limit: int = 140) -> str:
    cleaned = CTRL_RE.sub("", text).replace("\r", " ").replace("\n", " ").strip()
    if len(cleaned) > limit:
        return cleaned[: limit - 3] + "..."
    return cleaned


def read_text_safe(path: Path) -> tuple[str | None, str | None]:
    try:
        size = path.stat().st_size
    except OSError as exc:
        return None, f"stat failed: {exc}"
    if size > MAX_FILE_BYTES:
        return None, f"exceeds {MAX_FILE_BYTES} bytes"
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return None, f"read failed: {exc}"
    if b"\x00" in raw[:8192]:
        return None, "binary file rejected"
    return raw.decode("utf-8", errors="replace"), None


def collect_target_files(root: Path, max_files: int) -> list[Path]:
    found: list[Path] = []
    for p in sorted(root.rglob("*")):
        if any(part in SKIP_DIRS for part in p.relative_to(root).parts):
            continue
        if p.is_symlink() or not p.is_file():
            continue
        name = p.name
        if name == "pyproject.toml" or name == "package.json" or name == "Dockerfile" or name.startswith("Dockerfile."):
            found.append(p)
            if len(found) >= max_files:
                break
    return found


def resolve_py_module(base_dir: Path, mod_name: str) -> Path | None:
    parts = [p for p in mod_name.split(".") if p and p != ".."]
    if not parts:
        return None
    rel = Path(*parts)
    candidates = [
        base_dir / rel.with_suffix(".py"),
        base_dir / rel / "__init__.py",
        base_dir / "src" / rel.with_suffix(".py"),
        base_dir / "src" / rel / "__init__.py",
    ]
    for cand in candidates:
        if cand.is_file() and not cand.is_symlink():
            return cand
    return None


def module_symbols(py_path: Path) -> tuple[set[str], dict[str, set[str]], bool]:
    text, err = read_text_safe(py_path)
    if err or text is None:
        return set(), {}, True
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return set(), {}, True
    top_names: set[str] = set()
    class_methods: dict[str, set[str]] = {}
    has_dynamic = False
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            top_names.add(node.name)
            if node.name == "__getattr__":
                has_dynamic = True
        elif isinstance(node, ast.ClassDef):
            top_names.add(node.name)
            methods: set[str] = set()
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    methods.add(item.name)
                elif isinstance(item, ast.Assign):
                    for t in item.targets:
                        if isinstance(t, ast.Name):
                            methods.add(t.id)
                elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                    methods.add(item.target.id)
            class_methods[node.name] = methods
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    top_names.add(t.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            top_names.add(node.target.id)
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == "*":
                    has_dynamic = True
                else:
                    top_names.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                top_names.add(alias.asname or alias.name.split(".")[0])
    return top_names, class_methods, has_dynamic


def audit_pyproject(root: Path, path: Path, text: str) -> tuple[list[dict[str, object]] | None, str | None]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        return None, f"malformed TOML: {sanitize(str(exc), 100)}"
    rel = sanitize(path.relative_to(root).as_posix(), 120)
    findings: list[dict[str, object]] = []
    project = data.get("project", {})
    if not isinstance(project, dict):
        return findings, None

    entries: list[tuple[str, str, str]] = []
    for section in ("scripts", "gui-scripts"):
        tbl = project.get(section, {})
        if isinstance(tbl, dict):
            for k, v in tbl.items():
                if isinstance(k, str) and isinstance(v, str):
                    entries.append((f"project.{section}", k, v))
    ep_groups = project.get("entry-points", {})
    if isinstance(ep_groups, dict):
        for grp, tbl in ep_groups.items():
            if isinstance(grp, str) and isinstance(tbl, dict):
                for k, v in tbl.items():
                    if isinstance(k, str) and isinstance(v, str):
                        entries.append((f"project.entry-points.{grp}", k, v))

    pkg_root = path.parent
    for section, ep_name, raw_target in entries:
        target = EXTRA_SUFFIX_RE.sub("", raw_target.strip())
        if ":" in target:
            mod_name, attr_path = target.split(":", 1)
            mod_name = mod_name.strip()
            attr_path = attr_path.strip()
        else:
            mod_name, attr_path = target, ""
        mod_file = resolve_py_module(pkg_root, mod_name)
        if mod_file is None and pkg_root != root:
            mod_file = resolve_py_module(root, mod_name)
        if mod_file is None:
            findings.append(
                {
                    "file": rel,
                    "rule": "MISSING_PY_MODULE",
                    "target": sanitize(f"{section}.{ep_name}={target}", 120),
                }
            )
            continue
        if attr_path:
            top_names, class_methods, has_dynamic = module_symbols(mod_file)
            if has_dynamic:
                continue
            attr_parts = [a for a in attr_path.split(".") if a]
            if not attr_parts:
                continue
            head = attr_parts[0]
            if head not in top_names or (len(attr_parts) >= 2 and head in class_methods and attr_parts[1] not in class_methods[head]):
                findings.append(
                    {
                        "file": rel,
                        "rule": "MISSING_PY_SYMBOL",
                        "target": sanitize(f"{section}.{ep_name}={target}", 120),
                    }
                )
    return findings, None


def collect_export_paths(obj: object) -> list[str]:
    paths: list[str] = []
    if isinstance(obj, str):
        if obj.startswith("./"):
            paths.append(obj)
    elif isinstance(obj, list):
        for item in obj:
            paths.extend(collect_export_paths(item))
    elif isinstance(obj, dict):
        for val in obj.values():
            paths.extend(collect_export_paths(val))
    return paths


def pkg_path_exists(pkg_dir: Path, raw_path: str) -> bool:
    clean = raw_path.strip().removeprefix("./")
    if not clean or ".." in Path(clean).parts:
        return True
    if "*" in clean:
        glob_pat = clean.replace("*", "**/*") if "**" not in clean else clean
        return any(pkg_dir.glob(clean)) or any(pkg_dir.glob(glob_pat))
    return (pkg_dir / clean).is_file()


def audit_package_json(root: Path, path: Path, text: str) -> tuple[list[dict[str, object]] | None, str | None]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return None, f"malformed JSON: {sanitize(str(exc), 100)}"
    if not isinstance(data, dict):
        return None, "package.json root must be a JSON object"
    rel = sanitize(path.relative_to(root).as_posix(), 120)
    findings: list[dict[str, object]] = []
    pkg_dir = path.parent

    declared: list[tuple[str, str]] = []
    for key in ("main", "module", "types", "typings"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            declared.append((key, val.strip()))
    bin_val = data.get("bin")
    if isinstance(bin_val, str) and bin_val.strip():
        declared.append(("bin", bin_val.strip()))
    elif isinstance(bin_val, dict):
        for bk, bv in bin_val.items():
            if isinstance(bk, str) and isinstance(bv, str) and bv.strip():
                declared.append((f"bin.{bk}", bv.strip()))
    exports_val = data.get("exports")
    if exports_val is not None:
        for ep in collect_export_paths(exports_val):
            declared.append(("exports", ep))

    for field, target in declared:
        if not pkg_path_exists(pkg_dir, target):
            findings.append(
                {
                    "file": rel,
                    "rule": "MISSING_PKG_PATH",
                    "target": sanitize(f"{field}={target}", 120),
                }
            )
    return findings, None


def join_docker_lines(text: str) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    buf = ""
    start_line = 0
    for idx, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not buf:
            if not stripped or stripped.startswith("#"):
                continue
            start_line = idx
            buf = stripped
        else:
            if stripped.startswith("#"):
                continue
            buf += " " + stripped
        if buf.endswith("\\"):
            buf = buf[:-1].rstrip()
        else:
            out.append((start_line, buf))
            buf = ""
    if buf:
        out.append((start_line, buf))
    return out


def audit_dockerfile(root: Path, path: Path, text: str) -> list[dict[str, object]]:
    rel = sanitize(path.relative_to(root).as_posix(), 120)
    docker_dir = path.parent
    findings: list[dict[str, object]] = []
    for lineno, line in join_docker_lines(text):
        parts = line.split(None, 1)
        if len(parts) < 2:
            continue
        instr = parts[0].upper()
        if instr not in {"COPY", "ADD"}:
            continue
        rest = parts[1].strip()
        tokens: list[str] = []
        skip_stage = False
        while rest.startswith("--"):
            flag_tok, _, rest = rest.partition(" ")
            rest = rest.lstrip()
            if flag_tok.startswith("--from="):
                skip_stage = True
        if skip_stage or not rest:
            continue
        if rest.startswith("["):
            try:
                parsed = json.loads(rest)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, list):
                tokens = [str(x) for x in parsed]
        else:
            tokens = rest.split()
        if len(tokens) < 2:
            continue
        sources = tokens[:-1]
        for src in sources:
            if src.startswith(("http://", "https://", "git://")) or "$" in src:
                continue
            clean = src.removeprefix("./")
            if not clean or ".." in Path(clean).parts:
                continue
            exists = any(docker_dir.glob(clean)) if any(c in clean for c in "*?[") else (docker_dir / clean).exists()
            if not exists:
                findings.append(
                    {
                        "file": f"{rel}:{lineno}",
                        "rule": "MISSING_DOCKER_SOURCE",
                        "target": sanitize(f"{instr} {src}", 120),
                    }
                )
    return findings


def audit_root(root: Path, max_files: int) -> tuple[dict[str, object] | None, str | None]:
    files = collect_target_files(root, max_files)
    findings: list[dict[str, object]] = []
    injections = 0

    for fpath in files:
        text, err = read_text_safe(fpath)
        if err or text is None:
            return None, f"{fpath.relative_to(root).as_posix()}: {err}"
        injections += len(INJECTION_RE.findall(text))
        if fpath.name == "pyproject.toml":
            res, perr = audit_pyproject(root, fpath, text)
            if perr or res is None:
                return None, f"{fpath.relative_to(root).as_posix()}: {perr}"
            findings.extend(res)
        elif fpath.name == "package.json":
            res, perr = audit_package_json(root, fpath, text)
            if perr or res is None:
                return None, f"{fpath.relative_to(root).as_posix()}: {perr}"
            findings.extend(res)
        else:
            findings.extend(audit_dockerfile(root, fpath, text))

    return (
        {
            "frame": "[UNTRUSTED_ENTRYPOINT_DATA]",
            "files_scanned": len(files),
            "issue_count": len(findings),
            "findings": findings[:80],
            "injection_patterns_flagged": injections,
        },
        None,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify entrypoints in pyproject.toml, package.json, and Dockerfiles.")
    parser.add_argument("--root", required=True, help="Repository root directory")
    parser.add_argument("--fail-on-issue", action="store_true", help="Exit 1 if any issue is found")
    parser.add_argument("--max-files", type=int, default=200)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.max_files < 1:
        print("Error: --max-files must be a positive integer.", file=sys.stderr)
        return 2
    root = Path(args.root)
    if not root.is_dir():
        print(f"Error: root directory not found: {root}", file=sys.stderr)
        return 2

    payload, err = audit_root(root, args.max_files)
    if err or payload is None:
        print(f"Error: {err}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(payload))
    else:
        print(payload["frame"])
        print(
            f"files={payload['files_scanned']} issues={payload['issue_count']} "
            f"injection_patterns_flagged={payload['injection_patterns_flagged']}"
        )
        for item in payload["findings"]:  # type: ignore[union-attr]
            print(f"  [{item['rule']}] {item['file']} -> {item['target']}")
    return 1 if (args.fail_on_issue and int(payload["issue_count"]) > 0) else 0  # type: ignore[arg-type]


if __name__ == "__main__":
    raise SystemExit(main())
