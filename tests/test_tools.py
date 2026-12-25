#!/usr/bin/env python3
"""Comprehensive unit tests for starter-kit Python CLI tools."""

from __future__ import annotations

import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS_DIR))

import multi_agent_review as mar  # noqa: E402
import obsidian_weekly as ow  # noqa: E402
import release_guard as rg  # noqa: E402


class TestMultiAgentReview(unittest.TestCase):
    def test_state_guards_cross_family_and_major_blocking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = str(Path(tmp) / "state.json")
            self.assertEqual(mar.main(["init", "--state", state]), 0)
            self.assertEqual(
                mar.main(["create", "--state", state, "--id", "T-01", "--title", "Pipeline", "--author", "claude-sonnet"]),
                0,
            )
            # Review before submit must fail (exit code 4)
            self.assertEqual(
                mar.main(["review", "--state", state, "--id", "T-01", "--reviewer", "gemini", "--verdict", "accept"]),
                4,
            )
            self.assertEqual(mar.main(["submit", "--state", state, "--id", "T-01"]), 0)
            # Negative major must fail
            self.assertEqual(
                mar.main(["review", "--state", state, "--id", "T-01", "--reviewer", "gemini", "--verdict", "revision", "--major", "-1"]),
                1,
            )
            # Same-family self-review must fail (exit code 2)
            self.assertEqual(
                mar.main(["review", "--state", state, "--id", "T-01", "--reviewer", "claude-opus", "--verdict", "accept"]),
                2,
            )
            # Accept with major > 0 must fail (exit code 3)
            self.assertEqual(
                mar.main(["review", "--state", state, "--id", "T-01", "--reviewer", "gemini", "--verdict", "accept", "--major", "1"]),
                3,
            )
            # Valid revision -> resubmit -> accept
            self.assertEqual(
                mar.main(["review", "--state", state, "--id", "T-01", "--reviewer", "gemini", "--verdict", "revision", "--major", "1"]),
                0,
            )
            self.assertEqual(mar.main(["submit", "--state", state, "--id", "T-01"]), 0)
            self.assertEqual(
                mar.main(["review", "--state", state, "--id", "T-01", "--reviewer", "codex", "--verdict", "accept", "--major", "0", "--minor", "1"]),
                0,
            )
            # Re-reviewing an already accepted ticket must fail (exit code 4)
            self.assertEqual(
                mar.main(["review", "--state", state, "--id", "T-01", "--reviewer", "gemini", "--verdict", "revision", "--major", "1"]),
                4,
            )
            saved = json.loads(Path(state).read_text(encoding="utf-8"))
            self.assertEqual(saved["tickets"]["T-01"]["status"], "accepted")
            self.assertEqual(saved["tickets"]["T-01"]["round"], 2)


class TestReleaseGuard(unittest.TestCase):
    def test_sanitize_strips_multiline_and_inline_and_runs_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            dst = root / "pub"
            (src / "i18n").mkdir(parents=True)
            (src / "app.py").write_text(
                "print('public')\n# [internal]\nSECRET_HOST = 'internal.lab'\n# [/internal]\n"
                "# [internal] inline_secret [/internal]\nprint('AppOld')\n",
                encoding="utf-8",
            )
            # Extensionless file MUST also be sanitized and checked (no extension bypass)
            (src / "Makefile").write_text("all:\n\t@echo ok\n# [internal]\n\t@echo internal.lab\n# [/internal]\n", encoding="utf-8")
            (src / "i18n" / "ja.json").write_text(json.dumps({"ui": {"hello": "こんにちは {name}"}}), encoding="utf-8")
            (src / "i18n" / "en.json").write_text(json.dumps({"ui": {"hello": "Hello {name}"}}), encoding="utf-8")
            cfg = root / "release.json"
            cfg.write_text(
                json.dumps(
                    {
                        "files": ["app.py", "Makefile", "i18n/ja.json", "i18n/en.json"],
                        "rename": {"AppOld": "AppPublic"},
                        "forbid": ["internal.lab"],
                        "i18n_dir": "i18n",
                        "test_command": [sys.executable, "-c", "import pathlib; assert pathlib.Path('app.py').exists()"],
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(rg.main(["sanitize", "--src", str(src), "--dst", str(dst), "--config", str(cfg)]), 0)
            pub_app = (dst / "app.py").read_text(encoding="utf-8")
            self.assertNotIn("internal.lab", pub_app)
            self.assertNotIn("inline_secret", pub_app)
            self.assertIn("AppPublic", pub_app)
            self.assertNotIn("internal.lab", (dst / "Makefile").read_text(encoding="utf-8"))

    def test_failed_sanitize_leaves_dst_untouched_and_blocks_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            dst = root / "pub"
            src.mkdir()
            (src / "leak.svg").write_text("<svg>" + "192.168." + "10.5</svg>", encoding="utf-8")
            cfg = root / "release.json"
            cfg.write_text(json.dumps({"files": ["leak.svg"]}), encoding="utf-8")
            self.assertEqual(rg.main(["sanitize", "--src", str(src), "--dst", str(dst), "--config", str(cfg)]), 2)
            self.assertFalse(dst.exists())

            # Path traversal rejected
            cfg.write_text(json.dumps({"files": ["../escape.txt"]}), encoding="utf-8")
            self.assertEqual(rg.main(["sanitize", "--src", str(src), "--dst", str(dst), "--config", str(cfg)]), 1)

            # Unclosed [internal] rejected cleanly with exit code 2
            (src / "bad.py").write_text("x = 1\n# [internal]\nsecret = 2\n", encoding="utf-8")
            cfg.write_text(json.dumps({"files": ["bad.py"]}), encoding="utf-8")
            self.assertEqual(rg.main(["sanitize", "--src", str(src), "--dst", str(dst), "--config", str(cfg)]), 2)
            self.assertFalse(dst.exists())

    def test_nested_i18n_placeholder_mismatch_caught(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            i18n = Path(tmp)
            (i18n / "ja.json").write_text(json.dumps({"msg": {"greet": "{user}さん"}}), encoding="utf-8")
            (i18n / "en.json").write_text(json.dumps({"msg": {"greet": "Hi {name}"}}), encoding="utf-8")
            issues = rg.check_i18n_parity(i18n)
            self.assertTrue(any("msg.greet" in x and "placeholder mismatch" in x for x in issues))


class TestObsidianWeekly(unittest.TestCase):
    def test_weekly_preserves_manual_notes_and_rejects_corrupted_markers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            daily = root / "daily"
            daily.mkdir()
            (daily / "2026-12-22.md").write_text("- [x] 前処理テスト通過\n- [ ] 図の解像度確認\n", encoding="utf-8")
            (daily / "2026-99-99.md").write_text("- [x] 不正日付ファイルは無視されるべき\n", encoding="utf-8")
            log = root / "EXPERIMENT_LOG.md"
            log.write_text("## 2026-12-23 ベースライン比較\n詳細...\n", encoding="utf-8")
            out = root / "weekly.md"

            ow.generate_weekly(daily, log, out, dt.date(2026, 12, 27))
            first = out.read_text(encoding="utf-8")
            self.assertIn("前処理テスト通過", first)
            self.assertNotIn("不正日付ファイル", first)

            # Manual edits survive regeneration
            out.write_text(first + "\n自分の手書き所感：次週はシード5回で分散を測る。\n", encoding="utf-8")
            ow.generate_weekly(daily, log, out, dt.date(2026, 12, 27))
            self.assertIn("自分の手書き所感：次週はシード5回で分散を測る。", out.read_text(encoding="utf-8"))

            # Corrupted marker (missing AUTO:END) MUST fail without wiping file
            corrupted = root / "broken.md"
            corrupted.write_text(f"# Broken\n{ow.AUTO_START}\nmanual note\n", encoding="utf-8")
            self.assertEqual(
                ow.main(["--daily-dir", str(daily), "--out", str(corrupted), "--end-date", "2026-12-27"]),
                1,
            )
            self.assertIn("manual note", corrupted.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
