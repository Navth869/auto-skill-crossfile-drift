#!/usr/bin/env python3
"""Offline AST-based JSON fixture vs Python model drift checker."""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from dataclasses import dataclass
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
IGNORED_JSON_NAMES = {"package.json", "package-lock.json", "composer.json"}


@dataclass
class FieldSpec:
    name: str
    required: bool
    allowed_types: set[str]  # "int", "float", "str", "bool", "list", "dict", "none", "any"


def sanitize(text: str, limit: int = 140) -> str:
    cleaned = CTRL_RE.sub("", text).replace("\r", " ").replace("\n", " ").strip()
    if len(cleaned) > limit:
        return cleaned[: limit - 3] + "..."
    return cleaned


def camel_to_snake(name: str) -> str:
    s1 = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", name)
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", s1).lower()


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


def iter_files(root: Path, suffix: str, max_files: int) -> list[Path]:
    found: list[Path] = []
    for p in sorted(root.rglob(f"*{suffix}")):
        if any(part in SKIP_DIRS for part in p.relative_to(root).parts):
            continue
        if p.is_symlink() or not p.is_file():
            continue
        found.append(p)
        if len(found) >= max_files:
            break
    return found


def base_name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def parse_annotation(ann: ast.expr) -> tuple[set[str], bool | None]:
    """Return (allowed_primitive_types, required_override)."""
    if isinstance(ann, ast.Constant):
        if ann.value is None:
            return {"none"}, None
        if isinstance(ann.value, str):
            try:
                parsed = ast.parse(ann.value, mode="eval").body
                return parse_annotation(parsed)
            except SyntaxError:
                return {"any"}, None
        return {"any"}, None

    if isinstance(ann, ast.BinOp) and isinstance(ann.op, ast.BitOr):
        lt, lr = parse_annotation(ann.left)
        rt, rr = parse_annotation(ann.right)
        return lt | rt, lr if lr is not None else rr

    if isinstance(ann, ast.Subscript):
        head = base_name(ann.value)
        if head == "Required":
            types, _ = parse_annotation(ann.slice)
            return types, True
        if head == "NotRequired":
            types, _ = parse_annotation(ann.slice)
            return types, False
        if head == "Optional":
            types, ov = parse_annotation(ann.slice)
            return types | {"none"}, ov
        if head == "Union":
            elts = ann.slice.elts if isinstance(ann.slice, ast.Tuple) else [ann.slice]
            combined: set[str] = set()
            ov: bool | None = None
            for elt in elts:
                t, o = parse_annotation(elt)
                combined |= t
                if ov is None:
                    ov = o
            return combined or {"any"}, ov
        if head == "Annotated":
            if isinstance(ann.slice, ast.Tuple) and ann.slice.elts:
                return parse_annotation(ann.slice.elts[0])
            return {"any"}, None
        if head in {"list", "List", "Sequence", "MutableSequence", "tuple", "Tuple", "set", "Set", "frozenset", "FrozenSet"}:
            return {"list"}, None
        if head in {"dict", "Dict", "Mapping", "MutableMapping"}:
            return {"dict"}, None
        if head == "Literal":
            elts = ann.slice.elts if isinstance(ann.slice, ast.Tuple) else [ann.slice]
            ltypes: set[str] = set()
            for elt in elts:
                if isinstance(elt, ast.Constant):
                    if elt.value is None:
                        ltypes.add("none")
                    elif isinstance(elt.value, bool):
                        ltypes.add("bool")
                    elif isinstance(elt.value, int):
                        ltypes.add("int")
                    elif isinstance(elt.value, float):
                        ltypes.add("float")
                    elif isinstance(elt.value, str):
                        ltypes.add("str")
            return ltypes or {"any"}, None
        return {"any"}, None

    nm = base_name(ann)
    mapping = {
        "int": "int",
        "float": "float",
        "str": "str",
        "bool": "bool",
        "list": "list",
        "List": "list",
        "Sequence": "list",
        "tuple": "list",
        "Tuple": "list",
        "dict": "dict",
        "Dict": "dict",
        "Mapping": "dict",
        "None": "none",
        "Any": "any",
    }
    return {mapping.get(nm, "any")}, None


def is_dataclass_decorator(dec: ast.expr) -> bool:
    if isinstance(dec, ast.Call):
        return base_name(dec.func) == "dataclass"
    return base_name(dec) == "dataclass"


def extract_models(root: Path, max_files: int) -> tuple[dict[str, dict[str, FieldSpec]], int]:
    models: dict[str, dict[str, FieldSpec]] = {}
    injections = 0
    for py_path in iter_files(root, ".py", max_files):
        text, err = read_text_safe(py_path)
        if err or text is None:
            continue
        injections += len(INJECTION_RE.findall(text))
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            is_dc = any(is_dataclass_decorator(d) for d in node.decorator_list)
            base_names = {base_name(b) for b in node.bases}
            is_td = "TypedDict" in base_names
            is_bm = "BaseModel" in base_names
            if not (is_dc or is_td or is_bm):
                continue
            default_req = True
            if is_td:
                for kw in node.keywords:
                    if kw.arg == "total" and isinstance(kw.value, ast.Constant) and kw.value.value is False:
                        default_req = False
            fields: dict[str, FieldSpec] = {}
            for item in node.body:
                if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                    fname = item.target.id
                    if fname.startswith("__"):
                        continue
                    types, req_ov = parse_annotation(item.annotation)
                    if is_td:
                        req = default_req if req_ov is None else req_ov
                    else:
                        req = (item.value is None) if req_ov is None else req_ov
                        if is_bm and isinstance(item.value, ast.Call) and base_name(item.value.func) == "Field":
                            if item.value.args and isinstance(item.value.args[0], ast.Constant) and item.value.args[0].value is Ellipsis:
                                req = True
                            elif item.value.args:
                                req = False
                    fields[fname] = FieldSpec(name=fname, required=req, allowed_types=types)
            models[node.name] = fields
    return models, injections


def value_matches(val: object, allowed: set[str]) -> bool:
    if "any" in allowed:
        return True
    if val is None:
        return "none" in allowed
    if isinstance(val, bool):
        return "bool" in allowed
    if isinstance(val, int):
        return "int" in allowed or "float" in allowed
    if isinstance(val, float):
        return "float" in allowed
    if isinstance(val, str):
        return "str" in allowed
    if isinstance(val, list):
        return "list" in allowed
    if isinstance(val, dict):
        return "dict" in allowed
    return True


def actual_type_name(val: object) -> str:
    if val is None:
        return "None"
    return type(val).__name__


def validate_object(
    rel_file: str,
    model_name: str,
    model_fields: dict[str, FieldSpec],
    obj: dict[str, object],
    prefix: str,
) -> list[dict[str, object]]:
    findings: list[dict[str, object]] = []
    for fname, spec in sorted(model_fields.items()):
        if spec.required and fname not in obj:
            findings.append(
                {
                    "file": rel_file,
                    "model": model_name,
                    "rule": "MISSING_REQUIRED_KEY",
                    "field": sanitize(f"{prefix}{fname}", 100),
                    "detail": "required field missing",
                }
            )
    for k, v in sorted(obj.items()):
        if k == "__model__":
            continue
        if k not in model_fields:
            findings.append(
                {
                    "file": rel_file,
                    "model": model_name,
                    "rule": "UNKNOWN_FIXTURE_KEY",
                    "field": sanitize(f"{prefix}{k}", 100),
                    "detail": "key not declared on model",
                }
            )
            continue
        spec = model_fields[k]
        if not value_matches(v, spec.allowed_types):
            expected = "|".join(sorted(spec.allowed_types))
            findings.append(
                {
                    "file": rel_file,
                    "model": model_name,
                    "rule": "TYPE_MISMATCH",
                    "field": sanitize(f"{prefix}{k}", 100),
                    "detail": f"expected {expected}, got {actual_type_name(v)}",
                }
            )
    return findings


def audit_root(root: Path, raw_maps: list[str], max_files: int) -> tuple[dict[str, object] | None, str | None]:
    models, injections = extract_models(root, max_files)
    explicit_pairs: list[tuple[str, Path]] = []
    mapped_paths: set[Path] = set()
    for entry in raw_maps:
        if "=" not in entry:
            return None, f"invalid --map value (expected ClassName=rel/file.json): {sanitize(entry, 80)}"
        cls_name, raw_path = entry.split("=", 1)
        cls_name = cls_name.strip()
        raw_path = raw_path.strip()
        if cls_name not in models:
            return None, f"model not found for --map: {sanitize(cls_name, 80)}"
        fpath = (root / raw_path).resolve()
        try:
            fpath.relative_to(root.resolve())
        except ValueError:
            return None, f"--map path escapes root: {sanitize(raw_path, 80)}"
        if not fpath.is_file() or fpath.is_symlink():
            return None, f"--map fixture not found: {sanitize(raw_path, 80)}"
        explicit_pairs.append((cls_name, fpath))
        mapped_paths.add(fpath)

    snake_models = sorted(((camel_to_snake(name), name) for name in models), key=lambda x: len(x[0]), reverse=True)
    pairs: list[tuple[str, Path]] = list(explicit_pairs)

    for jpath in iter_files(root, ".json", max_files):
        resolved = jpath.resolve()
        if resolved in mapped_paths:
            continue
        if jpath.name in IGNORED_JSON_NAMES or jpath.name.startswith("tsconfig"):
            continue
        text, err = read_text_safe(jpath)
        if err or text is None:
            return None, f"{jpath.relative_to(root).as_posix()}: {err}"
        injections += len(INJECTION_RE.findall(text))
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            return None, f"{jpath.relative_to(root).as_posix()}: malformed JSON: {sanitize(str(exc), 100)}"
        matched_model: str | None = None
        if isinstance(data, dict) and isinstance(data.get("__model__"), str) and data["__model__"] in models:
            matched_model = data["__model__"]
        elif isinstance(data, list) and data and isinstance(data[0], dict) and isinstance(data[0].get("__model__"), str) and data[0]["__model__"] in models:
            matched_model = data[0]["__model__"]
        else:
            stem = jpath.stem.lower()
            for sname, mname in snake_models:
                if stem == sname or stem.startswith(sname + "_"):
                    matched_model = mname
                    break
        if matched_model is not None:
            pairs.append((matched_model, jpath))

    findings: list[dict[str, object]] = []
    for cls_name, jpath in pairs:
        rel = sanitize(jpath.relative_to(root).as_posix(), 120)
        text, err = read_text_safe(jpath)
        if err or text is None:
            return None, f"{rel}: {err}"
        if jpath.resolve() in mapped_paths:
            injections += len(INJECTION_RE.findall(text))
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            return None, f"{rel}: malformed JSON: {sanitize(str(exc), 100)}"
        mfields = models[cls_name]
        if isinstance(data, dict):
            findings.extend(validate_object(rel, cls_name, mfields, data, ""))
        elif isinstance(data, list):
            for idx, item in enumerate(data):
                if isinstance(item, dict):
                    findings.extend(validate_object(rel, cls_name, mfields, item, f"[{idx}]."))

    return (
        {
            "frame": "[UNTRUSTED_FIXTURE_DATA]",
            "models_found": len(models),
            "fixtures_checked": len(pairs),
            "issue_count": len(findings),
            "findings": findings[:80],
            "injection_patterns_flagged": injections,
        },
        None,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare JSON test fixtures against Python model AST definitions.")
    parser.add_argument("--root", required=True, help="Repository root directory")
    parser.add_argument("--map", action="append", default=[], dest="maps", help="Explicit ClassName=rel/fixture.json pair")
    parser.add_argument("--fail-on-issue", action="store_true", help="Exit 1 if any drift issue is found")
    parser.add_argument("--max-files", type=int, default=300)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.max_files < 1:
        print("Error: --max-files must be a positive integer.", file=sys.stderr)
        return 2
    root = Path(args.root)
    if not root.is_dir():
        print(f"Error: root directory not found: {root}", file=sys.stderr)
        return 2

    payload, err = audit_root(root, args.maps, args.max_files)
    if err or payload is None:
        print(f"Error: {err}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(payload))
    else:
        print(payload["frame"])
        print(
            f"models={payload['models_found']} fixtures={payload['fixtures_checked']} "
            f"issues={payload['issue_count']} injection_patterns_flagged={payload['injection_patterns_flagged']}"
        )
        for item in payload["findings"]:  # type: ignore[union-attr]
            print(f"  [{item['rule']}] {item['file']} ({item['model']}.{item['field']}) — {item['detail']}")
    return 1 if (args.fail_on_issue and int(payload["issue_count"]) > 0) else 0  # type: ignore[arg-type]


if __name__ == "__main__":
    raise SystemExit(main())
