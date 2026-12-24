#!/usr/bin/env python3
"""Offline auditor for stale filesystem paths in GitHub Actions workflows and CODEOWNERS."""

from __future__ import annotations

import argparse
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


def strip_yaml_comment(line: str) -> str:
    in_single = False
    in_double = False
    for idx, ch in enumerate(line):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double and (idx == 0 or line[idx - 1].isspace()):
            return line[:idx].rstrip()
    return line.rstrip()


def unquote(val: str) -> str:
    s = val.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in {"'", '"'}:
        return s[1:-1].strip()
    return s


def is_pure_wildcard(pat: str) -> bool:
    return pat in {"*", "**"} or pat.startswith(("*.", "**/", "*"))


def path_matches_repo(root: Path, raw_pat: str, allow_unanchored: bool = False) -> bool:
    pat = raw_pat.strip().lstrip("!")
    if not pat or "${{" in pat:
        return True
    has_leading_slash = pat.startswith("/")
    clean = pat.lstrip("/").removeprefix("./")
    if not clean or ".." in Path(clean).parts:
        return True
    if any(ch in clean for ch in "*?["):
        if any(root.glob(clean)):
            return True
        if allow_unanchored and not has_leading_slash and "/" not in clean.rstrip("/"):
            return any(root.rglob(clean))
        prefix = re.split(r"[*?[]", clean, maxsplit=1)[0].rstrip("/")
        return bool(prefix and (root / prefix).exists())
    target = root / clean.rstrip("/")
    if target.exists():
        return True
    if allow_unanchored and not has_leading_slash and "/" not in clean.rstrip("/"):
        return any(root.rglob(clean.rstrip("/")))
    return False


def audit_codeowners(root: Path, path: Path, text: str) -> list[dict[str, object]]:
    rel = sanitize(path.relative_to(root).as_posix(), 120)
    findings: list[dict[str, object]] = []
    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        first_tok = line.split()[0]
        clean = first_tok.lstrip("/")
        if is_pure_wildcard(clean):
            continue
        if not path_matches_repo(root, first_tok, allow_unanchored=True):
            findings.append(
                {
                    "file": f"{rel}:{lineno}",
                    "rule": "DEAD_CODEOWNERS_PATH",
                    "target": sanitize(first_tok, 120),
                }
            )
    return findings


def collect_yaml_list_or_block(lines: list[str], start_idx: int, parent_indent: int) -> list[tuple[int, str]]:
    items: list[tuple[int, str]] = []
    idx = start_idx
    while idx < len(lines):
        cleaned = strip_yaml_comment(lines[idx])
        if not cleaned.strip():
            idx += 1
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        if indent <= parent_indent:
            break
        stripped = cleaned.strip()
        if stripped.startswith("- "):
            items.append((idx + 1, unquote(stripped[2:])))
        else:
            items.append((idx + 1, unquote(stripped)))
        idx += 1
    return items


def audit_workflow(root: Path, path: Path, text: str) -> list[dict[str, object]]:
    rel = sanitize(path.relative_to(root).as_posix(), 120)
    findings: list[dict[str, object]] = []
    lines = text.splitlines()
    for idx, raw_line in enumerate(lines):
        cleaned = strip_yaml_comment(raw_line)
        if not cleaned.strip():
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        stripped = cleaned.strip()
        if stripped.startswith("- "):
            stripped = stripped[2:].strip()
            indent += 2
        m = re.match(r"^(working-directory|cache-dependency-path|paths|paths-ignore)\s*:\s*(.*)$", stripped)
        if not m:
            continue
        key = m.group(1)
        val = m.group(2).strip()
        lineno = idx + 1

        if key == "working-directory":
            target = unquote(val)
            if not target or "${{" in target:
                continue
            clean = target.removeprefix("./").rstrip("/")
            if ".." in Path(clean).parts:
                continue
            if not (root / clean).is_dir():
                findings.append({"file": f"{rel}:{lineno}", "rule": "MISSING_WORKING_DIR", "target": sanitize(target, 120)})
        elif key == "cache-dependency-path":
            entries: list[tuple[int, str]] = []
            if not val or val in {"|", ">", "|-", ">-", "|+", ">+"}:
                entries = collect_yaml_list_or_block(lines, idx + 1, indent)
            elif val.startswith("[") and val.endswith("]"):
                entries = [(lineno, unquote(part)) for part in val[1:-1].split(",") if part.strip()]
            else:
                entries = [(lineno, unquote(val))]
            for eline, ep in entries:
                if not ep or "${{" in ep:
                    continue
                if not path_matches_repo(root, ep, allow_unanchored=False):
                    findings.append({"file": f"{rel}:{eline}", "rule": "MISSING_CACHE_PATH", "target": sanitize(ep, 120)})
        elif key in {"paths", "paths-ignore"}:
            entries = []
            if not val:
                entries = collect_yaml_list_or_block(lines, idx + 1, indent)
            elif val.startswith("[") and val.endswith("]"):
                entries = [(lineno, unquote(part)) for part in val[1:-1].split(",") if part.strip()]
            else:
                entries = [(lineno, unquote(val))]
            for eline, ep in entries:
                clean = ep.lstrip("!").lstrip("/").removeprefix("./")
                if not clean or "${{" in clean or is_pure_wildcard(clean):
                    continue
                if not path_matches_repo(root, ep, allow_unanchored=False):
                    findings.append({"file": f"{rel}:{eline}", "rule": "STALE_WORKFLOW_PATH", "target": sanitize(ep, 120)})
    return findings


def audit_root(root: Path) -> tuple[dict[str, object] | None, str | None]:
    targets: list[tuple[str, Path]] = []
    for rel in ("CODEOWNERS", ".github/CODEOWNERS", "docs/CODEOWNERS"):
        cand = root / rel
        if cand.is_file() and not cand.is_symlink():
            targets.append(("codeowners", cand))
    wf_dir = root / ".github" / "workflows"
    if wf_dir.is_dir():
        for wf in sorted(wf_dir.iterdir()):
            if wf.is_file() and not wf.is_symlink() and wf.suffix in {".yml", ".yaml"}:
                targets.append(("workflow", wf))

    findings: list[dict[str, object]] = []
    injections = 0
    for kind, path in targets:
        text, err = read_text_safe(path)
        if err or text is None:
            return None, f"{path.relative_to(root).as_posix()}: {err}"
        injections += len(INJECTION_RE.findall(text))
        if kind == "codeowners":
            findings.extend(audit_codeowners(root, path, text))
        else:
            findings.extend(audit_workflow(root, path, text))

    return (
        {
            "frame": "[UNTRUSTED_CI_CONFIG_DATA]",
            "files_scanned": len(targets),
            "issue_count": len(findings),
            "findings": findings[:80],
            "injection_patterns_flagged": injections,
        },
        None,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit GitHub Actions workflows and CODEOWNERS for stale paths.")
    parser.add_argument("--root", required=True, help="Repository root directory")
    parser.add_argument("--fail-on-issue", action="store_true", help="Exit 1 if any stale path is found")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    root = Path(args.root)
    if not root.is_dir():
        print(f"Error: root directory not found: {root}", file=sys.stderr)
        return 2

    payload, err = audit_root(root)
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
