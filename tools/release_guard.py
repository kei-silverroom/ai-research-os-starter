#!/usr/bin/env python3
"""Safe open-source release sanitizer and privacy/i18n guard.

Capabilities:
1. sanitize: Stages whitelisted files from a private source tree into a temporary
   directory, strips [internal]...[/internal] blocks (with line-numbered errors),
   applies safe renames, runs privacy/i18n checks (and optional test_command), and
   ONLY writes to --dst if every check passes with 0 issues.
2. check: Audits every file in a directory (no extension allowlist bypass) for
   forbidden keywords, personal paths, LAN/Tailscale IPs, emails, secrets, leftover
   internal markers, and nested Japanese/English i18n key/placeholder parity.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

INTERNAL_START = "[internal]"
INTERNAL_END = "[/internal]"

DEFAULT_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("macos-abs-path", re.compile(r"/Users/[A-Za-z0-9._-]+")),
    ("linux-abs-path", re.compile(r"/home/(?!user\b|dev\b|runner\b)[A-Za-z0-9._-]+")),
    ("win-abs-path", re.compile(r"[A-Za-z]:\\Users\\(?!user\b|example\b)[A-Za-z0-9._-]+")),
    ("tailscale-ip", re.compile(r"\b100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}\b")),
    ("private-lan-ip", re.compile(r"\b(?:192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b")),
    ("api-key", re.compile(r"\b(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35})\b")),
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
]
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
SAFE_EMAIL_DOMAINS = {"example.com", "example.org", "users.noreply.github.com"}


class InternalMarkerError(ValueError):
    def __init__(self, lineno: int, message: str) -> None:
        super().__init__(message)
        self.lineno = lineno


def strip_internal_blocks(text: str) -> str:
    """Removes [internal]...[/internal] blocks (multi-line or same-line) with strict validation."""
    out: List[str] = []
    skipping = False
    open_line = 0

    for lineno, line in enumerate(text.splitlines(keepends=True), start=1):
        has_start = INTERNAL_START in line
        has_end = INTERNAL_END in line

        if has_start and has_end:
            start_idx = line.index(INTERNAL_START)
            end_idx = line.index(INTERNAL_END)
            if skipping:
                raise InternalMarkerError(lineno, "nested [internal] marker detected")
            if end_idx < start_idx:
                raise InternalMarkerError(lineno, "found [/internal] before [internal] on same line")
            # Drop the whole line containing a same-line internal block
            continue

        if has_start:
            if skipping:
                raise InternalMarkerError(lineno, f"nested [internal] marker (previous opened at line {open_line})")
            skipping = True
            open_line = lineno
            continue

        if has_end:
            if not skipping:
                raise InternalMarkerError(lineno, "found [/internal] without matching [internal]")
            skipping = False
            open_line = 0
            continue

        if not skipping:
            out.append(line)

    if skipping:
        raise InternalMarkerError(open_line, "unclosed [internal] marker")
    return "".join(out)


def flatten_dict(data: Dict[str, Any], prefix: str = "") -> Dict[str, str]:
    flat: Dict[str, str] = {}
    for k, v in data.items():
        full_key = f"{prefix}.{k}" if prefix else str(k)
        if isinstance(v, dict):
            flat.update(flatten_dict(v, full_key))
        else:
            flat[full_key] = str(v)
    return flat


def check_i18n_parity(i18n_dir: Path) -> List[str]:
    issues: List[str] = []
    ja_file = i18n_dir / "ja.json"
    en_file = i18n_dir / "en.json"
    if not ja_file.exists() or not en_file.exists():
        return [f"i18n check failed: both {ja_file.name} and {en_file.name} must exist in {i18n_dir}"]
    ja = flatten_dict(json.loads(ja_file.read_text(encoding="utf-8")))
    en = flatten_dict(json.loads(en_file.read_text(encoding="utf-8")))
    ja_keys: Set[str] = set(ja.keys())
    en_keys: Set[str] = set(en.keys())
    for k in sorted(ja_keys - en_keys):
        issues.append(f"i18n missing in en.json: {k}")
    for k in sorted(en_keys - ja_keys):
        issues.append(f"i18n missing in ja.json: {k}")
    placeholder_re = re.compile(r"\{[A-Za-z0-9_]+\}")
    for k in sorted(ja_keys & en_keys):
        ja_ph = set(placeholder_re.findall(ja[k]))
        en_ph = set(placeholder_re.findall(en[k]))
        if ja_ph != en_ph:
            issues.append(f"i18n placeholder mismatch for '{k}': ja={sorted(ja_ph)} vs en={sorted(en_ph)}")
    return issues


def _extract_lines(path: Path) -> Tuple[bool, List[Tuple[int, str]]]:
    raw = path.read_bytes()
    try:
        return True, list(enumerate(raw.decode("utf-8").splitlines(), start=1))
    except UnicodeDecodeError:
        chunks = re.findall(rb"[\x20-\x7e]{6,}", raw)
        return False, [(idx, c.decode("ascii", errors="ignore")) for idx, c in enumerate(chunks, start=1)]


def check_directory(target: Path, forbid: List[str], i18n_dir: Optional[Path] = None) -> List[str]:
    issues: List[str] = []
    for path in sorted(target.rglob("*")):
        if not path.is_file():
            continue
        if ".git" in path.parts or "__pycache__" in path.parts or path.name == ".DS_Store":
            continue
        is_text, lines = _extract_lines(path)
        rel = path.relative_to(target)
        loc_prefix = "" if is_text else "binary-chunk#"
        for lineno, line in lines:
            if INTERNAL_START in line or INTERNAL_END in line:
                issues.append(f"{rel}:{loc_prefix}{lineno}: leftover internal marker")
            low = line.lower()
            for term in forbid:
                if term.lower() in low:
                    issues.append(f"{rel}:{loc_prefix}{lineno}: forbidden keyword '{term}'")
            for name, pat in DEFAULT_PATTERNS:
                m = pat.search(line)
                if m:
                    issues.append(f"{rel}:{loc_prefix}{lineno}: [{name}] {m.group(0)}")
            for m in EMAIL_RE.finditer(line):
                if m.group(1).lower() not in SAFE_EMAIL_DOMAINS:
                    issues.append(f"{rel}:{loc_prefix}{lineno}: [email] {m.group(0)}")
    if i18n_dir is not None:
        issues.extend(check_i18n_parity(i18n_dir))
    return issues


def _ensure_safe_pair(src: Path, dst: Path) -> None:
    if src == dst or dst.is_relative_to(src) or src.is_relative_to(dst):
        raise ValueError(f"Unsafe src/dst relationship: src={src}, dst={dst}")


def cmd_sanitize(args: argparse.Namespace) -> int:
    src = Path(args.src).resolve()
    dst = Path(args.dst).resolve()
    try:
        _ensure_safe_pair(src, dst)
    except ValueError as err:
        print(f"Error: {err}", file=sys.stderr)
        return 1

    if dst.exists() and not args.force:
        print(f"Error: destination exists ({dst}). Pass --force to overwrite.", file=sys.stderr)
        return 1

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    renames: Dict[str, str] = cfg.get("rename", {})
    files: List[str] = cfg.get("files", [])
    binary_allow: Set[str] = set(cfg.get("binary_allow", []))
    forbid: List[str] = cfg.get("forbid", [])
    i18n_rel: Optional[str] = cfg.get("i18n_dir")
    test_cmd: Optional[List[str]] = cfg.get("test_command")

    # Stage inside a temporary directory so dst is NEVER created/modified on failure
    with tempfile.TemporaryDirectory(prefix="release_guard_stage_") as tmp_name:
        stage = Path(tmp_name).resolve()
        for rel_str in files:
            rel_path = Path(rel_str)
            if rel_path.is_absolute() or ".." in rel_path.parts:
                print(f"Error: path traversal rejected in manifest: {rel_str}", file=sys.stderr)
                return 1
            src_file = (src / rel_path).resolve()
            out_file = (stage / rel_path).resolve()
            if not src_file.is_relative_to(src) or not out_file.is_relative_to(stage):
                print(f"Error: resolved path escapes root: {rel_str}", file=sys.stderr)
                return 1
            if not src_file.exists():
                print(f"Error: listed file missing: {src_file}", file=sys.stderr)
                return 1

            out_file.parent.mkdir(parents=True, exist_ok=True)
            raw_bytes = src_file.read_bytes()
            try:
                raw_text = raw_bytes.decode("utf-8")
            except UnicodeDecodeError:
                if rel_str not in binary_allow:
                    print(
                        f"Error: binary file '{rel_str}' is not listed in binary_allow.",
                        file=sys.stderr,
                    )
                    return 2
                shutil.copy2(src_file, out_file)
                continue

            try:
                cleaned = strip_internal_blocks(raw_text)
            except InternalMarkerError as err:
                print(f"RELEASE CHECK FAILED:\n  - {rel_str}:{err.lineno}: {err}", file=sys.stderr)
                return 2

            for old, new in renames.items():
                cleaned = cleaned.replace(old, new)
            out_file.write_text(cleaned, encoding="utf-8")

        i18n_path = (stage / i18n_rel) if i18n_rel else None
        issues = check_directory(stage, forbid, i18n_path)
        if issues:
            print(f"RELEASE CHECK FAILED ({len(issues)} issues); destination untouched:", file=sys.stderr)
            for item in issues:
                print(f"  - {item}", file=sys.stderr)
            return 2

        if test_cmd:
            test_res = subprocess.run(test_cmd, cwd=stage, capture_output=True, text=True)
            if test_res.returncode != 0:
                print("RELEASE TEST FAILED; destination untouched:", file=sys.stderr)
                if test_res.stdout:
                    print(test_res.stdout, file=sys.stderr)
                if test_res.stderr:
                    print(test_res.stderr, file=sys.stderr)
                return 2

        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(stage, dst)

    print(f"Sanitized {len(files)} files into {dst} with 0 issues.")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    target = Path(args.target).resolve()
    i18n_dir = Path(args.i18n).resolve() if args.i18n else None
    issues = check_directory(target, args.forbid or [], i18n_dir)
    if issues:
        print(f"CHECK FAILED ({len(issues)} issues):", file=sys.stderr)
        for item in issues:
            print(f"  - {item}", file=sys.stderr)
        return 1
    print(f"CHECK PASSED: 0 issues in {target}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Public release sanitizer and privacy/i18n guard.")
    sub = p.add_subparsers(dest="command", required=True)

    ps = sub.add_parser("sanitize")
    ps.add_argument("--src", required=True)
    ps.add_argument("--dst", required=True)
    ps.add_argument("--config", required=True)
    ps.add_argument("--force", action="store_true")
    ps.set_defaults(func=cmd_sanitize)

    pc = sub.add_parser("check")
    pc.add_argument("target")
    pc.add_argument("--forbid", nargs="*", default=[])
    pc.add_argument("--i18n", default=None)
    pc.set_defaults(func=cmd_check)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
