#!/usr/bin/env python3
"""Offline static auditor for docker-compose / compose YAML files."""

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
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", "dist", "build"}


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


def discover_compose_files(root: Path) -> list[Path]:
    found: list[Path] = []
    for p in sorted(root.rglob("*")):
        if any(part in SKIP_DIRS for part in p.relative_to(root).parts):
            continue
        if p.is_symlink() or not p.is_file():
            continue
        name = p.name.lower()
        if name.startswith(("docker-compose", "compose")) and p.suffix.lower() in {".yml", ".yaml"}:
            found.append(p)
    return found


def parse_services(text: str) -> dict[str, dict[str, object]]:
    services: dict[str, dict[str, object]] = {}
    lines = [strip_yaml_comment(ln) for ln in text.splitlines()]
    in_services = False
    services_indent = -1
    cur_svc: str | None = None
    svc_indent = -1
    cur_key: str | None = None
    key_indent = -1

    for idx, line in enumerate(lines):
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        stripped = line.strip()

        if not in_services:
            if re.match(r"^services\s*:\s*$", stripped):
                in_services = True
                services_indent = indent
            continue

        if indent <= services_indent:
            in_services = False
            cur_svc = None
            cur_key = None
            continue

        if cur_svc is None or indent <= svc_indent:
            m_svc = re.match(r"^([A-Za-z0-9_.-]+)\s*:\s*$", stripped)
            if m_svc and indent > services_indent:
                cur_svc = m_svc.group(1)
                svc_indent = indent
                cur_key = None
                services[cur_svc] = {
                    "line": idx + 1,
                    "image": None,
                    "build_context": None,
                    "dockerfile": None,
                    "ports": [],
                    "depends_on": [],
                    "env_files": [],
                }
            continue

        svc_data = services[cur_svc]
        if indent <= key_indent:
            cur_key = None

        if cur_key is None:
            m_key = re.match(r"^([a-zA-Z_][a-zA-Z0-9_-]*)\s*:\s*(.*)$", stripped)
            if not m_key:
                continue
            key, val = m_key.group(1), m_key.group(2).strip()
            if key == "image":
                svc_data["image"] = unquote(val) if val else None
            elif key == "build":
                if val:
                    svc_data["build_context"] = unquote(val)
                else:
                    cur_key = "build"
                    key_indent = indent
            elif key == "ports":
                if val.startswith("[") and val.endswith("]"):
                    ports_list: list[str] = svc_data["ports"]  # type: ignore[assignment]
                    ports_list.extend(unquote(x) for x in val[1:-1].split(",") if x.strip())
                else:
                    cur_key = "ports"
                    key_indent = indent
            elif key == "depends_on":
                if val.startswith("[") and val.endswith("]"):
                    dep_list: list[str] = svc_data["depends_on"]  # type: ignore[assignment]
                    dep_list.extend(unquote(x) for x in val[1:-1].split(",") if x.strip())
                else:
                    cur_key = "depends_on"
                    key_indent = indent
            elif key == "env_file":
                env_list: list[str] = svc_data["env_files"]  # type: ignore[assignment]
                if val:
                    if val.startswith("[") and val.endswith("]"):
                        env_list.extend(unquote(x) for x in val[1:-1].split(",") if x.strip())
                    else:
                        env_list.append(unquote(val))
                else:
                    cur_key = "env_file"
                    key_indent = indent
            continue

        if cur_key == "build":
            m_b = re.match(r"^(context|dockerfile)\s*:\s*(.+)$", stripped)
            if m_b:
                if m_b.group(1) == "context":
                    svc_data["build_context"] = unquote(m_b.group(2))
                else:
                    svc_data["dockerfile"] = unquote(m_b.group(2))
        elif cur_key == "ports":
            if stripped.startswith("- "):
                ports_list = svc_data["ports"]  # type: ignore[assignment]
                ports_list.append(unquote(stripped[2:]))
        elif cur_key == "depends_on":
            dep_list = svc_data["depends_on"]  # type: ignore[assignment]
            if stripped.startswith("- "):
                dep_list.append(unquote(stripped[2:]))
            else:
                m_dep = re.match(r"^([A-Za-z0-9_.-]+)\s*:", stripped)
                if m_dep and indent == key_indent + 2:
                    dep_list.append(m_dep.group(1))
        elif cur_key == "env_file":
            env_list = svc_data["env_files"]  # type: ignore[assignment]
            if stripped.startswith(("- path:", "path:")):
                env_list.append(unquote(stripped.split("path:", 1)[1]))
            elif stripped.startswith("- "):
                env_list.append(unquote(stripped[2:]))
    return services


def expand_host_ports(raw_spec: str) -> list[tuple[str, int, str]]:
    spec = raw_spec.strip()
    if not spec or "${" in spec or ":" not in spec:
        return []
    proto = "tcp"
    if "/" in spec:
        spec, proto = spec.rsplit("/", 1)
        proto = proto.lower().strip() or "tcp"
    parts = spec.split(":")
    if len(parts) == 2:
        ip = "0.0.0.0"
        host_part = parts[0].strip()
    elif len(parts) == 3:
        ip = parts[0].strip() or "0.0.0.0"
        host_part = parts[1].strip()
    else:
        return []
    if not host_part:
        return []
    if "-" in host_part:
        lo_s, hi_s = host_part.split("-", 1)
        if lo_s.isdigit() and hi_s.isdigit():
            lo, hi = int(lo_s), int(hi_s)
            if lo <= hi and (hi - lo) <= 200:
                return [(ip, p, proto) for p in range(lo, hi + 1)]
        return []
    if host_part.isdigit():
        return [(ip, int(host_part), proto)]
    return []


def is_unpinned_image(img: str) -> bool:
    s = img.strip()
    if not s or "${" in s:
        return False
    if "@sha256:" in s:
        return False
    last_seg = s.rsplit("/", 1)[-1]
    if ":" not in last_seg:
        return True
    tag = last_seg.rsplit(":", 1)[1].lower()
    return tag == "latest"


def audit_compose_file(root: Path, cpath: Path, text: str) -> list[dict[str, object]]:
    rel = sanitize(cpath.relative_to(root).as_posix(), 120)
    base_dir = cpath.parent
    services = parse_services(text)
    findings: list[dict[str, object]] = []
    bound_ports: dict[tuple[int, str], list[tuple[str, str]]] = {}

    for svc_name, data in sorted(services.items()):
        img = data["image"]
        if isinstance(img, str) and is_unpinned_image(img):
            findings.append({"file": rel, "service": sanitize(svc_name, 60), "rule": "UNPINNED_IMAGE", "detail": sanitize(img, 100)})

        for dep in data["depends_on"]:  # type: ignore[union-attr]
            if dep not in services:
                findings.append({"file": rel, "service": sanitize(svc_name, 60), "rule": "UNKNOWN_DEPENDS_ON", "detail": sanitize(str(dep), 80)})

        bctx = data["build_context"]
        ctx_dir = base_dir
        if isinstance(bctx, str) and "${" not in bctx and not bctx.startswith(("http://", "https://", "git://")):
            clean_ctx = bctx.removeprefix("./")
            ctx_dir = base_dir / clean_ctx
            if not ctx_dir.is_dir():
                findings.append({"file": rel, "service": sanitize(svc_name, 60), "rule": "MISSING_LOCAL_PATH", "detail": f"build context: {sanitize(bctx, 80)}"})
        dfile = data["dockerfile"]
        if isinstance(dfile, str) and "${" not in dfile:
            df_path = ctx_dir / dfile.removeprefix("./")
            if ctx_dir.is_dir() and not df_path.is_file():
                findings.append({"file": rel, "service": sanitize(svc_name, 60), "rule": "MISSING_LOCAL_PATH", "detail": f"dockerfile: {sanitize(dfile, 80)}"})

        for ef in data["env_files"]:  # type: ignore[union-attr]
            ef_s = str(ef)
            if "${" in ef_s:
                continue
            if not (base_dir / ef_s.removeprefix("./")).is_file():
                findings.append({"file": rel, "service": sanitize(svc_name, 60), "rule": "MISSING_LOCAL_PATH", "detail": f"env_file: {sanitize(ef_s, 80)}"})

        for raw_port in data["ports"]:  # type: ignore[union-attr]
            for ip, port, proto in expand_host_ports(str(raw_port)):
                existing = bound_ports.setdefault((port, proto), [])
                collided = [
                    other_svc
                    for other_ip, other_svc in existing
                    if other_ip == ip or other_ip == "0.0.0.0" or ip == "0.0.0.0"
                ]
                if collided:
                    findings.append(
                        {
                            "file": rel,
                            "service": sanitize(svc_name, 60),
                            "rule": "HOST_PORT_COLLISION",
                            "detail": f"host port {port}/{proto} collides with {sanitize(collided[0], 60)}",
                        }
                    )
                existing.append((ip, svc_name))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Static auditor for docker-compose / compose YAML files.")
    parser.add_argument("--root", required=True, help="Repository root directory")
    parser.add_argument("--file", help="Optional explicit compose file path")
    parser.add_argument("--fail-on-issue", action="store_true", help="Exit 1 if any issue is found")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    root = Path(args.root)
    if not root.is_dir():
        print(f"Error: root directory not found: {root}", file=sys.stderr)
        return 2

    if args.file:
        target = Path(args.file)
        if not target.is_absolute():
            target = root / target
        if not target.is_file() or target.is_symlink():
            print(f"Error: compose file not found: {target}", file=sys.stderr)
            return 2
        files = [target]
    else:
        files = discover_compose_files(root)

    findings: list[dict[str, object]] = []
    injections = 0
    for cpath in files:
        text, err = read_text_safe(cpath)
        if err or text is None:
            print(f"Error: {cpath.name}: {err}", file=sys.stderr)
            return 2
        injections += len(INJECTION_RE.findall(text))
        findings.extend(audit_compose_file(root, cpath, text))

    payload = {
        "frame": "[UNTRUSTED_COMPOSE_DATA]",
        "files_scanned": len(files),
        "issue_count": len(findings),
        "findings": findings[:80],
        "injection_patterns_flagged": injections,
    }
    if args.json:
        print(json.dumps(payload))
    else:
        print(payload["frame"])
        print(
            f"files={payload['files_scanned']} issues={payload['issue_count']} "
            f"injection_patterns_flagged={payload['injection_patterns_flagged']}"
        )
        for item in payload["findings"]:  # type: ignore[union-attr]
            print(f"  [{item['rule']}] {item['file']} ({item['service']}) — {item['detail']}")
    return 1 if (args.fail_on_issue and int(payload["issue_count"]) > 0) else 0  # type: ignore[arg-type]


if __name__ == "__main__":
    raise SystemExit(main())
