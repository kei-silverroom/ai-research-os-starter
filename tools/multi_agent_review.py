#!/usr/bin/env python3
"""Multi-agent independent review and re-judgement state machine CLI.

Enforces cross-model review discipline:
- Author and Reviewer MUST belong to different model families (prevents self-review bias).
- Reviews are only accepted for tickets in 'in_review' state (must submit first; cannot overwrite accepted).
- A ticket cannot be promoted to 'accepted' while any Major issue remains unresolved.
- Negative major/minor counts are rejected; override usage is recorded in the audit trail.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_state(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {"version": 1, "tickets": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def save_state(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def normalize_family(agent: str) -> str:
    low = agent.strip().lower()
    if "claude" in low or "anthropic" in low:
        return "claude"
    if "codex" in low or "gpt" in low or "openai" in low:
        return "codex"
    if "gemini" in low or "google" in low:
        return "gemini"
    return low


def cmd_init(args: argparse.Namespace) -> int:
    path = Path(args.state)
    if path.exists() and not args.force:
        print(f"State already exists: {path}")
        return 0
    save_state(path, {"version": 1, "created_at": now_iso(), "tickets": {}})
    print(f"Initialized review state: {path}")
    return 0


def cmd_create(args: argparse.Namespace) -> int:
    path = Path(args.state)
    state = load_state(path)
    tid = args.id.strip()
    if tid in state["tickets"]:
        print(f"Error: ticket '{tid}' already exists.", file=sys.stderr)
        return 1
    state["tickets"][tid] = {
        "id": tid,
        "title": args.title,
        "author": args.author,
        "author_family": normalize_family(args.author),
        "artifacts": args.artifacts or [],
        "status": "draft",
        "round": 1,
        "history": [
            {"at": now_iso(), "event": "created", "by": args.author, "note": args.note or ""}
        ],
    }
    save_state(path, state)
    print(f"Created ticket {tid} (author={args.author}, status=draft)")
    return 0


def cmd_submit(args: argparse.Namespace) -> int:
    path = Path(args.state)
    state = load_state(path)
    ticket = state["tickets"].get(args.id)
    if not ticket:
        print(f"Error: unknown ticket '{args.id}'.", file=sys.stderr)
        return 1
    if ticket["status"] == "accepted":
        print(f"Error: ticket '{args.id}' is already accepted.", file=sys.stderr)
        return 1
    if ticket["status"] == "in_review":
        print(f"Error: ticket '{args.id}' is already in_review.", file=sys.stderr)
        return 1
    if ticket["status"] == "revision":
        ticket["round"] += 1
    ticket["status"] = "in_review"
    ticket["history"].append(
        {"at": now_iso(), "event": "submitted", "round": ticket["round"], "note": args.note or ""}
    )
    save_state(path, state)
    print(f"Submitted {args.id} for round {ticket['round']} review.")
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    path = Path(args.state)
    state = load_state(path)
    ticket = state["tickets"].get(args.id)
    if not ticket:
        print(f"Error: unknown ticket '{args.id}'.", file=sys.stderr)
        return 1

    if ticket["status"] != "in_review":
        print(
            f"Error: ticket '{args.id}' has status '{ticket['status']}'; run 'submit' before recording a review.",
            file=sys.stderr,
        )
        return 4

    if args.major < 0 or args.minor < 0:
        print("Error: --major and --minor must be non-negative integers.", file=sys.stderr)
        return 1

    reviewer_family = normalize_family(args.reviewer)
    if reviewer_family == ticket["author_family"] and not args.allow_same_family:
        print(
            f"Error: independent review violation — reviewer '{args.reviewer}' matches author family '{ticket['author_family']}'.",
            file=sys.stderr,
        )
        return 2

    verdict = args.verdict
    if verdict == "accept" and args.major > 0:
        print(
            f"Error: cannot mark '{args.id}' as accept while major={args.major} (> 0). Use verdict='revision'.",
            file=sys.stderr,
        )
        return 3

    ticket["status"] = "accepted" if verdict == "accept" else "revision"
    ticket["last_reviewer"] = args.reviewer
    ticket["last_verdict"] = verdict
    ticket["open_major"] = args.major
    ticket["open_minor"] = args.minor
    event_record: Dict[str, Any] = {
        "at": now_iso(),
        "event": "reviewed",
        "round": ticket["round"],
        "reviewer": args.reviewer,
        "reviewer_family": reviewer_family,
        "verdict": verdict,
        "major": args.major,
        "minor": args.minor,
        "note": args.note or "",
    }
    if args.allow_same_family:
        event_record["allow_same_family"] = True
    ticket["history"].append(event_record)
    save_state(path, state)
    print(f"Recorded review for {args.id}: verdict={verdict}, major={args.major}, minor={args.minor}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    path = Path(args.state)
    state = load_state(path)
    tickets: Dict[str, Any] = state.get("tickets", {})
    if args.json:
        print(json.dumps(tickets, ensure_ascii=False, indent=2))
        return 0
    if not tickets:
        print("No tickets found.")
        return 0
    print(f"{'ID':<10} {'STATUS':<11} {'ROUND':<5} {'AUTHOR':<10} {'REVIEWER':<10} {'MAJ/MIN':<8} TITLE")
    print("-" * 80)
    for tid, t in sorted(tickets.items()):
        maj = t.get("open_major", "-")
        mn = t.get("open_minor", "-")
        rev = t.get("last_reviewer", "-")
        print(f"{tid:<10} {t['status']:<11} {t['round']:<5} {t['author']:<10} {rev:<10} {f'{maj}/{mn}':<8} {t['title']}")
    return 0


def cmd_export_prompt(args: argparse.Namespace) -> int:
    path = Path(args.state)
    state = load_state(path)
    t = state["tickets"].get(args.id)
    if not t:
        print(f"Error: unknown ticket '{args.id}'.", file=sys.stderr)
        return 1
    artifacts = "\n".join(f"- `{a}`" for a in t.get("artifacts", [])) or "- (対象ファイルを指定)"
    prompt = f"""# 独立レビュー依頼 ({t['id']} / Round {t['round']})

- **対象タイトル**: {t['title']}
- **執筆担当**: {t['author']}（必ず異系統モデルで独立レビューを行うこと）
- **対象ファイル**:
{artifacts}

## レビュー観点
1. **前提と数値の整合性**: 主張とコード・テスト・グラフの間に食い違いがないか。
2. **境界条件とリーク**: データ分割・前処理・例外処理に落とし穴がないか。
3. **過剰表現の排除**: 未検証の内容を「確認済み」と書いていないか。

## 出力フォーマット
- 判定: `accept` または `revision`
- Major（必須修正）件数と箇条書き（再現手順・該当箇所つき）
- Minor（任意改善）件数と箇条書き
- 未確認・不確実な点の明記
"""
    print(prompt)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Multi-agent independent review tracker.")
    sub = p.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init")
    p_init.add_argument("--state", default=".review-state.json")
    p_init.add_argument("--force", action="store_true")
    p_init.set_defaults(func=cmd_init)

    p_create = sub.add_parser("create")
    p_create.add_argument("--state", default=".review-state.json")
    p_create.add_argument("--id", required=True)
    p_create.add_argument("--title", required=True)
    p_create.add_argument("--author", required=True)
    p_create.add_argument("--artifacts", nargs="*")
    p_create.add_argument("--note", default="")
    p_create.set_defaults(func=cmd_create)

    p_sub = sub.add_parser("submit")
    p_sub.add_argument("--state", default=".review-state.json")
    p_sub.add_argument("--id", required=True)
    p_sub.add_argument("--note", default="")
    p_sub.set_defaults(func=cmd_submit)

    p_rev = sub.add_parser("review")
    p_rev.add_argument("--state", default=".review-state.json")
    p_rev.add_argument("--id", required=True)
    p_rev.add_argument("--reviewer", required=True)
    p_rev.add_argument("--verdict", choices=["accept", "revision"], required=True)
    p_rev.add_argument("--major", type=int, default=0)
    p_rev.add_argument("--minor", type=int, default=0)
    p_rev.add_argument("--note", default="")
    p_rev.add_argument("--allow-same-family", action="store_true")
    p_rev.set_defaults(func=cmd_review)

    p_st = sub.add_parser("status")
    p_st.add_argument("--state", default=".review-state.json")
    p_st.add_argument("--json", action="store_true")
    p_st.set_defaults(func=cmd_status)

    p_pr = sub.add_parser("export-prompt")
    p_pr.add_argument("--state", default=".review-state.json")
    p_pr.add_argument("--id", required=True)
    p_pr.set_defaults(func=cmd_export_prompt)

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
