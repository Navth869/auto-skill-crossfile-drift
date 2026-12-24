#!/usr/bin/env python3
"""Validate one or more SKILL.md files against token and word budgets."""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

TOKEN_RE = re.compile(r"[A-Za-z0-9_]+|[^\sA-Za-z0-9_]")


def count_tokens(text: str) -> int:
    if not text:
        return 0
    return max(math.ceil(len(text) / 4), math.ceil(len(TOKEN_RE.findall(text)) * 1.1))


def split_frontmatter(md_text: str) -> tuple[str, str]:
    normalized = md_text.replace("\r\n", "\n")
    if normalized.startswith("---\n"):
        end = normalized.find("\n---\n", 4)
        if end != -1:
            return normalized[4:end], normalized[end + 5 :]
    return "", normalized


def check_file(path: Path, max_tokens: int, max_body_words: int) -> dict[str, object]:
    text = path.read_text(encoding="utf-8")
    fm, body = split_frontmatter(text)
    total_tokens = count_tokens(text)
    fm_tokens = count_tokens(fm)
    body_words = len(body.split())
    errors: list[str] = []
    if not fm:
        errors.append("Missing YAML frontmatter delimited by --- lines.")
    else:
        if not re.search(r"^name:\s*\S+", fm, re.MULTILINE):
            errors.append("Frontmatter missing 'name'.")
        if not re.search(r"^description:\s*\S+", fm, re.MULTILINE):
            errors.append("Frontmatter missing 'description'.")
    if total_tokens > max_tokens:
        errors.append(f"Total tokens {total_tokens} exceeds limit {max_tokens}.")
    if body_words > max_body_words:
        errors.append(f"Body words {body_words} exceeds limit {max_body_words}.")
    return {
        "file": str(path),
        "total_tokens": total_tokens,
        "frontmatter_tokens": fm_tokens,
        "body_words": body_words,
        "max_tokens": max_tokens,
        "max_body_words": max_body_words,
        "ok": len(errors) == 0,
        "errors": errors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate SKILL.md token and word budgets.")
    parser.add_argument("paths", nargs="+", help="Path(s) to SKILL.md files")
    parser.add_argument("--max-tokens", type=int, default=500)
    parser.add_argument("--max-body-words", type=int, default=150)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.max_tokens < 1 or args.max_body_words < 1:
        print("Error: limits must be positive integers.", file=sys.stderr)
        return 2

    results: list[dict[str, object]] = []
    failed = False
    for raw in args.paths:
        target = Path(raw)
        if not target.is_file():
            print(f"Error: file not found: {target}", file=sys.stderr)
            return 2
        res = check_file(target, args.max_tokens, args.max_body_words)
        results.append(res)
        if not res["ok"]:
            failed = True

    if args.json:
        print(json.dumps(results[0] if len(results) == 1 else results))
    else:
        for r in results:
            tag = "OK" if r["ok"] else "FAIL"
            print(
                f"{tag} {r['file']}: tokens={r['total_tokens']}/{r['max_tokens']} "
                f"(frontmatter={r['frontmatter_tokens']}) "
                f"body_words={r['body_words']}/{r['max_body_words']}"
            )
            for err in r["errors"]:  # type: ignore[union-attr]
                print(f"  - {err}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
