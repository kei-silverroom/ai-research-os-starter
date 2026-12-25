#!/usr/bin/env python3
"""Weekly digest generator for Obsidian-style daily notes and EXPERIMENT_LOG.md.

Key safety features:
- Only updates content between <!-- AUTO:START --> and <!-- AUTO:END --> markers.
- Refuses to overwrite if markers are corrupted (half-missing or inverted) so manual
  reflections can never be accidentally destroyed.
- Gracefully skips invalid calendar filenames (e.g. 2026-99-99.md).
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path
from typing import List, Optional, Tuple

AUTO_START = "<!-- AUTO:START -->"
AUTO_END = "<!-- AUTO:END -->"

DATE_HEADING_RE = re.compile(r"^##\s+(\d{4}-\d{2}-\d{2})(?:\s+.*)?$")
TASK_DONE_RE = re.compile(r"^\s*[-*]\s+\[[xX]\]\s+(.+)$")
TASK_OPEN_RE = re.compile(r"^\s*[-*]\s+\[\s\]\s+(.+)$")


def _try_parse_date(date_str: str) -> Optional[dt.date]:
    try:
        return dt.date.fromisoformat(date_str)
    except ValueError:
        return None


def parse_daily_notes(daily_dir: Path, start: dt.date, end: dt.date) -> Tuple[List[str], List[str]]:
    done: List[str] = []
    pending: List[str] = []
    if not daily_dir.exists():
        return done, pending

    for md in sorted(daily_dir.glob("*.md")):
        m = re.match(r"(\d{4}-\d{2}-\d{2})", md.stem)
        if not m:
            continue
        day = _try_parse_date(m.group(1))
        if day is None or not (start <= day <= end):
            continue
        for line in md.read_text(encoding="utf-8").splitlines():
            dm = TASK_DONE_RE.match(line)
            if dm:
                done.append(f"{day.isoformat()}: {dm.group(1).strip()}")
                continue
            om = TASK_OPEN_RE.match(line)
            if om:
                pending.append(f"{day.isoformat()}: {om.group(1).strip()}")
    return done, pending


def parse_experiment_log(log_path: Optional[Path], start: dt.date, end: dt.date) -> List[str]:
    entries: List[str] = []
    if not log_path or not log_path.exists():
        return entries

    for line in log_path.read_text(encoding="utf-8").splitlines():
        m = DATE_HEADING_RE.match(line.strip())
        if not m:
            continue
        day = _try_parse_date(m.group(1))
        if day is not None and start <= day <= end:
            entries.append(line.strip().lstrip("# ").strip())
    return entries


def build_auto_block(start: dt.date, end: dt.date, done: List[str], pending: List[str], logs: List[str]) -> str:
    lines = [
        AUTO_START,
        f"集計期間: **{start.isoformat()} 〜 {end.isoformat()}**",
        "",
        f"### 完了タスク ({len(done)}件)",
    ]
    if done:
        lines.extend(f"- [x] {item}" for item in done)
    else:
        lines.append("- （該当なし）")

    lines.extend(["", f"### 未完了・引き継ぎタスク ({len(pending)}件)"])
    if pending:
        lines.extend(f"- [ ] {item}" for item in pending)
    else:
        lines.append("- （該当なし）")

    lines.extend(["", f"### 実験・作業ログの見出し ({len(logs)}件)"])
    if logs:
        lines.extend(f"- {item}" for item in logs)
    else:
        lines.append("- （該当なし）")

    lines.append(AUTO_END)
    return "\n".join(lines)


def merge_preserving_manual_notes(existing_text: Optional[str], week_label: str, auto_block: str) -> str:
    if existing_text:
        has_start = AUTO_START in existing_text
        has_end = AUTO_END in existing_text
        if has_start != has_end:
            raise ValueError("Corrupted weekly file: only one of AUTO:START / AUTO:END marker is present.")
        if has_start and has_end:
            start_idx = existing_text.find(AUTO_START)
            end_idx = existing_text.find(AUTO_END)
            if end_idx < start_idx:
                raise ValueError("Corrupted weekly file: AUTO:END appears before AUTO:START.")
            before = existing_text[:start_idx]
            after = existing_text[end_idx + len(AUTO_END):]
            return before + auto_block + after
        return existing_text.rstrip() + "\n\n" + auto_block + "\n"

    return (
        f"# 週次レビュー {week_label}\n\n"
        f"{auto_block}\n\n"
        "## 今週の考察・振り返り（手編集エリア・自動更新で上書きされません）\n\n"
        "- うまくいった点:\n"
        "- 詰まった点・次週の優先事項:\n"
    )


def generate_weekly(
    daily_dir: Path,
    log_path: Optional[Path],
    out_path: Path,
    end_date: dt.date,
    days: int = 7,
) -> Path:
    if days <= 0:
        raise ValueError("days must be a positive integer")
    start_date = end_date - dt.timedelta(days=days - 1)
    iso_year, iso_week, _ = end_date.isocalendar()
    week_label = f"{iso_year}-W{iso_week:02d}"

    done, pending = parse_daily_notes(daily_dir, start_date, end_date)
    logs = parse_experiment_log(log_path, start_date, end_date) if log_path else []
    auto_block = build_auto_block(start_date, end_date, done, pending, logs)

    existing = out_path.read_text(encoding="utf-8") if out_path.exists() else None
    merged = merge_preserving_manual_notes(existing, week_label, auto_block)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(merged, encoding="utf-8")
    return out_path


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Generate a weekly Markdown digest while preserving manual notes.")
    parser.add_argument("--daily-dir", required=True, help="Directory containing YYYY-MM-DD.md daily notes")
    parser.add_argument("--log", default="", help="Optional path to EXPERIMENT_LOG.md")
    parser.add_argument("--out", required=True, help="Output weekly Markdown file path")
    parser.add_argument("--end-date", default=dt.date.today().isoformat(), help="End date (YYYY-MM-DD)")
    parser.add_argument("--days", type=int, default=7, help="Lookback window in days (default: 7)")
    args = parser.parse_args(argv)

    try:
        end = dt.date.fromisoformat(args.end_date)
        out = generate_weekly(
            Path(args.daily_dir),
            Path(args.log) if args.log else None,
            Path(args.out),
            end,
            days=args.days,
        )
    except ValueError as err:
        print(f"Error: {err}", file=sys.stderr)
        return 1

    print(f"Weekly digest written: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
